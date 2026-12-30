"""
Re-run the credential filter over events that are already saved
"""
import json

from agents.ocr_agent import SENSITIVE_PLACEHOLDER, WINDOW_FIELDS, filter_command, filter_picture_text, filter_sensitive_content
from extensions import db
from images import remove_deleted_images
from models_extended import ActivityEvent, ClipboardEvent, CommandEvent, DeletedImage, OCRResult

def _filtered(value, credential_filter=filter_sensitive_content):
    return credential_filter(value) if value else value


def _scrub_fields(row, fields, credential_filter=filter_sensitive_content) -> bool:
    """Filter the given text fields of a row in place, True if any changed"""
    changed = False
    for field in fields:
        value = getattr(row, field)
        if _filtered(value, credential_filter) != value:
            setattr(row, field, SENSITIVE_PLACEHOLDER)
            changed = True
    return changed


def _metadata_dict(metadata) -> dict:
    """Metadata as a dict; older rows hold it as a JSON string"""
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except ValueError:
            return {}
    return dict(metadata) if isinstance(metadata, dict) else {}


def _scrub_clipboard(event: ClipboardEvent) -> bool:
    changed = _scrub_fields(event, ('source_app', 'source_url'))

    metadata = _metadata_dict(event.event_metadata)
    activity = metadata.get('activity') or {}
    if any(_filtered(value) != value for value in activity.values()):
        metadata['activity'] = {key: _filtered(value) for key, value in activity.items()}
        event.event_metadata = metadata
        changed = True

    ocr_rows = OCRResult.query.filter_by(clipboard_event_id=event.id).all()
    texts = [event.raw_content] + [ocr.extracted_text for ocr in ocr_rows]
    if any(_filtered(text) != text for text in texts) or (
            event.image_path and any(filter_picture_text(text or '') != (text or '') for text in texts)):
        # The summary, tags and embedding were made from the secret too
        event.raw_content = SENSITIVE_PLACEHOLDER
        event.content_type = 'text'
        event.processed_summary = event.tags = None
        event.embedding = db.null()  # SQL NULL, not JSON null, so analysis recovery and search see it as missing
        for ocr in ocr_rows:
            ocr.extracted_text = SENSITIVE_PLACEHOLDER
        if event.image_path:
            db.session.add(DeletedImage(path=event.image_path))
        event.image_path = None
        # The content hash and sentiment were also made from the secret
        metadata.pop('sentiment', None)
        metadata['content'] = {'content_length': len(SENSITIVE_PLACEHOLDER), 'line_count': 1, 'word_count': 1}
        event.event_metadata = metadata
        changed = True
    return changed


def _in_steps(model, apply: bool, step: int = 500):
    """Every row of a table, a few at a time, so an event deleted meanwhile neither waits long nor breaks the scrub"""
    last = 0
    while True:
        rows = model.query.filter(model.id > last).order_by(model.id).limit(step)
        # Held only until the end of this step
        rows = (rows.with_for_update() if apply else rows).all()
        if not rows:
            return
        last = rows[-1].id
        yield from rows
        # Images are queued in the same commit, so an interrupted run still removes them later
        db.session.commit() if apply else db.session.rollback()


def scrub(apply: bool = False, remove_images: bool = True) -> dict:
    """Find saved events holding credentials; replace them only when apply is True. Needs an app context.
    Their images are queued; remove_images is for when no capture runs that might be saving the same image."""
    found = {'clipboard': [], 'activity': [], 'commands': []}

    # Without autoflush a dry run writes, and so locks, nothing
    with db.session.no_autoflush:
        for event in _in_steps(ClipboardEvent, apply):
            if _scrub_clipboard(event):
                found['clipboard'].append(event.id)
        for event in _in_steps(ActivityEvent, apply):
            if _scrub_fields(event, WINDOW_FIELDS):
                if event.window_title == SENSITIVE_PLACEHOLDER:
                    event.embedding = db.null()
                found['activity'].append(event.id)
        for event in _in_steps(CommandEvent, apply):
            scrubbed = _scrub_fields(event, ('command',), filter_command)
            if scrubbed:
                event.embedding = db.null()
            if _scrub_fields(event, ('working_directory',)) or scrubbed:
                # Tags the summary queue made from the command
                metadata = _metadata_dict(event.event_metadata)
                if metadata.pop('command_tags', None) is not None:
                    event.event_metadata = json.dumps(metadata)
                found['commands'].append(event.id)

    if not apply:
        return found

    # Analysis may have added a summary since the rows were read; from here on it finds the text changed
    ClipboardEvent.query.filter(ClipboardEvent.raw_content == SENSITIVE_PLACEHOLDER).filter(
        db.or_(ClipboardEvent.processed_summary.isnot(None), ClipboardEvent.tags.isnot(None))).update(
        {'processed_summary': None, 'tags': None, 'embedding': db.null()}, synchronize_session=False)
    db.session.commit()
    if remove_images:
        remove_deleted_images()
    return found
