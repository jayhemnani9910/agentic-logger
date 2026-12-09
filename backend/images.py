"""
Remove image files of deleted events, from the process that owns the image folder
"""
import os

from agents import ocr_agent
from extensions import db
from models_extended import ClipboardEvent, DeletedImage


def remove_deleted_images():
    """Remove queued image files that no event uses, only inside IMAGE_DIR. Needs an app context."""
    image_dir = os.path.realpath(ocr_agent.IMAGE_DIR)
    for deleted in DeletedImage.query.all():
        path = os.path.realpath(deleted.path)
        still_used = ClipboardEvent.query.filter_by(image_path=deleted.path).first()
        if not still_used and path.startswith(image_dir + os.sep) and os.path.exists(path):
            os.remove(path)
        db.session.delete(deleted)
    db.session.commit()
