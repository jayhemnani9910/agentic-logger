#!/usr/bin/env python3
"""
Local Agent Runner - Runs monitoring agents on this machine and saves to the Docker database

Usage:
    python local_agent_runner.py
"""

import fcntl
import os
import re
import signal
import sys
import time
from urllib.parse import quote

ROOT = os.path.dirname(os.path.abspath(__file__))

# Exit status the autostart service does not restart after, see capture.sh
ALREADY_RUNNING = 75

# Add backend to path
sys.path.append(os.path.join(ROOT, 'backend'))


def exclusions_lost(env_file: str) -> bool:
    """Whether .env names windows to exclude in a line that cannot be read, as when each word has its own quotes"""
    from dotenv.parser import parse_stream
    if not os.path.exists(env_file):
        return False
    with open(env_file, encoding='utf-8', errors='replace') as f:
        # Another setting that misses a closing quote takes this line with it
        return any(line.key != 'EXCLUDE_WINDOWS'
                   and re.search(r'^\s*(export\s+)?EXCLUDE_WINDOWS\s*[=:]', line.original.string, re.MULTILINE)
                   for line in parse_stream(f))


try:
    from dotenv import dotenv_values, load_dotenv
    # Before the agent imports, which read OLLAMA_*, IMAGE_DIR and the rest at import time;
    # only when run, so importing this file (as the tests do) never reads a real .env
    if __name__ == '__main__':
        load_dotenv(os.path.join(ROOT, '.env'))
        if exclusions_lost(os.path.join(ROOT, '.env')):
            print("❌ The EXCLUDE_WINDOWS line in .env cannot be read, so those windows would be saved. "
                  "Write it without quotes: EXCLUDE_WINDOWS=KeePassXC,My Bank "
                  "and look for a quote left open in the lines above it")
            sys.exit(1)

    import psycopg2
    from flask import Flask
    from sqlalchemy import event
    from extensions import db
    from agents.orchestrator import EventOrchestrator
    from models_extended import upgrade_schema
except ImportError as e:
    print(f"❌ Import error: {e}")
    print("Install dependencies with: pip install -r backend/requirements.txt")
    sys.exit(1)


def database_url() -> str:
    """Where capture writes: POSTGRES_URL, else the Docker database with POSTGRES_PASSWORD"""
    url = os.getenv('POSTGRES_URL')
    if not url:
        password = os.getenv('POSTGRES_PASSWORD') or 'postgres'
        return f'postgresql://postgres:{quote(password, safe="")}@localhost:5432/agentic_logger'
    # psql takes this spelling, SQLAlchemy does not
    url = re.sub(r'^postgres:', 'postgresql:', url)
    # Older setup.sh wrote the container's host name, which only resolves inside Docker
    return re.sub(r'@postgres(?=[:/])', '@localhost', url)


def follow_password(engine, env_file: str):
    """Connect with the password that is in .env by then: ./setup.sh may change it while capture runs"""
    def in_file():
        return dotenv_values(env_file).get('POSTGRES_PASSWORD') or 'postgres'

    if os.getenv('POSTGRES_URL') or in_file() != (os.getenv('POSTGRES_PASSWORD') or 'postgres'):
        return  # The password does not come from the file

    @event.listens_for(engine, 'do_connect')
    def connect(dialect, _record, args, options):
        if (password := in_file()) != options.get('password'):
            try:
                return dialect.connect(*args, **{**options, 'password': password})
            except psycopg2.OperationalError:
                pass  # Written to the file, but ./setup.sh did not run yet: go on with the old one


def create_db_app(postgres_url: str) -> Flask:
    """Create a minimal Flask app that owns the database connection"""
    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = postgres_url
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    app.config['SQLALCHEMY_ENGINE_OPTIONS'] = {'hide_parameters': True}  # An error message would quote the history
    db.init_app(app)

    with app.app_context():
        follow_password(db.engine, os.path.join(ROOT, '.env'))
        db.create_all()
        upgrade_schema()

    return app


def scrub_saved_events(app: Flask, apply: bool):
    """Print which saved events hold credentials, and replace them when apply is set"""
    from images import remove_deleted_images
    from scrub import scrub

    with app.app_context():
        found = scrub(apply=apply, remove_images=False)
        # A running capture does this itself within a minute, and knows which image it is saving right now
        if apply and (lock := take_capture_lock()):
            remove_deleted_images()
            lock.close()
    for kind, ids in found.items():
        print(f"{kind}: {len(ids)} event(s) with credentials {ids[:20]}{' ...' if len(ids) > 20 else ''}")
    if apply:
        print("Replaced them with the placeholder.")
    elif any(found.values()):
        print("Nothing changed. Run ./scrub.sh --apply to replace them.")


def take_capture_lock():
    """Open file holding the lock, None when another capture is running, which would save everything twice"""
    path = os.path.expanduser('~/.local/share/agentic_logger/capture.lock')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lock = open(path, 'w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        return None
    return lock


class Output:
    """Prints as usual until the terminal is gone, then nowhere: a failed print would stop events from being saved"""

    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        return self._try('write', text)

    def flush(self):
        self._try('flush')

    def _try(self, method, *args):
        try:
            return getattr(self.stream, method)(*args)
        except OSError:
            self.stream = open(os.devnull, 'w')

    def __getattr__(self, name):
        return getattr(self.stream, name)


def main():
    """Main entry point"""
    sys.stdout, sys.stderr = Output(sys.stdout), Output(sys.stderr)
    print("🎯 Local Agent Runner for Agentic Logger")
    print("=" * 50)

    postgres_url = database_url()

    try:
        psycopg2.connect(postgres_url).close()
        print("✅ Database connection verified")
    except Exception as e:
        print(f"❌ Cannot connect to database: {e}")
        print("Make sure Docker containers are running:")
        print("   docker compose up -d postgres")
        sys.exit(1)

    if '--scrub' in sys.argv:
        scrub_saved_events(create_db_app(postgres_url), apply='--apply' in sys.argv)
        return

    lock = take_capture_lock()  # Held until this process ends
    if not lock:
        print("❌ Capture is already running")
        sys.exit(ALREADY_RUNNING)

    # systemd and kill send SIGTERM, a closed terminal SIGHUP; stop the same way as with Ctrl+C
    stop_signals = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
    stopping = []

    def on_stop(*_):
        # A closed terminal can send two signals; the second one must not cut the stop short
        for received in stop_signals:
            signal.signal(received, signal.SIG_IGN)
        stopping.append(True)  # psycopg2 can swallow the exception when it comes in the middle of a query
        raise KeyboardInterrupt
    for received in stop_signals:
        # Started with nohup, it goes on when the terminal is closed
        if received != signal.SIGHUP or signal.getsignal(received) != signal.SIG_IGN:
            signal.signal(received, on_stop)

    orchestrator = None
    try:
        orchestrator = EventOrchestrator(create_db_app(postgres_url), db)
        print(f"📋 Clipboard platform: {orchestrator.clipboard_watcher.platform}")
        orchestrator.start()

        print("\n🎯 Local agents are monitoring...")
        print("🌐 Frontend at http://localhost:3000 will show the data")
        if orchestrator.paused():
            print("⏸️  Paused: nothing is saved until ./capture.sh resume")
        print("\nPress Ctrl+C to stop")

        while orchestrator.running and not stopping:
            time.sleep(1)
        raise KeyboardInterrupt
    except KeyboardInterrupt:
        print("\n🛑 Stopping agents...")
        if orchestrator:
            orchestrator.stop()
            sys.stdout.flush()
            os._exit(0)  # All is saved. Python's own exit crashes when the search model is still at work in its thread


if __name__ == '__main__':
    main()
