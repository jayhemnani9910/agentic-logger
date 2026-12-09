#!/usr/bin/env python3
"""
Local Agent Runner - Runs monitoring agents on this machine and saves to the Docker database

Usage:
    python local_agent_runner.py
"""

import os
import sys
import time
from urllib.parse import quote

ROOT = os.path.dirname(os.path.abspath(__file__))

# Add backend to path
sys.path.append(os.path.join(ROOT, 'backend'))

try:
    from dotenv import load_dotenv
    # Before the agent imports, which read OLLAMA_*, IMAGE_DIR and the rest at import time;
    # only when run, so importing this file (as the tests do) never reads a real .env
    if __name__ == '__main__':
        load_dotenv(os.path.join(ROOT, '.env'))

    import psycopg2
    from flask import Flask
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
        password = os.getenv('POSTGRES_PASSWORD', 'postgres')
        return f'postgresql://postgres:{quote(password, safe="")}@localhost:5432/agentic_logger'
    # Older setup.sh wrote the container's host name, which only resolves inside Docker
    return url.replace('@postgres:', '@localhost:')


def create_db_app(postgres_url: str) -> Flask:
    """Create a minimal Flask app that owns the database connection"""
    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = postgres_url
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    db.init_app(app)

    with app.app_context():
        db.create_all()
        upgrade_schema()

    return app


def scrub_saved_events(app: Flask, apply: bool):
    """Print which saved events hold credentials, and replace them when apply is set"""
    from scrub import scrub

    with app.app_context():
        found = scrub(apply=apply)
    for kind, ids in found.items():
        print(f"{kind}: {len(ids)} event(s) with credentials {ids[:20]}{' ...' if len(ids) > 20 else ''}")
    if apply:
        print("Replaced them with the placeholder.")
    elif any(found.values()):
        print("Nothing changed. Run ./scrub.sh --apply to replace them.")


def main():
    """Main entry point"""
    print("🎯 Local Agent Runner for Agentic Logger")
    print("=" * 50)

    postgres_url = database_url()

    try:
        psycopg2.connect(postgres_url).close()
        print("✅ Database connection verified")
    except Exception as e:
        print(f"❌ Cannot connect to database: {e}")
        print("Make sure Docker containers are running:")
        print("   docker compose up -d postgres redis")
        sys.exit(1)

    if '--scrub' in sys.argv:
        scrub_saved_events(create_db_app(postgres_url), apply='--apply' in sys.argv)
        return

    orchestrator = EventOrchestrator(create_db_app(postgres_url), db)
    print(f"📋 Clipboard platform: {orchestrator.clipboard_watcher.platform}")
    orchestrator.start()

    print("\n🎯 Local agents are monitoring...")
    print("🌐 Frontend at http://localhost:3000 will show the data")
    if orchestrator.paused():
        print("⏸️  Paused: nothing is saved until ./capture.sh resume")
    print("\nPress Ctrl+C to stop")

    try:
        while orchestrator.running:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n🛑 Stopping agents...")
        orchestrator.stop()


if __name__ == '__main__':
    main()
