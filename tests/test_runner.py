import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from local_agent_runner import database_url  # noqa: E402


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv('POSTGRES_URL', raising=False)
    monkeypatch.delenv('POSTGRES_PASSWORD', raising=False)


def test_default_is_the_docker_database():
    assert database_url() == 'postgresql://postgres:postgres@localhost:5432/agentic_logger'


def test_uses_the_compose_password(monkeypatch):
    monkeypatch.setenv('POSTGRES_PASSWORD', 'changed')
    assert database_url() == 'postgresql://postgres:changed@localhost:5432/agentic_logger'


def test_container_host_name_is_reached_through_localhost(monkeypatch):
    monkeypatch.setenv('POSTGRES_URL', 'postgresql://postgres:pw@postgres:5432/agentic_logger')
    assert database_url() == 'postgresql://postgres:pw@localhost:5432/agentic_logger'


def test_explicit_url_is_kept(monkeypatch):
    monkeypatch.setenv('POSTGRES_URL', 'postgresql://me:pw@db.local:6543/logs')
    assert database_url() == 'postgresql://me:pw@db.local:6543/logs'


def test_password_with_url_characters_is_encoded(monkeypatch):
    monkeypatch.setenv('POSTGRES_PASSWORD', 'p@ss/w:rd')
    assert database_url() == 'postgresql://postgres:p%40ss%2Fw%3Ard@localhost:5432/agentic_logger'
