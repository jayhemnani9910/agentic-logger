"""
Extended API routes for activity logging dashboard.

Provides REST endpoints for:
- Clipboard events
- Activity timeline
- Command history
- Semantic search
- System statistics
"""

from flask import request, jsonify, send_file
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, NamedTuple
from sqlalchemy import and_, cast, func, desc, or_
from sqlalchemy.dialects.postgresql import JSONB
import json
import os

from agents import ocr_agent

try:
    from models_extended import (
        ClipboardEvent, ActivityEvent, CommandEvent, OCRResult, DeletedImage, CaptureStatus
    )
    from models import db
    from extensions import utc_iso
    from request_args import MAX_HOURS, error_status, few_words, json_object, query_number, text, texts, whole
except ImportError:
    from .models_extended import (
        ClipboardEvent, ActivityEvent, CommandEvent, OCRResult, DeletedImage, CaptureStatus
    )
    from .models import db
    from .extensions import utc_iso
    from .request_args import MAX_HOURS, error_status, few_words, json_object, query_number, text, texts, whole


def _matches_all_words(columns, query_text):
    """Every word of the query appears in at least one of the columns, in any order"""
    words = [f'%{_escape_like(word)}%' for word in query_text.split()]
    return and_(*[or_(*[column.ilike(word) for column in columns]) for word in words])


def _escape_like(s):
    """Escape LIKE wildcard characters in user input."""
    return s.replace('\\', '\\\\').replace('%', r'\%').replace('_', r'\_')


def _filter_pattern(s):
    """The words of a list filter in their order. The lists show a line break or a tab between words as a space"""
    return '%' + '%'.join(map(_escape_like, s.split())) + '%'


def _content_flag(name):
    """SQL expression for a boolean in event_metadata's content section."""
    flag = cast(ClipboardEvent.event_metadata, JSONB)['content'][name].as_boolean()
    return func.coalesce(flag, False)


def _parse_metadata(raw_metadata):
    """Parse event_metadata, handling both string and dict forms."""
    if not raw_metadata:
        return {}
    if isinstance(raw_metadata, dict):
        return raw_metadata
    try:
        return json.loads(raw_metadata)
    except (json.JSONDecodeError, TypeError):
        return {}


def _content_icon(content_analysis):
    """Determine content icon based on content analysis flags."""
    if content_analysis.get('is_url'):
        return '\U0001f517'
    if content_analysis.get('is_code'):
        return '\U0001f4bb'
    if content_analysis.get('is_json'):
        return '\U0001f4cb'
    return '\U0001f4dd'


def _clipboard_item(e):
    return {
        'type': 'clipboard',
        'id': e.id,
        'timestamp': utc_iso(e.timestamp),
        'title': f"{e.content_type}: {e.source_app or 'Unknown'}",
        # The words themselves: many copies have much the same summary
        'summary': (e.raw_content or '')[:100] or e.processed_summary,
        'text': (e.raw_content or '')[:1000],
        'app': e.source_app,
        'tags': e.tags.split(',') if e.tags else [],
    }


def _activity_item(e):
    return {
        'type': 'activity',
        'id': e.id,
        'timestamp': utc_iso(e.timestamp),
        'title': e.application,
        'summary': e.window_title,
        'text': e.window_title,
        'app': e.application,
        'tags': [],
    }


def _command_item(e):
    return {
        'type': 'command',
        'id': e.id,
        'timestamp': utc_iso(e.timestamp),
        'title': e.working_directory or 'Shell Command',
        'summary': e.command,
        'text': e.command,
        'folder': e.working_directory,
        'exit_code': e.exit_code,
        'tags': [f"exit:{e.exit_code}"] if e.exit_code is not None else [],
    }


class Kind(NamedTuple):
    """One kind of captured event, for the views that show all of them together"""
    name: str
    model: Any
    searched: list
    item: Callable[[Any], dict]


KINDS = [
    Kind('clipboard', ClipboardEvent,
         [ClipboardEvent.raw_content, ClipboardEvent.processed_summary, ClipboardEvent.tags], _clipboard_item),
    Kind('activity', ActivityEvent,
         [ActivityEvent.window_title, ActivityEvent.application, ActivityEvent.url], _activity_item),
    Kind('commands', CommandEvent, [CommandEvent.command, CommandEvent.working_directory], _command_item),
]


def _item_time(item):
    """Sort key: as datetimes, because the ISO strings sort wrong when only some have microseconds"""
    return datetime.fromisoformat(item['timestamp'].removesuffix('Z'))


def _item_order(item):
    """Commands pasted together have the same second, so the id decides"""
    return _item_time(item), item['id']


def register_extended_routes(app):
    """Register all extended routes."""

    @app.route('/api/<kind>/<int:event_id>', methods=['DELETE'])
    def delete_event(kind, event_id):
        """Delete one captured event, its OCR results and, once unused, its image file."""
        model = {'clipboard': ClipboardEvent, 'activity': ActivityEvent, 'commands': CommandEvent}.get(kind)
        if model is None:
            return jsonify({'success': False, 'error': 'Not found'}), 404
        try:
            # Locked before its OCR row, in the order scrub takes them, or the two could wait for each other
            event = db.session.get(model, event_id, with_for_update=True)
            if not event:
                return jsonify({'success': False, 'error': 'Event not found'}), 404

            image_path = getattr(event, 'image_path', None)
            text_column = {'activity': ActivityEvent.window_title, 'commands': CommandEvent.command}.get(kind)
            if text_column is not None and event.embedding:
                # It stands for all events with this text, so search still finds the others
                twin = model.query.filter(text_column == getattr(event, text_column.key), model.id != event_id).first()
                if twin and not twin.embedding:
                    twin.embedding = event.embedding
            db.session.delete(event)
            # Always queued: capture removes the file only once no event uses it
            if image_path:
                db.session.add(DeletedImage(path=image_path))
            db.session.commit()
            return jsonify({'success': True, 'id': event_id}), 200
        except Exception as e:
            db.session.rollback()
            return jsonify({'success': False, 'error': str(e)}), 500
    
    @app.route('/api/clipboard', methods=['GET'])
    def get_clipboard_events():
        """Get clipboard events with advanced filtering."""
        try:
            # Query parameters
            limit = query_number('limit', 50)
            offset = query_number('offset', 0)
            content_type_filter = request.args.get('content_type', None)  # 'url', 'code', 'json', 'text', 'image'
            search_text = request.args.get('search', None)
            hours = query_number('hours', 24, high=MAX_HOURS)
            min_size = request.args.get('min_size', None, type=int)
            max_size = request.args.get('max_size', None, type=int)
            app_filter = request.args.get('app', None)
            
            # Build query
            query = ClipboardEvent.query
            
            # Time filter
            since = datetime.utcnow() - timedelta(hours=hours)
            query = query.filter(ClipboardEvent.timestamp >= since)
            
            # Search in all that the card shows
            if search_text:
                pattern = _filter_pattern(search_text)
                query = query.filter(
                    (ClipboardEvent.raw_content.ilike(pattern)) |
                    (ClipboardEvent.processed_summary.ilike(pattern)) |
                    (ClipboardEvent.source_app.ilike(pattern)) |
                    (ClipboardEvent.tags.ilike(pattern))
                )

            # App filter
            if app_filter:
                query = query.filter(ClipboardEvent.source_app.ilike(f'%{_escape_like(app_filter)}%'))
            
            # Size filters (filter by raw_content length)
            if min_size is not None:
                query = query.filter(func.length(ClipboardEvent.raw_content) >= min_size)
            if max_size is not None:
                query = query.filter(func.length(ClipboardEvent.raw_content) <= max_size)
            
            # Metadata-based content type filter
            # This checks the event_metadata JSON for detected content types
            if content_type_filter:
                if content_type_filter == 'image':
                    query = query.filter(ClipboardEvent.content_type == 'image')
                elif content_type_filter in ('url', 'code', 'json'):
                    query = query.filter(_content_flag(f'is_{content_type_filter}'))
                elif content_type_filter == 'text':
                    # Text is default when none of the others match
                    query = query.filter(
                        ~_content_flag('is_url'),
                        ~_content_flag('is_code'),
                        ~_content_flag('is_json'),
                        ClipboardEvent.content_type != 'image'
                    )
            
            # Get total count before pagination
            total = query.count()
            
            # Pagination and ordering
            events = query.order_by(desc(ClipboardEvent.timestamp), desc(ClipboardEvent.id)).limit(limit).offset(offset).all()
            
            # Parse metadata for response
            data = []
            for e in events:
                metadata = _parse_metadata(e.event_metadata)
                content_analysis = metadata.get('content', {})
                system_state = metadata.get('system', {})

                data.append({
                    'id': e.id,
                    'timestamp': utc_iso(e.timestamp),
                    'content_type': e.content_type,
                    'raw_content': e.raw_content[:200] if e.raw_content else None,
                    'source_app': e.source_app,
                    'source_url': e.source_url,
                    'summary': e.processed_summary,
                    'tags': e.tags.split(',') if e.tags else [],
                    'has_image': bool(e.image_path),
                    'ocr_count': len(e.ocr_results) if hasattr(e, 'ocr_results') else 0,
                    'created_at': utc_iso(e.created_at),
                    'event_metadata': {
                        'content_icon': _content_icon(content_analysis),
                        'content_length': content_analysis.get('content_length', 0),
                        'is_url': content_analysis.get('is_url', False),
                        'is_code': content_analysis.get('is_code', False),
                        'is_json': content_analysis.get('is_json', False),
                        'cpu_percent': system_state.get('cpu_percent'),
                        'memory_percent': system_state.get('memory_percent')
                    }
                })

            return jsonify({
                'success': True,
                'data': data,
                'pagination': {
                    'limit': limit,
                    'offset': offset,
                    'total': total
                }
            }), 200
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500
    
    
    @app.route('/api/activity', methods=['GET'])
    def get_activity_timeline():
        """Get activity/window tracking events with filtering."""
        try:
            limit = query_number('limit', 100)
            offset = query_number('offset', 0)
            app_filter = request.args.get('app', None)
            hours = query_number('hours', 24, high=MAX_HOURS)
            search_text = request.args.get('search', None)
            
            query = ActivityEvent.query
            
            # Time filter
            since = datetime.utcnow() - timedelta(hours=hours)
            query = query.filter(ActivityEvent.timestamp >= since)
            
            # Application filter
            if app_filter:
                query = query.filter(ActivityEvent.application.ilike(f'%{_escape_like(app_filter)}%'))

            # Search in window title and URL
            if search_text:
                pattern = _filter_pattern(search_text)
                query = query.filter(
                    (ActivityEvent.window_title.ilike(pattern)) |
                    (ActivityEvent.application.ilike(pattern)) |
                    (ActivityEvent.url.ilike(pattern))
                )
            
            total = query.count()
            events = query.order_by(desc(ActivityEvent.timestamp), desc(ActivityEvent.id)).limit(limit).offset(offset).all()
            
            # Parse metadata for response
            data = []
            for e in events:
                metadata = _parse_metadata(e.event_metadata)
                system_state = metadata.get('system', {})
                system_info = metadata.get('system_info', {})

                data.append({
                    'id': e.id,
                    'timestamp': utc_iso(e.timestamp),
                    'window_title': e.window_title,
                    'application': e.application,
                    'url': e.url,
                    'created_at': utc_iso(e.created_at),
                    'system_state': {
                        'cpu_percent': system_state.get('cpu_percent'),
                        'memory_percent': system_state.get('memory_percent')
                    },
                    'system_info': system_info,
                    'full_metadata': metadata
                })

            return jsonify({
                'success': True,
                'data': data,
                'pagination': {
                    'limit': limit,
                    'offset': offset,
                    'total': total
                }
            }), 200
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500


    @app.route('/api/commands', methods=['GET'])
    def get_command_history():
        """Get shell command execution history with filtering."""
        try:
            limit = query_number('limit', 100)
            offset = query_number('offset', 0)
            search_cmd = request.args.get('search', None)
            hours = query_number('hours', 24, high=MAX_HOURS)
            exit_code = request.args.get('exit_code', None, type=int)
            
            query = CommandEvent.query
            
            # Time filter
            since = datetime.utcnow() - timedelta(hours=hours)
            query = query.filter(CommandEvent.timestamp >= since)
            
            # Search filter
            if search_cmd:
                pattern = _filter_pattern(search_cmd)
                query = query.filter(CommandEvent.command.ilike(pattern) | CommandEvent.working_directory.ilike(pattern))
            
            # Exit code filter
            if exit_code is not None:
                if exit_code == 0:
                    query = query.filter(CommandEvent.exit_code == 0)
                else:
                    query = query.filter(CommandEvent.exit_code != 0)
            
            total = query.count()
            # History times have one-second steps; the id keeps commands from one second in order
            events = query.order_by(desc(CommandEvent.timestamp), desc(CommandEvent.id)).limit(limit).offset(offset).all()
            
            # Parse metadata for response
            data = []
            for e in events:
                metadata = _parse_metadata(e.event_metadata)
                system_state = metadata.get('system', {})
                system_info = metadata.get('system_info', {})

                data.append({
                    'id': e.id,
                    'timestamp': utc_iso(e.timestamp),
                    'command': e.command,
                    'user': e.user_name,
                    'working_dir': e.working_directory,
                    'exit_code': e.exit_code,
                    'success': None if e.exit_code is None else e.exit_code == 0,
                    'created_at': utc_iso(e.created_at),
                    'system_state': {
                        'cpu_percent': system_state.get('cpu_percent'),
                        'memory_percent': system_state.get('memory_percent')
                    },
                    'system_info': system_info,
                    'full_metadata': metadata
                })
            
            return jsonify({
                'success': True,
                'data': data,
                'pagination': {
                    'limit': limit,
                    'offset': offset,
                    'total': total
                }
            }), 200
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500
    
    
    @app.route('/api/search', methods=['POST'])
    def search_events():
        """Keyword search across clipboard, window and command events, newest first."""
        try:
            data = json_object()
            query_text = text(data.get('query'))
            event_types = [kind.name for kind in KINDS] if data.get('types') is None else texts(data['types'])
            limit = whole(data.get('limit'), 50)
            hours = whole(data.get('hours'), 0, high=MAX_HOURS)  # All time unless given
            few_words(query_text.split())
            
            if not query_text:
                return jsonify({'success': False, 'error': 'Query text required'}), 400
            
            since = datetime.utcnow() - timedelta(hours=hours) if hours else datetime.min
            results = []
            for kind in KINDS:
                if kind.name in event_types:
                    results += [kind.item(e) for e in kind.model.query.filter(
                        _matches_all_words(kind.searched, query_text), kind.model.timestamp >= since
                    ).order_by(kind.model.timestamp.desc(), kind.model.id.desc()).limit(limit)]

            results = sorted(results, key=_item_order, reverse=True)[:limit]
            return jsonify({
                'success': True,
                'query': query_text,
                'count': len(results),
                'data': results
            }), 200
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), error_status(e)
    
    
    @app.route('/api/timeline', methods=['GET'])
    def get_timeline():
        """Everything captured within some minutes of one moment, oldest first."""
        try:
            try:
                at = datetime.fromisoformat(request.args.get('at', ''))
            except ValueError:
                return jsonify({'success': False, 'error': 'at must be a time such as 2026-01-31T10:00:00Z'}), 400
            if at.tzinfo:
                at = at.astimezone(timezone.utc).replace(tzinfo=None)
            window = timedelta(minutes=query_number('minutes', 10, low=1, high=24 * 60))
            limit = query_number('limit', 100, low=1)
            types = request.args.get('types')

            items = []
            for kind in KINDS:
                if types is not None and kind.name not in types.split(','):
                    continue
                column, row = kind.model.timestamp, kind.model.id
                # The nearest on each side, so a busy stretch before the moment cannot push out what came after
                for side, order in (((column >= at - window) & (column < at), (column.desc(), row.desc())),
                                    ((column >= at) & (column <= at + window), (column, row))):
                    items += [kind.item(e) for e in kind.model.query.filter(side).order_by(*order).limit(limit)]
            before = [item for item in items if _item_time(item) < at]
            after = [item for item in items if _item_time(item) >= at]
            data = sorted(before, key=_item_order)[-limit:] + sorted(after, key=_item_order)[:limit]
            return jsonify({'success': True, 'data': data}), 200
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500


    @app.route('/api/capture', methods=['GET'])
    def get_capture_status():
        """Whether capture is running, paused or stopped, by what it last said about itself."""
        try:
            status = db.session.get(CaptureStatus, 1)
            state = status.state if status else 'stopped'
            # It reports every 30 seconds; silence means it was killed or the machine slept
            if status and datetime.utcnow() - status.seen_at > timedelta(seconds=90):
                state = 'stopped'
            return jsonify({
                'success': True,
                'state': state,
                'last_seen': utc_iso(status.seen_at) if status else None
            }), 200
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500


    @app.route('/api/stats', methods=['GET'])
    def get_system_stats():
        """Get system statistics."""
        try:
            hours = query_number('hours', 24, high=MAX_HOURS)
            since = datetime.utcnow() - timedelta(hours=hours)
            
            # Count events by type
            clipboard_count = ClipboardEvent.query.filter(
                ClipboardEvent.timestamp >= since
            ).count()
            
            activity_count = ActivityEvent.query.filter(
                ActivityEvent.timestamp >= since
            ).count()
            
            command_count = CommandEvent.query.filter(
                CommandEvent.timestamp >= since
            ).count()
            
            ocr_count = OCRResult.query.filter(
                OCRResult.timestamp >= since
            ).count()
            
            # Get top applications
            top_apps = db.session.query(
                ActivityEvent.application,
                func.count(ActivityEvent.id).label('count')
            ).filter(ActivityEvent.timestamp >= since).group_by(
                ActivityEvent.application
            ).order_by(desc(func.count(ActivityEvent.id))).limit(10).all()
            
            # Get top clipboard sources
            top_sources = db.session.query(
                ClipboardEvent.source_app,
                func.count(ClipboardEvent.id).label('count')
            ).filter(ClipboardEvent.timestamp >= since).group_by(
                ClipboardEvent.source_app
            ).order_by(desc(func.count(ClipboardEvent.id))).limit(10).all()
            
            return jsonify({
                'success': True,
                'period_hours': hours,
                'counts': {
                    'clipboard': clipboard_count,
                    'activity': activity_count,
                    'commands': command_count,
                    'ocr': ocr_count,
                    'total': clipboard_count + activity_count + command_count
                },
                'top_applications': [
                    {'app': app, 'count': count} for app, count in top_apps
                ] if top_apps else [],
                'top_clipboard_sources': [
                    {'app': app, 'count': count} for app, count in top_sources
                ] if top_sources else [],
                'timestamp': datetime.utcnow().isoformat()
            }), 200
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500
    
    
    @app.route('/api/clipboard/<int:event_id>/details', methods=['GET'])
    def get_clipboard_details(event_id):
        """Get full details of a clipboard event with all metadata parsed."""
        try:
            event = db.session.get(ClipboardEvent, event_id)
            if not event:
                return jsonify({'success': False, 'error': 'Event not found'}), 404
            
            # Parse metadata
            metadata = _parse_metadata(event.event_metadata)
            content_analysis = metadata.get('content', {})
            system_state = metadata.get('system', {})
            activity_context = metadata.get('activity', {})

            return jsonify({
                'success': True,
                'id': event.id,
                'timestamp': utc_iso(event.timestamp),
                'created_at': utc_iso(event.created_at),
                'basic': {
                    'content_type': event.content_type,
                    'source_app': event.source_app,
                    'source_url': event.source_url,
                    'summary': event.processed_summary,
                    'tags': event.tags.split(',') if event.tags else [],
                    'has_image': bool(event.image_path),
                    'image_path': event.image_path
                },
                'raw_data': {
                    'content': event.raw_content,
                    'length': len(event.raw_content) if event.raw_content else 0
                },
                'content_analysis': {
                    'icon': _content_icon(content_analysis),
                    'length': content_analysis.get('content_length', 0),
                    'is_url': content_analysis.get('is_url', False),
                    'is_code': content_analysis.get('is_code', False),
                    'is_json': content_analysis.get('is_json', False),
                    'line_count': content_analysis.get('line_count', 0),
                    'word_count': content_analysis.get('word_count', 0),
                    'hash': content_analysis.get('content_hash', '')
                },
                'system_state': {
                    'cpu_percent': system_state.get('cpu_percent'),
                    'memory_percent': system_state.get('memory_percent'),
                    'disk_percent': system_state.get('disk_percent'),
                    'process_count': system_state.get('process_count')
                },
                'activity_context': {
                    'app': activity_context.get('app'),
                    'window': activity_context.get('window')
                },
                'system_info': metadata.get('system_info', {}),
                'ocr_count': len(event.ocr_results) if hasattr(event, 'ocr_results') else 0,
                'full_metadata': metadata
            }), 200
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500
    
    
    @app.route('/api/activity/<int:event_id>/details', methods=['GET'])
    def get_activity_details(event_id):
        """Get full details of an activity event with all metadata parsed."""
        try:
            event = db.session.get(ActivityEvent, event_id)
            if not event:
                return jsonify({'success': False, 'error': 'Event not found'}), 404
            
            metadata = _parse_metadata(event.event_metadata)
            system_state = metadata.get('system', {})
            system_info = metadata.get('system_info', {})

            return jsonify({
                'success': True,
                'id': event.id,
                'timestamp': utc_iso(event.timestamp),
                'created_at': utc_iso(event.created_at),
                'basic': {
                    'window_title': event.window_title,
                    'application': event.application,
                    'url': event.url
                },
                'system_state': {
                    'cpu_percent': system_state.get('cpu_percent'),
                    'memory_percent': system_state.get('memory_percent'),
                    'disk_percent': system_state.get('disk_percent'),
                    'process_count': system_state.get('process_count')
                },
                'system_info': {
                    'os': system_info.get('os'),
                    'user': system_info.get('user'),
                    'machine': system_info.get('machine')
                },
                'full_metadata': metadata
            }), 200
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500
    
    
    @app.route('/api/commands/<int:event_id>/details', methods=['GET'])
    def get_command_details(event_id):
        """Get full details of a command event with all metadata parsed."""
        try:
            event = db.session.get(CommandEvent, event_id)
            if not event:
                return jsonify({'success': False, 'error': 'Event not found'}), 404
            
            metadata = _parse_metadata(event.event_metadata)
            system_state = metadata.get('system', {})
            system_info = metadata.get('system_info', {})
            success = None if event.exit_code is None else event.exit_code == 0
            status_icon = '❔' if success is None else '✅' if success else '❌'
            
            return jsonify({
                'success': True,
                'id': event.id,
                'timestamp': utc_iso(event.timestamp),
                'created_at': utc_iso(event.created_at),
                'basic': {
                    'command': event.command,
                    'user': event.user_name,
                    'working_directory': event.working_directory,
                    'exit_code': event.exit_code,
                    'status': status_icon,
                    'success': success
                },
                'system_state': {
                    'cpu_percent': system_state.get('cpu_percent'),
                    'memory_percent': system_state.get('memory_percent'),
                    'disk_percent': system_state.get('disk_percent'),
                    'process_count': system_state.get('process_count')
                },
                'system_info': {
                    'os': system_info.get('os'),
                    'user': system_info.get('user'),
                    'machine': system_info.get('machine')
                },
                'duration': metadata.get('duration', None),
                'full_metadata': metadata
            }), 200
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500
    
    
    @app.route('/api/clipboard/<int:event_id>/image', methods=['GET'])
    def get_clipboard_image(event_id):
        """The copied image of a clipboard event."""
        try:
            event = db.session.get(ClipboardEvent, event_id)
            # Only the file name: the folder has another path inside Docker than on the machine that saved it
            path = os.path.join(ocr_agent.IMAGE_DIR, os.path.basename(event.image_path)) if event and event.image_path else ''
            if not os.path.isfile(path):
                return jsonify({'success': False, 'error': 'Image not found'}), 404
            response = send_file(path, mimetype='image/png')
            # Otherwise any web page could show it in an <img>
            response.headers['Cross-Origin-Resource-Policy'] = 'same-origin'
            response.headers['X-Content-Type-Options'] = 'nosniff'
            return response
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500


    @app.route('/api/ocr/<int:clipboard_id>', methods=['GET'])
    def get_ocr_results(clipboard_id):
        """Get OCR results for a specific clipboard event."""
        try:
            results = OCRResult.query.filter(
                OCRResult.clipboard_event_id == clipboard_id
            ).all()
            
            return jsonify({
                'success': True,
                'clipboard_id': clipboard_id,
                'data': [{
                    'id': r.id,
                    'extracted_text': r.extracted_text,
                    'confidence': r.confidence,
                    'timestamp': utc_iso(r.timestamp)
                } for r in results]
            }), 200
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 500
