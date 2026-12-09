"""
Shared Flask extensions
"""
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def utc_iso(value):
    """ISO string for a naive UTC datetime from the database, marked as UTC so browsers show local time"""
    if value is None:
        return None
    return value.isoformat() + 'Z' if value.tzinfo is None else value.isoformat()
