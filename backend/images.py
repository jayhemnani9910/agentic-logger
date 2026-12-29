"""
Remove image files of deleted events, from the process that owns the image folder
"""
import contextlib
import glob
import os

from agents import ocr_agent
from extensions import db
from models_extended import ClipboardEvent, DeletedImage


def left_unsaved() -> set:
    """Images an earlier capture stored without saving their event"""
    # Only names capture gives, as the user may keep other files there
    markers = glob.glob(os.path.join(glob.escape(ocr_agent.IMAGE_DIR), '[0-9a-f]' * 64 + '.png' + ocr_agent.UNSAVED))
    return {marker.removesuffix(ocr_agent.UNSAVED) for marker in markers}


def mark_saved(path: str):
    with contextlib.suppress(OSError):  # Left there, the next start looks at the image again
        os.remove(path + ocr_agent.UNSAVED)


def remove_deleted_images():
    """Remove queued image files that no event uses, only inside IMAGE_DIR. Needs an app context."""
    queued = DeletedImage.query.all()
    if not queued:
        return
    # Read once: asking for each image takes many seconds on a long history, and capture waits for this
    used = {os.path.basename(path) for (path,) in db.session.query(ClipboardEvent.image_path).filter(
        ClipboardEvent.image_path.isnot(None))}
    for deleted in queued:
        # Only the file name: after a restore on another machine the saved folder is not the one used here
        name = os.path.basename(deleted.path)
        path = os.path.join(ocr_agent.IMAGE_DIR, name)
        if name not in used and os.path.isfile(path):
            os.remove(path)
        db.session.delete(deleted)
    db.session.commit()
