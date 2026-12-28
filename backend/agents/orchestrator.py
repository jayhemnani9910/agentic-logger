"""
Orchestrator Agent - The one event pipeline: capture, analyse, save
"""
import hashlib
import json
import os
import platform
import queue
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple

import psutil
from sqlalchemy import Text, cast, exists, func, or_
from sqlalchemy.orm import aliased

import images

from agents.clipboard_watcher import ClipboardWatcher, ClipboardEventExtractor
from agents.ocr_agent import OCRAgent, filter_sensitive_content, SENSITIVE_PLACEHOLDER, WINDOW_FIELDS
from agents.activity_watcher import ActivityWatcher
from agents.command_logger import CommandLogger
from agents.llm_processor import LLMProcessor
from models_extended import ActivityEvent, ClipboardEvent, CommandEvent, DeletedImage, OCRResult


def filter_window(window: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Copy of window info with credentials in its title, app name or URL replaced"""
    if not window:
        return window
    return {**window, **{field: filter_sensitive_content(window[field])
                         for field in WINDOW_FIELDS if window.get(field)}}


# While this file exists nothing is captured; ./capture.sh pause and resume create and remove it
PAUSE_FILE = os.path.expanduser('~/.local/share/agentic_logger/paused')

# Events older than this many days are deleted; 0 keeps everything
RETENTION_DAYS = int(os.getenv('RETENTION_DAYS') or 0)

# Nothing is saved from windows with one of these words in their title or app name
EXCLUDE_WINDOWS = [word.strip().lower() for word in os.getenv(
    'EXCLUDE_WINDOWS', 'Private Browsing,Incognito,InPrivate').split(',') if word.strip()]


def is_excluded(window: Optional[Dict[str, Any]]) -> bool:
    names = f"{window.get('window_title')} {window.get('application')}".lower() if window else ''
    return any(word in names for word in EXCLUDE_WINDOWS)


class EventOrchestrator:
    """Orchestrate event processing pipeline"""

    def __init__(self, app, db, on_event_callback=None):
        """
        Initialize orchestrator
        Args:
            app: Flask app, used to give watcher threads an app context
            db: Flask-SQLAlchemy instance bound to app
            on_event_callback: Called as (event_type, event_dict) after each save
        """
        self.app = app
        self.db = db
        self.on_event_callback = on_event_callback

        self.clipboard_watcher = ClipboardWatcher(
            on_change_callback=self._on_clipboard_event
        )
        self.activity_watcher = ActivityWatcher(
            on_change_callback=self._on_activity_event
        )
        self.ocr_agent = OCRAgent()
        self.llm_processor = LLMProcessor()
        self.command_logger = CommandLogger()

        # Ollama can take seconds per copy, so copies are saved first and analysed here
        self.analysis_queue: queue.Queue[Optional[int]] = queue.Queue()
        self.analysis_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        # Copies whose summary was tried again in this run, so one that always fails is not retried forever
        self.summaries_retried: set[int] = set()

        self.running = False

    def _emit(self, event_type: str, event):
        if self.on_event_callback:
            self.on_event_callback(event_type, event.to_dict())

    @staticmethod
    def _system_info() -> Dict[str, Any]:
        return {
            'hostname': os.getenv('HOSTNAME', 'unknown'),
            'user': os.getenv('USER', 'unknown'),
            'os': platform.system(),
            'os_version': platform.release(),
            'machine': platform.machine(),
            'python_version': platform.python_version(),
        }

    @staticmethod
    def _system_state() -> Dict[str, Any]:
        try:
            return {
                'cpu_percent': psutil.cpu_percent(interval=0.1),
                'memory_percent': psutil.virtual_memory().percent,
                'disk_percent': psutil.disk_usage('/').percent,
                'process_count': len(psutil.pids()),
            }
        except Exception as e:
            return {'error': str(e)}

    @staticmethod
    def _is_valid_json(content: str) -> bool:
        try:
            json.loads(content)
            return True
        except (json.JSONDecodeError, ValueError):
            return False

    def _content_metadata(self, content: str) -> Dict[str, Any]:
        return {
            'content_length': len(content),
            'content_hash': hashlib.sha256(content.encode()).hexdigest(),
            'is_url': content.strip().startswith(('http://', 'https://', 'ftp://')),
            'is_code': any(keyword in content.lower() for keyword in ['def ', 'class ', 'function ', 'import ', '<?php']),
            'is_json': self._is_valid_json(content),
            'line_count': len(content.split('\n')),
            'word_count': len(content.split()),
            'has_code_patterns': any(char in content for char in '{}()[]'),
        }

    def _analyse(self, text: str) -> Tuple[Optional[str], Optional[str], Optional[list]]:
        """Return (summary, comma separated tags, embedding) for text"""
        if not text or text == SENSITIVE_PLACEHOLDER:
            return None, None, None

        summary = tags = None
        try:
            processed = self.llm_processor.process_text_event(text).get('processed', {})
            summary = processed.get('summary')
            tag_list = processed.get('tags')
            if isinstance(tag_list, list):
                tags = ','.join(str(tag).strip() for tag in tag_list)[:1000] or None
        except Exception as e:
            print(f"   LLM processing failed: {e}")

        return summary, tags, self.llm_processor.generate_embedding(text)

    def _clipboard_event(self, content: str, content_type: str, activity: Optional[Dict[str, Any]],
                         image_path: Optional[str] = None) -> ClipboardEvent:
        return ClipboardEvent(
            content_type=content_type,
            raw_content=content,
            source_app=activity.get('application') if activity else None,
            source_url=activity.get('url') if activity else None,
            image_path=image_path,
            event_metadata={
                'content': self._content_metadata(content),
                'system': self._system_state(),
                'system_info': self._system_info(),
                'activity': {
                    'app': activity.get('application') if activity else None,
                    'window': activity.get('window_title') if activity else None,
                },
            },
        )

    @staticmethod
    def paused() -> bool:
        return os.path.exists(PAUSE_FILE)

    def _on_clipboard_event(self, clipboard_data: Dict[str, Any]):
        """Handle clipboard change event"""
        if self.paused():
            return
        print(f"\n📋 Clipboard Event: {clipboard_data['type']}")

        if clipboard_data['type'] == 'text':
            self._process_text_event(clipboard_data['content'])
        elif clipboard_data['type'] == 'image':
            self._process_image_event(clipboard_data['content'])

    def _process_text_event(self, content: str):
        """Process text clipboard event"""
        window = self.activity_watcher.get_current()
        if is_excluded(window):
            return
        content = filter_sensitive_content(content)
        activity = filter_window(window)
        # The placeholder starts with '[', which would read as JSON
        content_type = 'text' if content == SENSITIVE_PLACEHOLDER else ClipboardEventExtractor.get_content_type(content)
        event = self._clipboard_event(content, content_type, activity)

        with self.app.app_context():
            self.db.session.add(event)
            self.db.session.commit()
            print(f"   Saved {content_type}, {len(content)} chars")
            self._emit('clipboard_text', event)
            self.analysis_queue.put(event.id)

    def _process_image_event(self, image_data: bytes):
        """Process image clipboard event"""
        window = self.activity_watcher.get_current()
        if is_excluded(window):
            return
        activity = filter_window(window)
        ocr_result = self.ocr_agent.process_clipboard_image(image_data)

        if not ocr_result or not ocr_result.get('success'):
            print(f"   OCR failed: {ocr_result.get('error') if ocr_result else 'Unknown'}")
            return

        extracted_text = ocr_result.get('extracted_text', '')
        event = self._clipboard_event(extracted_text, 'image', activity, ocr_result.get('image_path'))

        with self.app.app_context():
            self.db.session.add(event)
            self.db.session.flush()
            self.db.session.add(OCRResult(
                clipboard_event_id=event.id,
                extracted_text=extracted_text,
                confidence=ocr_result.get('confidence', 0.0)
            ))
            self.db.session.commit()
            print(f"   Saved image, {len(extracted_text)} chars of OCR text")
            self._emit('clipboard_image', event)
            self.analysis_queue.put(event.id)

    def analyse_clipboard_event(self, event_id: int):
        """Fill in the summary, tags and embedding a saved clipboard event is missing"""
        with self.app.app_context():
            event = self.db.session.get(ClipboardEvent, event_id)
            if not event or not event.raw_content:
                return
            text = event.raw_content
            missing = {'processed_summary': not event.processed_summary, 'tags': not event.tags,
                       'embedding': not event.embedding}
            # End the read transaction, so no connection sits idle in one while Ollama works
            self.db.session.commit()

            summary, tags, embedding = self._analyse(text)
            found = {'processed_summary': summary, 'tags': tags, 'embedding': embedding}
            updates = {field: value for field, value in found.items() if value and missing[field]}
            if updates:
                # Only while the text is unchanged: a scrub or delete during analysis wins
                ClipboardEvent.query.filter(ClipboardEvent.id == event_id, ClipboardEvent.raw_content == text) \
                    .update(updates, synchronize_session=False)
                self.db.session.commit()
            print(f"   Analysed event {event_id}, summary: {bool(summary)}")

    def queue_unfinished_analysis(self, limit: int = 100) -> int:
        """Queue the newest copies saved without an embedding, e.g. when capture stopped before analysing them"""
        with self.app.app_context():
            ids = [event_id for (event_id,) in self.db.session.query(ClipboardEvent.id).filter(
                # Older versions stored a missing embedding as JSON null rather than NULL
                or_(ClipboardEvent.embedding.is_(None), cast(ClipboardEvent.embedding, Text) == 'null'),
                ClipboardEvent.raw_content.notin_(['', SENSITIVE_PLACEHOLDER]),
            ).order_by(ClipboardEvent.id.desc()).limit(limit)]
        for event_id in ids:
            self.analysis_queue.put(event_id)
        return len(ids)

    def queue_missing_summaries(self, limit: int = 20) -> int:
        """Queue the newest copies without a summary, saved while Ollama was off or the model was missing"""
        if not self.analysis_queue.empty() or not self.llm_processor.available:
            return 0
        with self.app.app_context():
            ids = [event_id for (event_id,) in self.db.session.query(ClipboardEvent.id).filter(
                or_(ClipboardEvent.processed_summary.is_(None), ClipboardEvent.processed_summary == ''),
                ClipboardEvent.raw_content.notin_(['', SENSITIVE_PLACEHOLDER]),
                ClipboardEvent.id.notin_(self.summaries_retried),
            ).order_by(ClipboardEvent.id.desc()).limit(limit)]
        self.summaries_retried.update(ids)
        for event_id in ids:
            self.analysis_queue.put(event_id)
        return len(ids)

    def embed_new_texts(self, limit: int = 500) -> int:
        """Embed the newest commands and window titles semantic search does not know yet, each distinct text once"""
        embedded = 0
        with self.app.app_context():
            for column in (CommandEvent.command, ActivityEvent.window_title):
                model = column.class_
                known = aliased(model)
                known_text = getattr(known, column.key)
                texts = [text for (text,) in self.db.session.query(column).filter(
                    model.embedding.is_(None),
                    column.notin_(['', SENSITIVE_PLACEHOLDER]),
                    ~exists().where(known_text == column, known.embedding.isnot(None)),
                ).group_by(column).order_by(func.max(model.id).desc()).limit(limit)]
                # End the read transaction before the slow part
                self.db.session.commit()
                embeddings = self.llm_processor.generate_embeddings(texts) if texts else None
                for text, embedding in zip(texts, embeddings or []):
                    # Looked up again: an event deleted or scrubbed meanwhile stays that way
                    newest = self.db.session.query(func.max(model.id)).filter(column == text).scalar()
                    embedded += model.query.filter(model.id == newest, column == text) \
                        .update({'embedding': embedding}, synchronize_session=False)
                self.db.session.commit()
        return embedded

    def remove_deleted_images(self):
        """Remove image files of events deleted through the API, which cannot reach this folder"""
        with self.app.app_context():
            images.remove_deleted_images()

    def remove_old_events(self, days: int) -> int:
        """Delete events older than days, and their images once unused. Returns how many were deleted."""
        cutoff = datetime.utcnow() - timedelta(days=days)
        deleted = 0
        with self.app.app_context():
            old_images = {path for (path,) in self.db.session.query(ClipboardEvent.image_path).filter(
                ClipboardEvent.timestamp < cutoff, ClipboardEvent.image_path.isnot(None))}
            # One by one for clipboard, so OCR rows go with them through the ORM cascade
            for event in ClipboardEvent.query.filter(ClipboardEvent.timestamp < cutoff):
                self.db.session.delete(event)
                deleted += 1
            for model in (ActivityEvent, CommandEvent):
                deleted += model.query.filter(model.timestamp < cutoff).delete(synchronize_session=False)
            self.db.session.add_all(DeletedImage(path=path) for path in old_images)
            self.db.session.commit()
        self.remove_deleted_images()
        return deleted

    def _cleanup_loop(self):
        last_retention: Optional[float] = None
        while not self._stop_event.wait(30):
            try:
                if RETENTION_DAYS > 0 and (last_retention is None or time.monotonic() - last_retention > 3600):
                    last_retention = time.monotonic()
                    if deleted := self.remove_old_events(RETENTION_DAYS):
                        print(f"   Deleted {deleted} events older than {RETENTION_DAYS} days")
                self.remove_deleted_images()
                self.queue_missing_summaries()
                self.embed_new_texts()
            except Exception as e:
                # The failed app context already removed its session, which rolled it back
                print(f"   Cleanup failed: {e}")

    def _analysis_loop(self):
        while (event_id := self.analysis_queue.get()) is not None:
            try:
                self.analyse_clipboard_event(event_id)
            except Exception as e:
                print(f"   Analysis of event {event_id} failed: {e}")

    def _on_activity_event(self, activity_data: Dict[str, Any]):
        """Handle activity change event"""
        if self.paused() or is_excluded(activity_data):
            return
        activity_data = filter_window(activity_data) or activity_data
        print(f"\n🪟 Activity: {activity_data['application']}")

        with self.app.app_context():
            event = ActivityEvent(
                window_title=activity_data['window_title'],
                application=activity_data['application'],
                url=activity_data.get('url'),
                event_metadata=json.dumps({
                    'timestamp': activity_data['timestamp'].isoformat(),
                    'system': self._system_state(),
                    'system_info': self._system_info(),
                })
            )
            self.db.session.add(event)
            self.db.session.commit()
            self._emit('activity', event)

    def _on_command_event(self, command_data: Dict[str, Any]):
        """Handle command execution event"""
        if self.paused():
            return
        command = filter_sensitive_content(command_data['command'])
        print(f"\n💻 Command: {command[:100]}")

        with self.app.app_context():
            event = CommandEvent(
                command=command,
                # When it ran, from the history file, not when capture read it
                timestamp=command_data['timestamp'],
                user_name=command_data.get('user'),
                working_directory=command_data.get('cwd'),
                exit_code=command_data.get('exit_code'),
                event_metadata=json.dumps({
                    'shell': command_data.get('shell'),
                    'timestamp': command_data['timestamp'].isoformat(),
                    'system': self._system_state(),
                    'system_info': self._system_info(),
                    'duration': command_data.get('duration'),
                })
            )
            self.db.session.add(event)
            self.db.session.commit()
            self._emit('command', event)

    def start(self):
        """Start orchestrator"""
        if self.running:
            return

        self.running = True
        print("🚀 Event Orchestrator started")

        self.analysis_thread = threading.Thread(target=self._analysis_loop, daemon=True)
        self.analysis_thread.start()
        if unfinished := self.queue_unfinished_analysis():
            print(f"   Analysing {unfinished} copies saved without it")
        self._stop_event.clear()
        threading.Thread(target=self._cleanup_loop, daemon=True).start()
        self.clipboard_watcher.start()
        self.activity_watcher.start()
        self.command_logger.monitor_commands(
            on_command_callback=self._on_command_event,
            check_interval=5
        )

    def stop(self):
        """Stop orchestrator"""
        self.running = False
        self.clipboard_watcher.stop()
        self.activity_watcher.stop()
        self.command_logger.stop()
        self.analysis_queue.put(None)
        self._stop_event.set()
        print("🛑 Event Orchestrator stopped")

    def get_stats(self) -> Dict[str, Any]:
        """Get orchestrator statistics"""
        return {
            'running': self.running,
            'clipboard_watcher': self.clipboard_watcher.running,
            'activity_watcher': self.activity_watcher.running,
            'llm_available': self.llm_processor.available,
            'ocr_available': self.ocr_agent.tesseract_available,
            'timestamp': datetime.utcnow().isoformat()
        }
