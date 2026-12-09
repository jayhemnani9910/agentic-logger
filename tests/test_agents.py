import os
import time

import pytest

from agents.clipboard_watcher import ClipboardEventExtractor
from agents.command_logger import CommandLogger
from agents.ocr_agent import SENSITIVE_PLACEHOLDER, filter_sensitive_content


@pytest.mark.parametrize('text', [
    'password=hunter2',
    'API_KEY: abc123',
    'Authorization: Bearer abcdefghijklmnop',
    '-----BEGIN RSA PRIVATE KEY-----',
    'POSTGRES_PASSWORD=supersecret',
    'export GITHUB_TOKEN=abc123',
    'AWS_SECRET_ACCESS_KEY=abc123',
    'github_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz',
    'postgresql://user:hunter2@db.example.com/app',
    'curl -u admin:hunter2 https://example.com',
])
def test_credentials_are_filtered(text):
    assert filter_sensitive_content(text) == SENSITIVE_PLACEHOLDER


@pytest.mark.parametrize('text', ['pwd', 'my keyboard key is stuck', 'a secret recipe', 'max_tokens=4096',
                                  'https://example.com/path', 'git@github.com:user/repo.git'])
def test_ordinary_text_is_kept(text):
    assert filter_sensitive_content(text) == text


@pytest.mark.parametrize('content, expected', [
    ('https://example.com', 'url'),
    ('import os', 'code'),
    ('git status', 'command'),
    ('hello there', 'text'),
])
def test_content_type(content, expected):
    assert ClipboardEventExtractor.get_content_type(content) == expected


def wait_for(condition, seconds=3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not condition():
        time.sleep(0.02)
    return condition()


@pytest.fixture
def logger(tmp_path):
    bash = tmp_path / '.bash_history'
    zsh = tmp_path / '.zsh_history'
    bash.write_text('old\n')
    os.utime(bash, (1, 1))
    zsh.write_text(': 1700000000:0;old\n')
    command_logger = CommandLogger()
    command_logger.bash_history_file = str(bash)
    command_logger.zsh_history_file = str(zsh)
    yield command_logger, zsh
    command_logger.stop()


def append(path, *commands):
    with open(path, 'a') as history:
        for index, command in enumerate(commands):
            history.write(f': {1700000001 + index}:0;{command}\n')


def test_logs_every_new_command_in_order(logger):
    command_logger, zsh = logger
    seen = []
    command_logger.monitor_commands(lambda command: seen.append(command['command']), check_interval=0.05)
    assert command_logger.active_history == str(zsh)

    append(zsh, 'first', 'second', 'second')

    assert wait_for(lambda: len(seen) == 3)
    assert seen == ['first', 'second', 'second']


def test_keeps_logging_after_history_is_trimmed(logger):
    command_logger, zsh = logger
    seen = []
    command_logger.monitor_commands(lambda command: seen.append(command['command']), check_interval=0.05)

    zsh.write_text('')
    time.sleep(0.2)
    append(zsh, 'after')

    assert wait_for(lambda: seen == ['after'])


def test_stop_ends_monitoring(logger):
    command_logger, zsh = logger
    seen = []
    command_logger.monitor_commands(lambda command: seen.append(command['command']), check_interval=0.05)
    command_logger.stop()
    time.sleep(0.2)

    append(zsh, 'late')
    time.sleep(0.2)

    assert seen == []


def test_keeps_order_of_commands_in_the_same_second(logger):
    command_logger, zsh = logger
    seen = []
    command_logger.monitor_commands(lambda command: seen.append(command['command']), check_interval=0.05)

    with open(zsh, 'a') as history:
        history.write(': 1700000001:0;one\n: 1700000001:0;two\n: 1700000001:0;three\n')

    assert wait_for(lambda: len(seen) == 3)
    assert seen == ['one', 'two', 'three']


def test_logs_bash_and_zsh_side_by_side(logger, tmp_path):
    command_logger, zsh = logger
    bash = tmp_path / '.bash_history'
    seen = []
    command_logger.monitor_commands(lambda command: seen.append(command['command']), check_interval=0.05)

    append(zsh, 'from zsh')
    with open(bash, 'a') as history:
        history.write('#1700000005\nfrom bash\n')
    append(zsh, 'zsh again')

    assert wait_for(lambda: len(seen) == 3)
    assert sorted(seen) == ['from bash', 'from zsh', 'zsh again']


def test_joins_multi_line_zsh_commands(logger):
    command_logger, zsh = logger
    seen = []
    command_logger.monitor_commands(lambda command: seen.append(command['command']), check_interval=0.05)

    with open(zsh, 'a') as history:
        history.write(': 1700000001:0;for f in *; do\\\n  echo $f\\\ndone\n')

    assert wait_for(lambda: len(seen) == 1)
    assert seen == ['for f in *; do\n  echo $f\ndone']


@pytest.fixture
def orchestrator(app, monkeypatch):
    from agents.orchestrator import EventOrchestrator
    from extensions import db

    for name in ('DISPLAY', 'WAYLAND_DISPLAY'):
        monkeypatch.delenv(name, raising=False)
    orchestrator = EventOrchestrator(app, db)
    monkeypatch.setattr(orchestrator.llm_processor, '_check_ollama', lambda: False)
    monkeypatch.setattr(orchestrator.llm_processor, 'generate_embedding', lambda text: None)
    monkeypatch.setattr(orchestrator.activity_watcher, 'get_current', lambda: None)
    return orchestrator


def test_filtered_credential_is_saved_as_text(app, orchestrator):
    from models_extended import ClipboardEvent

    orchestrator._process_text_event('password=hunter2')

    with app.app_context():
        event = ClipboardEvent.query.order_by(ClipboardEvent.id.desc()).first()
        assert event.raw_content == SENSITIVE_PLACEHOLDER
        assert event.content_type == 'text'
