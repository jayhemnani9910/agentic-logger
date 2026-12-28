"""
Remove image files of deleted events, from the process that owns the image folder
"""
import os

from agents import ocr_agent
from extensions import db
from models_extended import ClipboardEvent, DeletedImage


def remove_deleted_images():
    """Remove queued image files that no event uses, only inside IMAGE_DIR. Needs an app context."""
    for deleted in DeletedImage.query.all():
        # Only the file name: after a restore on another machine the saved folder is not the one used here
        name = os.path.basename(deleted.path)
        path = os.path.join(ocr_agent.IMAGE_DIR, name)
        still_used = ClipboardEvent.query.filter(ClipboardEvent.image_path.endswith(f'/{name}', autoescape=True)).first()
        if not still_used and os.path.isfile(path):
            os.remove(path)
        db.session.delete(deleted)
    db.session.commit()
