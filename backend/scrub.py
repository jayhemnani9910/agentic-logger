"""
Re-run the credential filter over events that are already saved
"""
import os

from agents.ocr_agent import SENSITIVE_PLACEHOLDER, filter_sensitive_content
from extensions import db
from models_extended import ActivityEvent, ClipboardEvent, CommandEvent, OCRResult

WINDOW_FIELDS = ('window_title', 'application', 'url')


def _filtered(value):
    return filter_sensitive_content(value) if value else value


def _scrub_fields(row, fields) -> bool:
    """Filter the given text fields of a row in place, True if any changed"""
    changed = False
    for field in fields:
        value = getattr(row, field)
        if _filtered(value) != value:
            setattr(row, field, SENSITIVE_PLACEHOLDER)
            changed = True
    return changed


def _scrub_clipboard(event: ClipboardEvent) -> bool:
    changed = _scrub_fields(event, ('source_app', 'source_url'))

    activity = (event.event_metadata or {}).get('activity') or {}
    if any(_filtered(value) != value for value in activity.values()):
        metadata = dict(event.event_metadata)
        metadata['activity'] = {key: _filtered(value) for key, value in activity.items()}
        event.event_metadata = metadata
        changed = True

    ocr_rows = OCRResult.query.filter_by(clipboard_event_id=event.id).all()
    texts = [event.raw_content] + [ocr.extracted_text for ocr in ocr_rows]
    if any(_filtered(text) != text for text in texts):
        # The summary, tags and embedding were made from the secret too
        event.raw_content = SENSITIVE_PLACEHOLDER
        event.content_type = 'text'
        event.processed_summary = event.tags = event.embedding = None
        for ocr in ocr_rows:
            ocr.extracted_text = SENSITIVE_PLACEHOLDER
        event.image_path = None
        changed = True
    return changed


def scrub(apply: bool = False) -> dict:
    """Find saved events holding credentials; replace them only when apply is True. Needs an app context."""
    found = {'clipboard': [], 'activity': [], 'commands': []}
    image_paths = set()

    for event in ClipboardEvent.query.order_by(ClipboardEvent.id):
        image_path = event.image_path
        if _scrub_clipboard(event):
            found['clipboard'].append(event.id)
            if image_path and not event.image_path:
                image_paths.add(image_path)
    for event in ActivityEvent.query.order_by(ActivityEvent.id):
        if _scrub_fields(event, WINDOW_FIELDS):
            found['activity'].append(event.id)
    for event in CommandEvent.query.order_by(CommandEvent.id):
        if _scrub_fields(event, ('command',)):
            found['commands'].append(event.id)

    if not apply:
        db.session.rollback()
        return found

    db.session.commit()
    # Remove an image only when no other event still points to it
    for path in image_paths:
        if not ClipboardEvent.query.filter_by(image_path=path).first() and os.path.exists(path):
            os.remove(path)
    return found
