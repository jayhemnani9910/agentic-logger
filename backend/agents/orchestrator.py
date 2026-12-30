"""
Orchestrator Agent - The one event pipeline: capture, analyse, save
"""
import hashlib
import json
import os
import queue
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

from sqlalchemy import Text, cast, exists, func, or_
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import aliased

import images

from agents.clipboard_watcher import ClipboardWatcher, ClipboardEventExtractor
from agents.ocr_agent import OCRAgent, filter_command, filter_sensitive_content, SENSITIVE_PLACEHOLDER, WINDOW_FIELDS
from agents.activity_watcher import ActivityWatcher
from agents.command_logger import CommandLogger
from agents.llm_processor import LLMProcessor
from extensions import utc_iso
from models_extended import ActivityEvent, CaptureStatus, ClipboardEvent, CommandEvent, DeletedImage, OCRResult


# As in the database. Cut only when saving, as the words that exclude a window often come last in its title
MAX_WINDOW_FIELD = {'window_title': 500, 'application': 255, 'url': 500}


def filter_window(window: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Copy of window info as it is saved: credentials in its title, app name or URL replaced, and not too long"""
    if not window:
        return window
    return {**window, **{field: filter_sensitive_content(window[field])[:MAX_WINDOW_FIELD[field]]
                         for field in WINDOW_FIELDS if window.get(field)}}


# While this file exists nothing is captured; ./capture.sh pause and resume create and remove it
PAUSE_FILE = os.path.expanduser('~/.local/share/agentic_logger/paused')

# Events older than this many days are deleted; 0 keeps everything
try:
    RETENTION_DAYS = int(os.getenv('RETENTION_DAYS') or 0)
except ValueError:
    raise SystemExit("❌ RETENTION_DAYS in .env must be a whole number of days, 0 keeps everything") from None

# What private windows of Firefox say in their title on Linux, from its translations
PRIVATE_FIREFOX = [
    'private browsing', 'privater modus', 'navigation privée', 'navegación privada', 'navigazione anonima',
    'navegação privativa', 'navegação privada', 'navegació privada', 'privénavigatie', 'tryb prywatny',
    'приватный просмотр', 'приватний перегляд', 'поверително сърфиране', 'gizli gezinti', 'privat surfning',
    'privat browsing', 'privat nettlesing', 'yksityinen selaus', 'anonymní prohlížení', 'súkromné prehliadanie',
    'privát böngészés', 'navigare privată', 'ιδιωτική περιήγηση', 'التصفح الخاص', 'גלישה פרטית',
    'meramban privat', 'duyệt web riêng tư', 'プライベートブラウジング', '사생활 보호 모드', '隐私浏览', '隱私瀏覽']

# Nothing is saved from windows with one of these words in their title or app name. The user's own words come on
# top, so naming a password manager does not switch private browser windows back on
EXCLUDE_WINDOWS = PRIVATE_FIREFOX + ['incognito', 'inprivate'] + [
    word for entry in os.getenv('EXCLUDE_WINDOWS', '').split(',') if (word := entry.strip().strip('"\'').strip().lower())]


# Events kept in memory while the database is away
MAX_WAITING = 5000


def database_away(error: Exception) -> bool:
    """Whether a save failed because the database cannot be reached, is starting or stopping, or is out of space"""
    if not isinstance(error, OperationalError):
        return False
    code = getattr(error.orig, 'pgcode', None)
    return code is None or code.startswith(('57P', '53'))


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
        # Search by meaning must not wait until a slow Ollama is through with the copies before
        self.embedding_queue: queue.Queue[Optional[int]] = queue.Queue()
        # Reading a big picture takes many seconds, in which others may be copied: with its time and window at the copy
        self.image_queue: queue.Queue[Tuple[bytes, Optional[datetime], Optional[Dict[str, Any]]]] = queue.Queue(maxsize=20)
        self.image_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        # Copies whose summary was tried again in this run, so one that always fails is not retried forever
        self.ollama_failed: Dict[int, Tuple[int, float]] = {}  # Event id -> how often, and when last
        # Image files whose event could not be saved, removed later unless a retry worked
        self.unsaved_images: set[str] = set()
        self._image_lock = threading.Lock()
        # Events that could not be saved because the database was away, oldest first
        self.waiting: list[Tuple[str, ClipboardEvent | ActivityEvent | CommandEvent]] = []
        self._waiting_lock = threading.Lock()
        # Whether copies may lack an embedding, and whether the last one asked for came
        self.embeddings_missing = True
        self.embeddings_work = True
        self.embed_again_at = 0.0  # For commands and windows, after the model could not be loaded

        self.running = False

    def _emit(self, event_type: str, event):
        if self.on_event_callback:
            self.on_event_callback(event_type, event.to_dict())

    def _write(self, event_type: str, event):
        with self.app.app_context():
            # Reading the event back after the commit could fail, and look like a save that failed
            self.db.session().expire_on_commit = False
            self.db.session.add(event)
            try:
                self.db.session.commit()
            except Exception:
                self.db.session.rollback()  # Makes the event new again, so it can be saved later
                raise
            self._saved(event_type, event)

    def _saved(self, event_type: str, event):
        if isinstance(event, ClipboardEvent):
            if event.image_path:
                images.mark_saved(event.image_path)
            self.embedding_queue.put(event.id)
            self.analysis_queue.put(event.id)
        self._emit(event_type, event)

    def _saved_after_all(self, event_type: str, event) -> bool:
        """Whether the database had saved an event when the connection was lost, before it could say so"""
        if event.id is None:
            return False
        with self.app.app_context():
            row = self.db.session.get(type(event), event.id)
            fields = ('timestamp', 'raw_content', 'window_title', 'command')
            if row is None or any(getattr(row, field, None) != getattr(event, field, None) for field in fields):
                return False
            self._saved(event_type, row)
            return True

    def _save(self, event_type: str, event):
        """Save an event, or keep it until the database is back"""
        try:
            self._write(event_type, event)
        except Exception as e:
            if not database_away(e) or len(self.waiting) >= MAX_WAITING:
                raise
            with self._waiting_lock:
                self.waiting.append((event_type, event))
            print(f"   The database is away, {len(self.waiting)} waiting to be saved")

    def save_waiting(self):
        """Save what was captured while the database was away"""
        with self._waiting_lock:
            while self.waiting:
                event_type, event = self.waiting[0]
                try:
                    if not self._saved_after_all(event_type, event):
                        for row in [event, *getattr(event, 'ocr_results', [])]:
                            row.id = None  # From the failed save
                        self._write(event_type, event)
                except Exception as e:
                    if database_away(e):
                        return
                    print(f"   Giving up on an event that cannot be saved: {e}")
                self.waiting.pop(0)

    def _content_metadata(self, content: str) -> Dict[str, Any]:
        return {
            'content_length': len(content),
            'content_hash': hashlib.sha256(content.encode()).hexdigest(),
            'is_url': content.strip().startswith(('http://', 'https://', 'ftp://')),
            'is_code': ClipboardEventExtractor.is_code(content),
            'is_json': ClipboardEventExtractor.is_json(content),
            'line_count': len(content.split('\n')),
            'word_count': len(content.split()),
            'has_code_patterns': any(char in content for char in '{}()[]'),
        }

    def _analyse(self, text: str) -> Tuple[Optional[str], Optional[str], Optional[list]]:
        """Return (summary, comma separated tags, embedding) for text; no tags is '', and None when Ollama failed"""
        if not text or text == SENSITIVE_PLACEHOLDER:
            return None, None, None

        summary = tags = None
        try:
            processed = self.llm_processor.process_text_event(text).get('processed', {})
            summary = processed.get('summary')
            tag_list = processed.get('tags')
            if isinstance(tag_list, list):
                tags = ','.join(str(tag).strip() for tag in tag_list)[:1000]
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
                'activity': {
                    'app': activity.get('application') if activity else None,
                    'window': activity.get('window_title') if activity else None,
                },
            },
        )

    @staticmethod
    def paused() -> bool:
        return os.path.exists(PAUSE_FILE)

    @staticmethod
    def past_pauses() -> list[Tuple[int, int]]:
        """When each pause began and ended, as ./capture.sh resume wrote them down in whole seconds"""
        try:
            with open(f'{PAUSE_FILE}-times') as f:
                pauses = [(int(times[0]), int(times[1])) for line in f
                          if len(times := line.split()) == 2 and all(map(str.isdecimal, times))]
        except OSError:
            return []
        # An end still to come means the clock was set back; going by it would drop everything until then
        return [(began, ended + 1) for began, ended in pauses if ended <= time.time()]

    def _in_a_pause(self, since: float, until: float) -> bool:
        """
        Whether a command started in a pause, or may have: without a time in the history, all that is known is that it ran
        between since and until. One from just before a pause is read when the pause is on already
        """
        try:
            began = int(os.stat(PAUSE_FILE).st_mtime)
            # A pause that begins later than now means the clock was set back, so times say nothing
            if until >= began or began > time.time():
                return True
        except FileNotFoundError:
            pass  # Not paused. A resume writes the pause down before it removes the file
        return any(began <= until and since < ended for began, ended in self.past_pauses())

    def _on_clipboard_event(self, clipboard_data: Dict[str, Any]):
        """Handle clipboard change event"""
        if self.paused():
            self.clipboard_watcher.leave_out(clipboard_data['content'])
            return
        # When the check before this one was still in the pause, so may be the copy
        if self.clipboard_watcher.previous_check < max((ended for _, ended in self.past_pauses()), default=0):
            return
        window = self.activity_watcher.get_current()
        # Many people copy and switch away before the clipboard is checked, which takes longer after a very big copy
        unchecked = time.time() - self.clipboard_watcher.previous_check
        if any(map(is_excluded, [window, *self.activity_watcher.recently_seen(unchecked)])):
            self.clipboard_watcher.leave_out(clipboard_data['content'])
            return
        if self.activity_watcher.missed_some(unchecked):
            return
        print(f"\n📋 Clipboard Event: {clipboard_data['type']}")

        copied_at = clipboard_data.get('timestamp') or datetime.utcnow()
        if clipboard_data['type'] == 'text':
            self._process_text_event(clipboard_data['content'], copied_at, window)
        elif clipboard_data['type'] == 'image':
            # When it is full this fails, and the clipboard watcher tries again
            self.image_queue.put_nowait((clipboard_data['content'], copied_at, window))

    def _process_text_event(self, content: str, copied_at: Optional[datetime] = None,
                            window: Optional[Dict[str, Any]] = None):
        """Process text clipboard event"""
        content = filter_sensitive_content(content)
        activity = filter_window(window)
        # The placeholder starts with '[', which would read as JSON
        content_type = 'text' if content == SENSITIVE_PLACEHOLDER else ClipboardEventExtractor.get_content_type(content)
        event = self._clipboard_event(content, content_type, activity)
        event.timestamp = copied_at or datetime.utcnow()

        self._save('clipboard_text', event)
        print(f"   {content_type}, {len(content)} chars")

    def _image_loop(self):
        while not self._stop_event.is_set():
            try:
                image = self.image_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            for tries_left in reversed(range(6)):
                try:
                    self._process_image_event(*image)
                    break
                except Exception as e:
                    print(f"   Saving a picture failed, {'will retry' if tries_left else 'giving up'}: {e}")
                    if not tries_left or self._stop_event.wait(10):
                        break

    def _process_image_event(self, image_data: bytes, copied_at: Optional[datetime] = None,
                             window: Optional[Dict[str, Any]] = None):
        """Process image clipboard event"""
        activity = filter_window(window)
        # The file is stored before its event is saved; a cleanup in between would take it for unused
        with self._image_lock:
            ocr_result = self.ocr_agent.process_clipboard_image(image_data)
            if not ocr_result or not ocr_result.get('success'):
                print(f"   OCR failed: {ocr_result.get('error') if ocr_result else 'Unknown'}")
                return
            image_path = ocr_result.get('image_path') or ''
            try:
                self._save_image_event(ocr_result, activity, copied_at)
            except Exception:
                if image_path:
                    self.unsaved_images.add(image_path)
                raise
            self.unsaved_images.discard(image_path)

    def _save_image_event(self, ocr_result: Dict[str, Any], activity: Optional[Dict[str, Any]],
                          copied_at: Optional[datetime] = None):
        extracted_text = ocr_result.get('extracted_text', '')
        event = self._clipboard_event(extracted_text, 'image', activity, ocr_result.get('image_path'))
        # Reading a big image takes seconds
        event.timestamp = copied_at or datetime.utcnow()

        OCRResult(clipboard_event=event, extracted_text=extracted_text, confidence=ocr_result.get('confidence', 0.0))
        self._save('clipboard_image', event)
        print(f"   Image, {len(extracted_text)} chars of OCR text")

    def analyse_clipboard_event(self, event_id: int):
        """Fill in the summary, tags and embedding a saved clipboard event is missing"""
        with self.app.app_context():
            event = self.db.session.get(ClipboardEvent, event_id)
            if not event or not event.raw_content:
                return
            text = event.raw_content
            missing = {'processed_summary': not event.processed_summary, 'tags': event.tags is None,
                       'embedding': not event.embedding}
            # End the read transaction, so no connection sits idle in one while Ollama works
            self.db.session.commit()
            if not any(missing.values()):
                return

            asked = self.llm_processor.available
            summary, tags, embedding = self._analyse(text)
            if missing['embedding'] and text != SENSITIVE_PLACEHOLDER:
                self.embeddings_work = bool(embedding)
                self.embeddings_missing = self.embeddings_missing or not embedding
            found = {'processed_summary': summary, 'tags': tags, 'embedding': embedding}
            updates = {field: value for field, value in found.items() if value is not None and missing[field]}
            if updates:
                # Only while the text is unchanged: a scrub or delete during analysis wins
                ClipboardEvent.query.filter(ClipboardEvent.id == event_id, ClipboardEvent.raw_content == text) \
                    .update(updates, synchronize_session=False)
                self.db.session.commit()
            if not any(missing[field] and found[field] is None for field in ('processed_summary', 'tags')):
                self.ollama_failed.pop(event_id, None)
            elif asked and self.llm_processor.available:
                # Only when Ollama was there before and after; being away is no failure of this copy
                self.ollama_failed[event_id] = (self.ollama_failed.get(event_id, (0,))[0] + 1, time.monotonic())
            print(f"   Analysed event {event_id}, summary: {bool(summary)}")

    def save_embedding(self, event_id: int):
        """Make a new copy findable by meaning; when this fails, its analysis tries again"""
        with self.app.app_context():
            copy = ClipboardEvent.query.filter(ClipboardEvent.id == event_id, ClipboardEvent.embedding.is_(None))
            text = copy.with_entities(ClipboardEvent.raw_content).scalar()
            self.db.session.commit()
            if not text or text == SENSITIVE_PLACEHOLDER:
                return
            embedding = self.llm_processor.generate_embedding(text)
            if embedding:
                self.embeddings_work = True
                # Only while the text is unchanged: a scrub or delete meanwhile wins
                copy.filter(ClipboardEvent.raw_content == text).update({'embedding': embedding}, synchronize_session=False)
                self.db.session.commit()

    def queue_unfinished_analysis(self, limit: int = 100) -> int:
        """Queue the newest copies saved without an embedding, e.g. when capture stopped before analysing them"""
        with self.app.app_context():
            ids = [event_id for (event_id,) in self.db.session.query(ClipboardEvent.id).filter(
                # Older versions stored a missing embedding as JSON null rather than NULL
                or_(ClipboardEvent.embedding.is_(None), cast(ClipboardEvent.embedding, Text) == 'null'),
                ClipboardEvent.raw_content.notin_(['', SENSITIVE_PLACEHOLDER]),
            ).order_by(ClipboardEvent.id.desc()).limit(limit)]
        self.embeddings_missing = len(ids) == limit
        for event_id in ids:
            self.embedding_queue.put(event_id)
            self.analysis_queue.put(event_id)
        return len(ids)

    def queue_missing_summaries(self, limit: int = 20) -> int:
        """Queue copies of the last month without a summary or tags, saved while Ollama was off or failed"""
        # unfinished_tasks counts the copy being analysed right now too
        if self.analysis_queue.unfinished_tasks or not self.llm_processor.available:
            return 0
        # Three tries at once, then after 1, 2, 4... hours: Ollama may recover, but one copy may always fail
        now = time.monotonic()
        waiting = [event_id for event_id, (times, last) in self.ollama_failed.items()
                   if times >= 3 and now < last + 3600 * 2 ** (times - 3)]
        with self.app.app_context():
            ids = [event_id for (event_id,) in self.db.session.query(ClipboardEvent.id).filter(
                or_(ClipboardEvent.processed_summary.is_(None), ClipboardEvent.processed_summary == '',
                    ClipboardEvent.tags.is_(None)),
                ClipboardEvent.raw_content.notin_(['', SENSITIVE_PLACEHOLDER]),
                ClipboardEvent.id.notin_(waiting),
                ClipboardEvent.timestamp >= datetime.utcnow() - timedelta(days=30),
            ).order_by(ClipboardEvent.id.desc()).limit(limit)]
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
                newest = self.db.session.query(func.max(model.id), column).filter(
                    model.embedding.is_(None),
                    column.notin_(['', SENSITIVE_PLACEHOLDER]),
                    ~exists().where(known_text == column, known.embedding.isnot(None)),
                ).group_by(column).order_by(func.max(model.id).desc()).limit(limit).all()
                # End the read transaction before the slow part
                self.db.session.commit()
                embeddings = self.llm_processor.generate_embeddings([text for _, text in newest]) if newest else None
                if newest and not embeddings:
                    # Without the model or the internet each try takes over a minute, and cleanup waits for it
                    self.embed_again_at = time.monotonic() + 600
                    break
                self.embeddings_work = self.embeddings_work or bool(embeddings)
                # By id, as scrub locks them: each would otherwise wait for a row the other holds
                for (event_id, text), embedding in sorted(zip(newest, embeddings or []), key=lambda pair: pair[0][0]):
                    # Only while the text is unchanged: a scrub or delete meanwhile wins
                    embedded += model.query.filter(model.id == event_id, column == text) \
                        .update({'embedding': embedding}, synchronize_session=False)
                self.db.session.commit()
        return embedded

    def remove_deleted_images(self):
        """Remove image files of events deleted through the API, which cannot reach this folder, or never saved"""
        with self._image_lock, self.app.app_context():
            self.db.session.add_all(DeletedImage(path=path) for path in self.unsaved_images)
            self.db.session.commit()
            for path in self.unsaved_images:
                images.mark_saved(path)
            self.unsaved_images.clear()
            images.remove_deleted_images()

    def remove_old_events(self, days: int) -> int:
        """Delete events older than days, and their images once unused. Returns how many were deleted."""
        cutoff = datetime.utcnow() - timedelta(days=days)
        deleted = 0
        with self.app.app_context():
            # In steps: a long history at once takes gigabytes, and starts over when capture stops meanwhile
            # Locked first and by id, as scrub does: each would otherwise wait for a row the other holds
            for model in (ClipboardEvent, ActivityEvent, CommandEvent):
                while ids := [event_id for (event_id,) in self.db.session.query(model.id).filter(
                        model.timestamp < cutoff).order_by(model.id).limit(500).with_for_update()]:
                    if model is ClipboardEvent:
                        paths = self.db.session.query(ClipboardEvent.image_path).filter(
                            ClipboardEvent.id.in_(ids), ClipboardEvent.image_path.isnot(None)).distinct().all()
                        self.db.session.add_all(DeletedImage(path=path) for (path,) in paths)
                        OCRResult.query.filter(OCRResult.clipboard_event_id.in_(ids)).delete(synchronize_session=False)
                    model.query.filter(model.id.in_(ids)).delete(synchronize_session=False)
                    self.db.session.commit()
                    deleted += len(ids)
        self.remove_deleted_images()
        return deleted

    def report_status(self, state: str):
        """Tell the dashboard that capture is running, paused or stopped"""
        try:
            with self.app.app_context():
                self.db.session.merge(CaptureStatus(id=1, state=state, seen_at=datetime.utcnow()))
                self.db.session.commit()
        except Exception as e:
            print(f"   Could not report the capture status: {e}")

    @staticmethod
    def _follow_clock():
        """Date the pause anew when the clock was set back in it, or what runs now would look older than the pause"""
        try:
            now = time.time()
            if os.stat(PAUSE_FILE).st_mtime > now:
                os.utime(PAUSE_FILE, (now - 5, now - 5))
        except OSError:
            pass  # Not paused

    def _status_loop(self):
        """On its own, or a long cleanup would look like a capture that stopped"""
        reported, reported_at = None, 0.0
        while not self._stop_event.wait(2):
            # The dashboard hears about a pause at once, and every 30 seconds that capture is alive
            state = 'paused' if self.paused() else 'running'
            self._follow_clock()
            # By the clock on the wall, which goes on while the laptop sleeps; abs in case it is set back
            if state != reported or abs(time.time() - reported_at) > 30:
                self.report_status(state)
                reported, reported_at = state, time.time()

    def _cleanup_loop(self):
        last_retention: Optional[float] = None
        while not self._stop_event.wait(30):
            try:
                self.save_waiting()
                if RETENTION_DAYS > 0 and (last_retention is None or time.monotonic() - last_retention > 3600):
                    last_retention = time.monotonic()
                    if deleted := self.remove_old_events(RETENTION_DAYS):
                        print(f"   Deleted {deleted} events older than {RETENTION_DAYS} days")
                self.remove_deleted_images()
                # unfinished_tasks counts the copy being analysed right now too
                if self.embeddings_missing and self.embeddings_work and not self.analysis_queue.unfinished_tasks:
                    self.queue_unfinished_analysis()
                self.queue_missing_summaries()
                if time.monotonic() >= self.embed_again_at:
                    self.embed_new_texts()
            except Exception as e:
                # The failed app context already removed its session, which rolled it back
                print(f"   Cleanup failed: {e}")

    def _embedding_loop(self):
        while (event_id := self.embedding_queue.get()) is not None:
            try:
                self.save_embedding(event_id)
            except Exception as e:
                print(f"   Embedding of event {event_id} failed: {e}")

    def _analysis_loop(self):
        # Here and not in start: with a long history this takes seconds, and capture must not wait for it
        try:
            if unfinished := self.queue_unfinished_analysis():
                print(f"   Analysing {unfinished} copies saved without it")
        except Exception as e:
            print(f"   Could not look for unfinished copies: {e}")
        while (event_id := self.analysis_queue.get()) is not None:
            try:
                self.analyse_clipboard_event(event_id)
            except Exception as e:
                print(f"   Analysis of event {event_id} failed: {e}")
                self.embeddings_missing = True
            self.analysis_queue.task_done()
        self.analysis_queue.task_done()

    def _on_activity_event(self, activity_data: Dict[str, Any]):
        """Handle activity change event. False when it came in a pause"""
        if self.paused():
            return False
        if is_excluded(activity_data):
            return
        activity_data = filter_window(activity_data) or activity_data
        # Not which one: the terminal or the system log would keep it after a delete
        print("\n🪟 Window")

        self._save('activity', ActivityEvent(
            timestamp=activity_data['timestamp'],
            window_title=activity_data['window_title'],
            application=activity_data['application'],
            url=activity_data.get('url'),
            event_metadata=json.dumps({
                'timestamp': utc_iso(activity_data['timestamp']),
            })
        ))

    def _on_command_event(self, command_data: Dict[str, Any]):
        """Handle command execution event"""
        # A long command started during a pause arrives when it ends, maybe after the pause. Times are whole seconds
        started = command_data['timestamp'].replace(tzinfo=timezone.utc).timestamp()
        if self._in_a_pause(command_data.get('since', started), command_data.get('until', started)):
            return
        command = filter_command(command_data['command'])
        print("\n💻 Command")

        self._save('command', CommandEvent(
            command=command,
            # When it ran, from the history file, not when capture read it
            timestamp=command_data['timestamp'],
            user_name=command_data.get('user'),
            working_directory=filter_sensitive_content(command_data.get('cwd') or '') or None,
            exit_code=command_data.get('exit_code'),
            event_metadata=json.dumps({
                'shell': command_data.get('shell'),
                'timestamp': utc_iso(command_data['timestamp']),
                'duration': command_data.get('duration'),
            })
        ))

    def start(self):
        """Start orchestrator"""
        if self.running:
            return

        self.running = True
        self.unsaved_images |= images.left_unsaved()
        print("🚀 Event Orchestrator started")

        self.analysis_thread = threading.Thread(target=self._analysis_loop, daemon=True)
        self.analysis_thread.start()
        self._stop_event.clear()
        self.report_status('paused' if self.paused() else 'running')
        self.image_thread = threading.Thread(target=self._image_loop, daemon=True)
        self.image_thread.start()
        for loop in (self._status_loop, self._cleanup_loop, self._embedding_loop):
            threading.Thread(target=loop, daemon=True).start()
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
        self._stop_event.set()
        if self.image_thread:
            self.image_thread.join(timeout=5)
        self.save_waiting()
        if self.waiting:
            print(f"   {len(self.waiting)} events are lost: the database is still away")
        self.embedding_queue.put(None)
        self.analysis_queue.put(None)
        self.report_status('stopped')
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
