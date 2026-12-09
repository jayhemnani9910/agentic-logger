import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'backend'))


@pytest.fixture(scope='session')
def app():
    from app import create_app
    return create_app('testing')


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture(autouse=True)
def no_real_desktop(monkeypatch, tmp_path):
    """Keep every test away from the real clipboard, display and pause file"""
    for name in ('DISPLAY', 'WAYLAND_DISPLAY'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr('agents.orchestrator.PAUSE_FILE', str(tmp_path / 'paused'))
