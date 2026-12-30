import os
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import local_agent_runner  # noqa: E402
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


def test_the_short_spelling_of_the_url_works(monkeypatch):
    monkeypatch.setenv('POSTGRES_URL', 'postgres://me:pw@postgres:5432/logs')
    assert database_url() == 'postgresql://me:pw@localhost:5432/logs'


def test_explicit_url_is_kept(monkeypatch):
    monkeypatch.setenv('POSTGRES_URL', 'postgresql://me:pw@db.local:6543/logs')
    assert database_url() == 'postgresql://me:pw@db.local:6543/logs'


def test_password_with_url_characters_is_encoded(monkeypatch):
    monkeypatch.setenv('POSTGRES_PASSWORD', 'p@ss/w:rd')
    assert database_url() == 'postgresql://postgres:p%40ss%2Fw%3Ard@localhost:5432/agentic_logger'


def test_only_one_capture_runs(monkeypatch, tmp_path):
    monkeypatch.setenv('HOME', str(tmp_path))
    first = local_agent_runner.take_capture_lock()
    assert first and local_agent_runner.take_capture_lock() is None
    first.close()
    again = local_agent_runner.take_capture_lock()
    assert again
    again.close()


def test_scripts_can_be_run_after_a_clone():
    """git keeps the executable bit apart from the file, and it is easily lost"""
    root = os.path.join(os.path.dirname(__file__), '..')
    listed = subprocess.run(['git', 'ls-files', '-s', '*.sh'], cwd=root, capture_output=True, text=True)
    if listed.returncode:
        pytest.skip('not a git checkout')
    modes = {line.split()[3]: line.split()[0] for line in listed.stdout.splitlines()}
    for sourced in ('shell-hook.sh', 'sudo-user.sh'):
        modes.pop(sourced)
    assert modes and set(modes.values()) == {'100755'}, modes


def test_capture_goes_on_when_its_terminal_is_gone():
    class Gone:
        def write(self, text):
            raise OSError(5, 'Input/output error')

        flush = write

    out = local_agent_runner.Output(Gone())
    for _ in range(2):
        print('saved something', file=out, flush=True)


def test_an_empty_password_means_the_default_as_in_compose(monkeypatch):
    from config import database_url as api_database_url
    monkeypatch.delenv('POSTGRES_URL', raising=False)
    monkeypatch.setenv('POSTGRES_PASSWORD', '')
    assert '//postgres:postgres@' in database_url() and '//postgres:postgres@' in api_database_url()


def test_api_takes_any_database_password(monkeypatch):
    from config import database_url as api_database_url
    monkeypatch.delenv('POSTGRES_URL', raising=False)
    monkeypatch.setenv('POSTGRES_HOST', 'postgres')
    monkeypatch.setenv('POSTGRES_PASSWORD', 'p@ss/w:rd')
    assert api_database_url() == 'postgresql://postgres:p%40ss%2Fw%3Ard@postgres:5432/agentic_logger'


def test_a_wrong_retention_names_the_setting():
    root = os.path.join(os.path.dirname(__file__), '..')
    done = subprocess.run([sys.executable, '-c', 'import agents.orchestrator'], cwd=os.path.join(root, 'backend'),
                          env={**os.environ, 'RETENTION_DAYS': '30 days'}, capture_output=True, text=True)
    assert done.returncode == 1 and 'RETENTION_DAYS in .env' in done.stderr and 'Traceback' not in done.stderr


def test_capture_does_not_start_beside_one_from_before_an_update(tmp_path):
    shutil.copy(os.path.join(os.path.dirname(__file__), '..', 'capture.sh'), tmp_path)
    (tmp_path / 'local_agent_runner.py').write_text('import time; time.sleep(30)')  # Knows no lock
    old = subprocess.Popen([sys.executable, 'local_agent_runner.py'], cwd=tmp_path)
    try:
        done = subprocess.run(['bash', 'capture.sh'], cwd=tmp_path, capture_output=True, text=True, timeout=20)
    finally:
        old.kill()
        old.wait()
    assert done.returncode == 75 and 'running already' in done.stdout and 'kill ' in done.stdout


def test_container_host_name_without_a_port(monkeypatch):
    monkeypatch.setenv('POSTGRES_URL', 'postgresql://postgres:pw@postgres/agentic_logger')
    assert database_url() == 'postgresql://postgres:pw@localhost/agentic_logger'


def test_scrub_leaves_the_images_to_a_running_capture(app, monkeypatch, tmp_path):
    from extensions import db
    from models_extended import DeletedImage

    monkeypatch.setenv('HOME', str(tmp_path))
    with app.app_context():
        db.session.add(DeletedImage(path='/x/made-up.png'))
        db.session.commit()
    capture = local_agent_runner.take_capture_lock()
    left = []
    for running in (True, False):
        if not running:
            capture.close()
        local_agent_runner.scrub_saved_events(app, apply=True)
        with app.app_context():
            left.append(DeletedImage.query.filter_by(path='/x/made-up.png').count())
    assert left == [1, 0] and local_agent_runner.take_capture_lock()


def test_capture_follows_a_password_changed_while_it_runs(monkeypatch, tmp_path):
    import psycopg2
    import sqlalchemy

    tried = []

    def connect(*args, **options):
        tried.append(options['password'])
        raise psycopg2.OperationalError('made up')

    def passwords_tried(engine):
        tried.clear()
        with pytest.raises(sqlalchemy.exc.OperationalError):
            engine.connect()
        return list(tried)

    monkeypatch.setattr(psycopg2, 'connect', connect)
    env = tmp_path / '.env'
    env.write_text("POSTGRES_PASSWORD='old'\n")
    monkeypatch.setenv('POSTGRES_PASSWORD', 'old')
    engine = sqlalchemy.create_engine(database_url())
    local_agent_runner.follow_password(engine, str(env))
    assert passwords_tried(engine) == ['old']
    env.write_text("POSTGRES_PASSWORD='n$w#'\n")
    assert passwords_tried(engine) == ['n$w#', 'old']  # The old one until ./setup.sh ran

    # Given by the shell, so the file says nothing
    engine = sqlalchemy.create_engine(database_url())
    local_agent_runner.follow_password(engine, str(env))
    assert passwords_tried(engine) == ['old']


@pytest.mark.parametrize('hangup', ['ends it', 'is ignored, as with nohup'])
def test_a_stop_swallowed_during_the_start_still_stops(monkeypatch, hangup):
    import os
    import signal

    nohup = hangup != 'ends it'

    class Orchestrator:
        clipboard_watcher = SimpleNamespace(platform='none')
        running, stopped = True, False

        def __init__(self, *_):
            pass

        def start(self):
            try:
                os.kill(os.getpid(), signal.SIGHUP)
                assert nohup
                os.kill(os.getpid(), signal.SIGINT)
            except KeyboardInterrupt:
                pass  # As psycopg2 does while it waits for a query

        def paused(self):
            return False

        def stop(self):
            Orchestrator.stopped = True

    def leave(code):
        raise SystemExit(code)

    for name, value in {'EventOrchestrator': Orchestrator, 'create_db_app': lambda url: None, 'database_url': str,
                        'take_capture_lock': lambda: True}.items():
        monkeypatch.setattr(local_agent_runner, name, value)
    monkeypatch.setattr(local_agent_runner.psycopg2, 'connect', lambda url: SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(local_agent_runner.os, '_exit', leave)
    monkeypatch.setattr(local_agent_runner.time, 'sleep', lambda seconds: pytest.fail('still running'))
    monkeypatch.setattr(sys, 'argv', ['local_agent_runner.py'])
    monkeypatch.setattr(sys, 'stdout', sys.stdout)
    monkeypatch.setattr(sys, 'stderr', sys.stderr)
    signals = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
    before = [signal.getsignal(received) for received in signals]
    try:
        signal.signal(signal.SIGHUP, signal.SIG_IGN if nohup else signal.SIG_DFL)
        with pytest.raises(SystemExit):
            local_agent_runner.main()
    finally:
        for received, handler in zip(signals, before):
            signal.signal(received, handler)
    assert Orchestrator.stopped


@pytest.mark.parametrize('line, lost', [
    ('EXCLUDE_WINDOWS="KeePassXC","My Bank"', True), ('EXCLUDE_WINDOWS=KeePassXC,"My Bank"', False),
    ('EXCLUDE_WINDOWS=\nEXCLUDE_WINDOWS="KeePassXC","My Bank"', True),
    ('IMAGE_DIR="/pictures\nEXCLUDE_WINDOWS="KeePassXC,My Bank"', True),
    ('EXCLUDE_WINDOWS=My Bank\nOLLAMA_URL="x"', False), ('EXCLUDE_WINDOWS="a,\nb"', False),
    ('EXCLUDE_WINDOWS: My Bank', True),  # Docker Compose reads it
    ('EXCLUDE_WINDOWS=', False), ('# EXCLUDE_WINDOWS="a","b"', False)])
def test_capture_does_not_start_when_the_windows_to_exclude_cannot_be_read(tmp_path, line, lost):
    env = tmp_path / '.env'
    env.write_text(f'OLLAMA_MODEL=x\n{line}\nRETENTION_DAYS=0\n')
    assert local_agent_runner.exclusions_lost(str(env)) is lost
