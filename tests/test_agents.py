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
    '{"password": "hunter2"}',
    'PGPASSWORD=hunter2 psql',
    'curl --user=admin:hunter2 https://example.com',
    "{'api_key': 'abc123'}",
])
def test_credentials_are_filtered(text):
    assert filter_sensitive_content(text) == SENSITIVE_PLACEHOLDER


@pytest.mark.parametrize('text', ['pwd', 'my keyboard key is stuck', 'a secret recipe', 'max_tokens=4096',
                                  'https://example.com/path', 'git@github.com:user/repo.git',
                                  'docker run -u 1000:1000 alpine', 'rsync -u host:path .', 'OLDPWD=/home/me',
                                  'secretary: Ann'])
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


def test_credentials_in_window_titles_and_urls_are_filtered(app, orchestrator, monkeypatch):
    from datetime import datetime
    from models_extended import ActivityEvent, ClipboardEvent

    window = {'window_title': 'export API_KEY=abc123 - Terminal', 'application': 'Terminal',
              'url': 'https://user:hunter2@example.com/', 'timestamp': datetime.utcnow()}
    monkeypatch.setattr(orchestrator.activity_watcher, 'get_current', lambda: window)

    orchestrator._on_activity_event(window)
    orchestrator._process_text_event('hello')

    with app.app_context():
        activity = ActivityEvent.query.order_by(ActivityEvent.id.desc()).first()
        clipboard = ClipboardEvent.query.order_by(ClipboardEvent.id.desc()).first()
        assert activity.window_title == SENSITIVE_PLACEHOLDER
        assert activity.url == SENSITIVE_PLACEHOLDER
        assert clipboard.source_url == SENSITIVE_PLACEHOLDER
        assert clipboard.event_metadata['activity']['window'] == SENSITIVE_PLACEHOLDER
        assert clipboard.source_app == 'Terminal'


def test_stored_images_are_private(tmp_path, monkeypatch):
    from agents import ocr_agent

    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(tmp_path / 'images'))
    source = tmp_path / 'copy.png'
    source.write_bytes(b'png')

    path = ocr_agent.OCRAgent._store_image(str(source), b'png')

    assert os.stat(path).st_mode & 0o777 == 0o600


def test_copies_are_saved_before_slow_analysis(app, orchestrator, monkeypatch):
    import threading
    from extensions import db
    from models_extended import ClipboardEvent

    def slow_analyse(text):
        time.sleep(0.5)
        return f'summary of {text}', 'tag', [1.0, 0.0]

    monkeypatch.setattr(orchestrator, '_analyse', slow_analyse)

    try:
        started = time.monotonic()
        for text in ('first copy', 'second copy', 'third copy'):
            orchestrator._process_text_event(text)
        saving_took = time.monotonic() - started

        # The test database is one shared sqlite connection, so the worker runs alone, not beside the test
        orchestrator.analysis_queue.put(None)
        worker = threading.Thread(target=orchestrator._analysis_loop, daemon=True)
        worker.start()
        worker.join(timeout=5)

        with app.app_context():
            rows = ClipboardEvent.query.filter(ClipboardEvent.raw_content.like('% copy')).all()
            summaries = sorted(row.processed_summary or '' for row in rows)
        assert saving_took < 0.5
        assert summaries == ['summary of first copy', 'summary of second copy', 'summary of third copy']
    finally:
        with app.app_context():
            ClipboardEvent.query.filter(ClipboardEvent.raw_content.like('% copy')).delete(synchronize_session=False)
            db.session.commit()


def test_failed_save_is_retried_on_next_check():
    from agents.clipboard_watcher import ClipboardWatcher

    saved = []

    def save(data):
        if not saved and not getattr(save, 'failed', False):
            save.failed = True
            raise RuntimeError('database is down')
        saved.append(data['content'])

    watcher = ClipboardWatcher(on_change_callback=save)
    watcher._get_clipboard_content = lambda: {'type': 'text', 'content': 'copied'}

    with pytest.raises(RuntimeError):
        watcher._check_clipboard()
    watcher._check_clipboard()
    watcher._check_clipboard()

    assert saved == ['copied']


def test_command_keeps_its_history_time(app, orchestrator):
    from datetime import datetime
    from models_extended import CommandEvent

    ran_at = datetime(2026, 1, 2, 3, 4, 5)
    orchestrator._on_command_event({'command': 'make history', 'shell': 'bash', 'timestamp': ran_at})

    with app.app_context():
        saved = CommandEvent.query.filter_by(command='make history').one()
        assert saved.timestamp == ran_at
        orchestrator.db.session.delete(saved)
        orchestrator.db.session.commit()


def test_nothing_is_saved_while_paused(app, orchestrator, tmp_path, monkeypatch):
    from datetime import datetime
    from agents import orchestrator as orchestrator_module
    from models_extended import ActivityEvent, ClipboardEvent, CommandEvent

    pause_file = tmp_path / 'paused'
    pause_file.touch()
    monkeypatch.setattr(orchestrator_module, 'PAUSE_FILE', str(pause_file))

    orchestrator._on_clipboard_event({'type': 'text', 'content': 'paused copy'})
    orchestrator._on_activity_event({'window_title': 'Paused', 'application': 'Paused', 'timestamp': datetime.utcnow()})
    orchestrator._on_command_event({'command': 'paused command', 'timestamp': datetime.utcnow()})

    with app.app_context():
        assert ClipboardEvent.query.filter_by(raw_content='paused copy').count() == 0
        assert ActivityEvent.query.filter_by(application='Paused').count() == 0
        assert CommandEvent.query.filter_by(command='paused command').count() == 0


def test_copies_marked_by_a_password_manager_are_skipped(monkeypatch):
    import subprocess
    from agents.clipboard_watcher import ClipboardWatcher

    def fake_run(command, **kwargs):
        if 'TARGETS' in command:
            return subprocess.CompletedProcess(command, 0, 'TARGETS\nUTF8_STRING\nx-kde-passwordManagerHint\n', '')
        return subprocess.CompletedProcess(command, 0, 'hunter2', '')

    saved = []
    watcher = ClipboardWatcher(on_change_callback=saved.append)
    watcher.platform = 'xclip'
    monkeypatch.setattr(subprocess, 'run', fake_run)

    watcher._check_clipboard()

    assert saved == []


def test_analysis_is_not_written_over_a_scrubbed_copy(app, orchestrator, monkeypatch):
    from extensions import db
    from models_extended import ClipboardEvent

    with app.app_context():
        event = ClipboardEvent(raw_content='TOKEN=abc')
        db.session.add(event)
        db.session.commit()
        event_id = event.id

    def analyse_while_scrubbed(text):
        with app.app_context():
            db.session.get(ClipboardEvent, event_id).raw_content = SENSITIVE_PLACEHOLDER
            db.session.commit()
        return f'summary of {text}', 'secret', [1.0]

    monkeypatch.setattr(orchestrator, '_analyse', analyse_while_scrubbed)
    orchestrator.analyse_clipboard_event(event_id)

    with app.app_context():
        saved = db.session.get(ClipboardEvent, event_id)
        assert saved.processed_summary is None and saved.embedding is None
        db.session.delete(saved)
        db.session.commit()


def test_commands_are_kept_when_a_save_fails():
    from agents.command_logger import CommandLogger

    logger = CommandLogger()
    logger.pending = [{'command': 'one'}, {'command': 'two'}, {'command': 'three'}]
    saved = []

    def save_but_fail_on_two(command):
        if command['command'] == 'two' and not command.get('failures'):
            raise RuntimeError('database is down')
        saved.append(command['command'])

    logger._deliver_pending(save_but_fail_on_two)
    assert saved == ['one'] and len(logger.pending) == 2

    logger._deliver_pending(save_but_fail_on_two)
    assert saved == ['one', 'two', 'three'] and logger.pending == []


def test_a_command_that_never_saves_is_dropped_in_the_end():
    from agents.command_logger import MAX_DELIVERY_TRIES, CommandLogger

    logger = CommandLogger()
    logger.pending = [{'command': 'bad'}, {'command': 'good'}]
    saved = []

    def save(command):
        if command['command'] == 'bad':
            raise ValueError('cannot be saved')
        saved.append(command['command'])

    for _ in range(MAX_DELIVERY_TRIES):
        logger._deliver_pending(save)

    assert saved == ['good'] and logger.pending == []


def test_copies_left_unanalysed_are_queued_again(app, orchestrator):
    from extensions import db
    from models_extended import ClipboardEvent

    with app.app_context():
        rows = [ClipboardEvent(raw_content='left over'), ClipboardEvent(raw_content=SENSITIVE_PLACEHOLDER),
                ClipboardEvent(raw_content='already done', embedding=[1.0])]
        db.session.add_all(rows)
        db.session.commit()
        left_over, placeholder, done = (row.id for row in rows)

    orchestrator.queue_unfinished_analysis()
    queued = []
    while not orchestrator.analysis_queue.empty():
        queued.append(orchestrator.analysis_queue.get())

    assert left_over in queued and placeholder not in queued and done not in queued
    with app.app_context():
        ClipboardEvent.query.filter(ClipboardEvent.id.in_([left_over, placeholder, done])).delete(synchronize_session=False)
        db.session.commit()


def test_reanalysis_keeps_what_a_copy_already_has(app, orchestrator, monkeypatch):
    from extensions import db
    from models_extended import ClipboardEvent

    with app.app_context():
        event = ClipboardEvent(raw_content='summarised earlier', processed_summary='old summary', tags='old',
                               embedding=None)
        db.session.add(event)
        db.session.commit()
        event_id = event.id

    # Ollama down: only the embedding comes back
    monkeypatch.setattr(orchestrator, '_analyse', lambda text: (None, None, [1.0, 0.0]))
    assert event_id in _drain(orchestrator, orchestrator.queue_unfinished_analysis)
    orchestrator.analyse_clipboard_event(event_id)

    with app.app_context():
        saved = db.session.get(ClipboardEvent, event_id)
        assert (saved.processed_summary, saved.tags, saved.embedding) == ('old summary', 'old', [1.0, 0.0])
        db.session.delete(saved)
        db.session.commit()


def test_analysis_of_a_deleted_copy_is_quiet(app, orchestrator, monkeypatch):
    from extensions import db
    from models_extended import ClipboardEvent

    with app.app_context():
        event = ClipboardEvent(raw_content='deleted soon')
        db.session.add(event)
        db.session.commit()
        event_id = event.id

    def analyse_and_delete(text):
        with app.app_context():
            db.session.delete(db.session.get(ClipboardEvent, event_id))
            db.session.commit()
        return 'summary', 'tag', [1.0]

    monkeypatch.setattr(orchestrator, '_analyse', analyse_and_delete)
    orchestrator.analyse_clipboard_event(event_id)


def _drain(orchestrator, queue_work):
    queue_work()
    queued = []
    while not orchestrator.analysis_queue.empty():
        queued.append(orchestrator.analysis_queue.get())
    return queued


def test_existing_image_folder_and_files_are_made_private(tmp_path, monkeypatch):
    from agents import ocr_agent

    folder = tmp_path / 'images'
    folder.mkdir(mode=0o755)
    folder.chmod(0o755)
    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(folder))
    source = tmp_path / 'copy.png'
    source.write_bytes(b'png')
    old = folder / (__import__('hashlib').sha256(b'png').hexdigest() + '.png')
    old.write_bytes(b'png')
    old.chmod(0o644)

    path = ocr_agent.OCRAgent._store_image(str(source), b'png')

    assert os.stat(folder).st_mode & 0o777 == 0o700
    assert os.stat(path).st_mode & 0o777 == 0o600


def test_clipboard_is_skipped_when_its_formats_cannot_be_listed(monkeypatch):
    import subprocess
    from agents.clipboard_watcher import ClipboardWatcher

    def fake_run(command, **kwargs):
        if 'TARGETS' in command:
            return subprocess.CompletedProcess(command, 1, '', 'error')
        return subprocess.CompletedProcess(command, 0, 'hunter2', '')

    saved = []
    watcher = ClipboardWatcher(on_change_callback=saved.append)
    watcher.platform = 'xclip'
    monkeypatch.setattr(subprocess, 'run', fake_run)

    watcher._check_clipboard()

    assert saved == []


def test_a_copy_that_never_saves_is_given_up_on():
    from agents.clipboard_watcher import MAX_SAVE_TRIES, ClipboardWatcher

    def save(data):
        raise RuntimeError('cannot be saved')

    watcher = ClipboardWatcher(on_change_callback=save)
    watcher._get_clipboard_content = lambda: {'type': 'text', 'content': 'bad\x00copy'}

    for _ in range(MAX_SAVE_TRIES - 1):
        with pytest.raises(RuntimeError):
            watcher._check_clipboard()
    watcher._check_clipboard()

    assert watcher.last_hash


def test_out_of_range_history_time_does_not_lose_the_batch():
    from agents.command_logger import CommandLogger

    commands = CommandLogger()._parse_zsh_history([': 99999999999999999:0;first', ': 1700000000:0;second'])

    assert [c['command'] for c in commands] == ['first', 'second']
