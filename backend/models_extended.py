"""
Extended SQLAlchemy Models for Activity Logger
"""
try:
    from models import db
    from extensions import utc_iso
except ImportError:
    from .models import db
    from .extensions import utc_iso

from datetime import datetime
from sqlalchemy import String, Text, DateTime, Integer, Float, ForeignKey, JSON, text

# Brings databases created from an older init.sql up to the models. Safe to rerun.
SCHEMA_UPGRADES = [
    "ALTER TABLE clipboard_events ADD COLUMN IF NOT EXISTS embedding JSON",
    "ALTER TABLE clipboard_events ADD COLUMN IF NOT EXISTS event_metadata JSON",
    # Only when needed: it rewrites the whole table
    "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() "
    "AND table_name = 'clipboard_events' AND column_name = 'tags' AND character_maximum_length = 1000) THEN "
    "ALTER TABLE clipboard_events ALTER COLUMN tags TYPE VARCHAR(1000) USING tags::text; END IF; END $$",
    "CREATE TABLE IF NOT EXISTS capture_status (id INTEGER PRIMARY KEY, state VARCHAR(20) NOT NULL, "
    "seen_at TIMESTAMP NOT NULL)",
    "CREATE TABLE IF NOT EXISTS deleted_images (id SERIAL PRIMARY KEY, path VARCHAR(500) NOT NULL, "
    "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)",
    "ALTER TABLE activity_events ADD COLUMN IF NOT EXISTS embedding JSON",
    "ALTER TABLE command_events ADD COLUMN IF NOT EXISTS embedding JSON",
    "CREATE INDEX IF NOT EXISTS idx_ocr_clipboard_event ON ocr_results(clipboard_event_id)",
    "UPDATE clipboard_events SET event_metadata = (event_metadata #>> '{}')::json "
    "WHERE json_typeof(event_metadata) = 'string'",
]

# The same embeddings in a form PostgreSQL can compare by itself. It fills this column in from the JSON one,
# so nothing else has to know about it. Anything but a list of 384 numbers is left out.
VECTOR_COLUMN = '''ALTER TABLE {table} ADD COLUMN IF NOT EXISTS embedding_vector vector(384)
    GENERATED ALWAYS AS (CASE WHEN json_typeof(embedding) = 'array' THEN
        CASE WHEN json_array_length(embedding) = 384 THEN embedding::text::vector(384) END END) STORED'''


def upgrade_schema():
    """Apply SCHEMA_UPGRADES on PostgreSQL. Needs an app context."""
    if db.engine.dialect.name != 'postgresql':
        return
    for statement in SCHEMA_UPGRADES:
        db.session.execute(text(statement))
    db.session.commit()
    _add_vector_columns()


def _add_vector_columns():
    """Make semantic search fast where pgvector is installed; without it, search compares in Python"""
    if not db.session.execute(text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).scalar():
        print('pgvector is not installed, so semantic search is slow on a long history. ./setup.sh installs it.')
        return
    try:
        db.session.execute(text('CREATE EXTENSION IF NOT EXISTS vector'))
        for table in ('clipboard_events', 'activity_events', 'command_events'):
            db.session.execute(text(VECTOR_COLUMN.format(table=table)))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        print(f'Could not set up pgvector, semantic search stays slow: {e}')


class ClipboardEvent(db.Model):
    """Clipboard copy/paste events"""
    __tablename__ = 'clipboard_events'
    
    id = db.Column(Integer, primary_key=True)
    timestamp = db.Column(DateTime, default=datetime.utcnow, index=True)
    content_type = db.Column(String(50))
    raw_content = db.Column(Text)
    source_app = db.Column(String(255))
    source_url = db.Column(String(500))
    processed_summary = db.Column(Text)
    tags = db.Column(String(1000))
    image_path = db.Column(String(500))
    created_at = db.Column(DateTime, default=datetime.utcnow)

    embedding = db.Column(JSON, nullable=True)
    event_metadata = db.Column(JSON, nullable=True)
    
    ocr_results = db.relationship('OCRResult', backref='clipboard_event', cascade='all, delete-orphan')

    def to_dict(self):
        return {
            'id': self.id,
            'timestamp': utc_iso(self.timestamp),
            'content_type': self.content_type,
            'content': self.raw_content[:500] if self.raw_content else '',
            'app': self.source_app,
            'url': self.source_url,
            'summary': self.processed_summary,
            'tags': [tag.strip() for tag in self.tags.split(',') if tag.strip()] if self.tags else [],
        }


class ActivityEvent(db.Model):
    """Active window/application tracking"""
    __tablename__ = 'activity_events'
    
    id = db.Column(Integer, primary_key=True)
    timestamp = db.Column(DateTime, default=datetime.utcnow, index=True)
    window_title = db.Column(String(500))
    application = db.Column(String(255))
    url = db.Column(String(500))
    event_metadata = db.Column(String(2000))
    created_at = db.Column(DateTime, default=datetime.utcnow)
    # Only on one of the events with the same title
    embedding = db.Column(JSON, nullable=True)

    def to_dict(self):
        return {
            'id': self.id,
            'timestamp': utc_iso(self.timestamp),
            'window_title': self.window_title,
            'application': self.application,
            'url': self.url,
        }


class CommandEvent(db.Model):
    """Shell command execution tracking"""
    __tablename__ = 'command_events'
    
    id = db.Column(Integer, primary_key=True)
    timestamp = db.Column(DateTime, default=datetime.utcnow, index=True)
    command = db.Column(Text)
    user_name = db.Column(String(100))
    working_directory = db.Column(String(500))
    exit_code = db.Column(Integer)
    event_metadata = db.Column(String(2000))
    created_at = db.Column(DateTime, default=datetime.utcnow)
    # Only on one of the events with the same command
    embedding = db.Column(JSON, nullable=True)

    def to_dict(self):
        return {
            'id': self.id,
            'timestamp': utc_iso(self.timestamp),
            'command': self.command,
            'folder': self.working_directory,
            'user': self.user_name,
            'exit_code': self.exit_code,
        }


class OCRResult(db.Model):
    """OCR processing results for clipboard images"""
    __tablename__ = 'ocr_results'
    
    id = db.Column(Integer, primary_key=True)
    clipboard_event_id = db.Column(Integer, ForeignKey('clipboard_events.id', ondelete='CASCADE'), index=True)
    extracted_text = db.Column(Text)
    confidence = db.Column(Float)
    timestamp = db.Column(DateTime, default=datetime.utcnow, index=True)
    created_at = db.Column(DateTime, default=datetime.utcnow)


class DeletedImage(db.Model):
    """Image file of a deleted event, removed from disk by the capture process that owns the folder"""
    __tablename__ = 'deleted_images'

    id = db.Column(Integer, primary_key=True)
    path = db.Column(String(500), nullable=False)
    created_at = db.Column(DateTime, default=datetime.utcnow)


class CaptureStatus(db.Model):
    """What the capture process last said about itself, in one row"""
    __tablename__ = 'capture_status'

    id = db.Column(Integer, primary_key=True, autoincrement=False)
    state = db.Column(String(20), nullable=False)
    seen_at = db.Column(DateTime, nullable=False)
