import io
import os
import random
import string
import subprocess
import sys
import shutil
import time
from datetime import datetime

import pytest

from agents.clipboard_watcher import ClipboardEventExtractor, image_target
from agents.command_logger import CommandLogger
from agents.ocr_agent import SENSITIVE_PLACEHOLDER, OCRAgent, filter_picture_text, filter_sensitive_content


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
    'curl \\\n  -u admin:hunter2 https://example.com',
    '{"password": "hunter2"}',
    'PGPASSWORD=hunter2 psql',
    'curl --user=admin:hunter2 https://example.com',
    "{'api_key': 'abc123'}",
    'SECRET_KEY=abc123',
    'STRIPE_KEY=abc123',
    'DB_PASS=hunter2',
    'passphrase: correct horse',
    'redis://:hunter2@cache.example.com',
    'deploy --token abc123',
    'mysql --password hunter2 shop',
    'mysql -u root -phunter2 shop',
    'sshpass -p hunter2 ssh me@example.com',
    'docker login -u me -p hunter2',
    'Authorization: Basic dXNlcjpwYXNz',
    'sk_' + 'live_abcdefghijklmnop1234',  # split, so secret scanners do not flag this file
    'xoxb' + '-123456789012-abcdefghijkl',
    'glpat' + '-abcdefghij1234567890',
    'AIza' + 'SyA1234567890abcdefghijklmnopqrstuv',
    'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJl',
    'card 4111 1111 1111 1111',
    '378282246310005',
])
def test_credentials_are_filtered(text):
    assert filter_sensitive_content(text) == SENSITIVE_PLACEHOLDER


@pytest.mark.parametrize('text', ['pwd', 'my keyboard key is stuck', 'a secret recipe', 'max_tokens=4096',
                                  'https://example.com/path', 'git@github.com:user/repo.git',
                                  'docker run -u 1000:1000 alpine', 'rsync -u host:path .', 'OLDPWD=/home/me',
                                  'secretary: Ann', 'sorted(names, key=len)', 'primary_key=True', 'bypass=1',
                                  'PASS: test_login', 'pass the --token flag to it', 'deploy --token $DEPLOY_TOKEN',
                                  'docker run -p 80:80 nginx', 'ssh -p 2222 host', 'tail login.log; mkdir -p logs',
                                  'order 4111 1111 1111 1112', '1700000000000000', 'TOKEN_LIMIT=4096',
                                  'mysql -h db -P 3306 -u me', 'docker run -d --name mysql -p 3306:3306 mysql:8',
                                  'sudo apt install mysql-server && mkdir -p /var/lib/x', 'cd login && mkdir -p src/x',
                                  'new ArrayList<Token>();', 'useState<Token>(null)', 'Vec<Token>;',
                                  'curl -H "Authorization: Bearer <token>" x.test',
                                  'wget https://example.com/archive.zip -P ~/Downloads', "find . -name '*.7z' -print",
                                  'docker run --name login -p 8080:80 nginx',
                                  'docker run --name login-api -p 3000:3000 api', 'htpasswd -B users me',
                                  'mysqldump -u root -p shop > backup.sql',
                                  'docker run --name mariadb -p 127.0.0.1:3306:3306 mariadb',
                                  'unzip -p a.zip', '7z x a.7z -oout', '7z x a.7z -p', 'ldapsearch -x -W -b dc=x',
                                  'smbclient -L host -U me', 'net user growth was 5%', 'echo done | sudo tee /x',
                                  'mysql -p <password> shop', 'mysql -u root -p < dump.sql', 'your password is required', 'password is too short',
                                  'openssl enc -d -in a -pbkdf2', 'nmcli dev wifi list', 'x?signature=short',
                                  'zip -r a.zip b && ssh -P', 'sudo -S ls', 'the 7z -p flag asks for it',
                                  '-----BEGIN PGP PUBLIC KEY BLOCK-----',
                                  'echo "$PW" | docker login -u me --password-stdin', 'echo  $PW | docker login --password-stdin',
                                  'printf "%s"  "$PW" | docker login --password-stdin',
                                  '- run: echo "${{ secrets.GITHUB_TOKEN }}" | docker login ghcr.io -u ${{ github.actor }} --password-stdin',
                                  'echo $env:CR_PAT | docker login ghcr.io -u me --password-stdin',
                                  'printf \'%s:%s\\n\' "$USER" "$PW" | sudo chpasswd', 'printf "%s:%s" root "$PW" | chpasswd',
                                  'cat pw.txt | docker login --password-stdin', 'docker login --password-stdin < pw.txt',
                                  'echo `cat pw.txt` | docker login --password-stdin',
                                  'echo "`cat pw.txt`" | docker login --password-stdin',
                                  'docker login --password-stdin <<< "`cat pw.txt`"',
                                  'docker login --password-stdin <<< "$PW"', 'docker login --password-stdin ghcr.io <<< "$PW"',
                                  'echo "Logging in" && aws ecr get-login-password | docker login --password-stdin x',
                                  'echo "Logging in"; cat pw.txt | docker login -u me --password-stdin',
                                  'if [ -z "$T" ]; then echo "none"; exit 1; fi; echo "$T" | docker login --password-stdin',
                                  'see the login page, then run cp -p a b', 'aws configure set region eu-west-1'])
def test_ordinary_text_is_kept(text):
    assert filter_sensitive_content(text) == text


@pytest.mark.parametrize('text', ['docker login -p hunter2 -u me', 'docker login -phunter2 -u me',
                                  'helm registry login x -u me -p hunter2', 'mount -o username=u,pass=hunter2 //a /b',
                                  'http://x/?user=a&pass=x', 'DB_PASSWORD_PROD=hunter2', 'TOKEN_GITHUB=abc123',
                                  'aws configure set aws_secret_access_key abc', 'redis-cli -h x -a hunter2',
                                  'openssl rsa -in k.pem -passin pass:hunter2', 'curl \\\r\n -u me:pw x',
                                  'cf login -u me -p hunter2', 'crane auth login ghcr.io -u me -p hunter2',
                                  'docker --config /tmp/c login -u me -p hunter2',
                                  'zip -rP hunter2 a.zip b', 'unzip -oP hunter2 a.zip', '7zz a -phunter2 a.7z b',
                                  'htpasswd -c -b users me hunter2', 'echo hunter2 | sudo -kS ls',
                                  "printf 'hunter2\\n' | sudo -S ls",
                                  'https://api.telegram.org/bot123456789:AA' + 'x' * 33 + '/getMe',
                                  'openssl enc -aes-256-cbc -k hunter2', 'unzip -P hunter2 a.zip', 'zip -P hunter2 a.zip b',
                                  '7z x -phunter2 a.7z', 'twine upload -u me -p hunter2 dist/*',
                                  'ldapsearch -D cn=me -w hunter2', 'sqlcmd -S db -U sa -P hunter2',
                                  'smbclient //host/share -U me%hunter2', 'htpasswd -b users me hunter2',
                                  'rabbitmqctl add_user me hunter2', 'ansible-vault encrypt_string hunter2 --name x',
                                  'nmcli dev wifi connect home password hunter2', 'wpa_passphrase home hunter22',
                                  'net user me hunter2 /add', 'echo hunter2 | sudo -S ls',
                                  'echo "me:hunter2" | sudo chpasswd', '<password>hunter2</password>',
                                  'npm config set //registry.npmjs.org/:_authToken abc', 'Passwort: hunter2',
                                  'contraseña: hunter2', 'the wifi password is hunter2', 'dop_v1_' + '0a' * 32,
                                  'whsec_' + 'a1B2' * 6, 'AGE-SECRET-KEY-1' + 'Q' * 58, '123456789:AA' + 'x' * 33,
                                  'https://hooks.slack.com/' + 'services/T0000/B0000/abc',
                                  'https://x.blob.core.windows.net/c?sv=1&sig=' + 'a1B2' * 6 + '%3D',
                                  '-----BEGIN PGP PRIVATE KEY BLOCK-----', 'PuTTY-User-Key-File-3: ssh-rsa\nPrivate-Lines: 1\nAAAA',
                                  'echo hunter2 | docker login -u me --password-stdin',
                                  "printf '%s' 'hunter2' | podman login ghcr.io -u me --password-stdin",
                                  'echo -n hunter2 | gpg --batch --passphrase-fd 0 -d a.gpg',
                                  'echo "Passw0rd$" | docker login -u me --password-stdin', 'echo "my\\$pass" | sudo -S ls',
                                  'echo "$USER:hunter2" | sudo chpasswd', "printf '%s:%s' root hunter2 | chpasswd", 'echo Passw0rd$ | sudo -S ls', 'echo "a\\"b" | sudo -S ls',
                                  'docker login -u me --password-stdin <<< "hunter2"',
                                  'docker login -u me --password-stdin ghcr.io <<< "hunter2"',
                                  'gpg --batch --passphrase-fd 0 -d a.gpg <<< hunter2',
                                  "echo '$ecret12' | docker login -u me --password-stdin",
                                  "docker login -u me --password-stdin <<< '$ecret12'",
                                  'cd app && echo hunter2 | docker login -u me --password-stdin && docker push x',
                                  'docker exec db mysql -u root -phunter2', 'curl -u me:pw https://x'])
def test_more_credentials_are_replaced(text):
    assert filter_sensitive_content(text) == SENSITIVE_PLACEHOLDER


@pytest.mark.parametrize('word', ['curl -u =', 'TOKEN_', 'redis-cli ', 'docker login ', 'docker ', 'a-', 'curl ', 'mysql ', 'login ', 'echo ', 'echo a|', 'printf -n %s ', 'openssl enc ', 'zip ', 'password is ', '4111 ', 'A_KEY_', 'token=a(', 'token=a(a,', 'token=a.', 'token = ', 'key=$(', 'secret: a[b] = ', 'token=a(b(c) ', 'token=a(b1(c) '])
def test_filter_is_fast_on_long_lines(word):
    started = time.process_time()
    filter_sensitive_content(word * (200_000 // len(word)))
    assert time.process_time() - started < 2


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
    command_logger.zsh_wizard_history_file = str(tmp_path / '.histfile')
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
    assert wait_for(lambda: command_logger.tails[str(zsh)] == b'')  # Seen empty twice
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
    orchestrator._on_clipboard_event({'type': 'text', 'content': 'hello'})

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

    path = ocr_agent.OCRAgent._store_image(b'png')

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


def test_a_password_copied_during_a_check_is_skipped(monkeypatch):
    import subprocess
    from agents.clipboard_watcher import ClipboardWatcher

    # The formats of the old copy are listed, then a password manager copies, then the content is read
    formats = iter(['UTF8_STRING\n', 'UTF8_STRING\nx-kde-passwordManagerHint\n'])

    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, next(formats) if 'TARGETS' in command else 'hunter2', '')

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

    path = ocr_agent.OCRAgent._store_image(b'png')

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


def test_reads_non_ascii_zsh_commands(logger):
    command_logger, zsh = logger
    # zsh saves some bytes of non-ASCII characters as 0x83 and the byte xor 32
    entry = 'echo à 🚀'.encode()
    stored = b''.join(bytes([0x83, byte ^ 32]) if 0x83 <= byte <= 0xa2 else bytes([byte]) for byte in entry)
    zsh.write_bytes(b': 1700000000:0;' + stored + b'\n')

    commands = [command['command'] for command in command_logger.read_new_commands() if command['shell'] == 'zsh']
    assert commands == ['echo à 🚀']


def test_joins_multi_line_bash_commands_with_timestamps(logger):
    commands = logger[0]._parse_bash_history(
        ['before', '#1700000000', 'cat <<E', '', 'body', 'E', '#1700000005', 'git status'])

    assert [command['command'] for command in commands] == ['before', 'cat <<E\n\nbody\nE', 'git status']


def fake_clipboard(monkeypatch, content):
    """A watcher on a fake X11 clipboard holding these bytes"""
    import subprocess
    from agents.clipboard_watcher import ClipboardWatcher

    def fake_run(command, encoding=None, errors='strict', **kwargs):
        out = b'UTF8_STRING\n' if 'TARGETS' in command else content
        text = kwargs.get('text') or encoding
        return subprocess.CompletedProcess(command, 0, out.decode(encoding or 'utf-8', errors) if text else out, '')

    saved = []
    watcher = ClipboardWatcher(on_change_callback=lambda data: saved.append(data['content']))
    watcher.platform = 'xclip'
    monkeypatch.setattr(subprocess, 'run', fake_run)
    return watcher, saved


@pytest.mark.parametrize('content, expected', [
    (b'caf\xe9 latin1', ['caf\ufffd latin1']),
    (b'with \x00nul', ['with nul']),
    (b' \n ', []),
])
def test_odd_copies_do_not_get_lost_or_break_the_save(monkeypatch, content, expected):
    watcher, saved = fake_clipboard(monkeypatch, content)
    watcher._check_clipboard()
    assert saved == expected


def test_a_restart_does_not_save_the_same_copy_again(monkeypatch):
    watcher, saved = fake_clipboard(monkeypatch, b'copied before')
    watcher._skip_current_copy()
    watcher._check_clipboard()
    assert saved == []


def write_rc(tmp_path, shell, before=''):
    rc = tmp_path / {'bash': '.bashrc', 'zsh': '.zshrc'}[shell]
    rc.write_text(f'{before}\nPS1="> "; source {os.path.dirname(os.path.dirname(__file__))}/shell-hook.sh\n'
                  f'HISTFILE={tmp_path}/.{shell}_history; HISTSIZE=100; SAVEHIST=100\n')


def shell_env(tmp_path):
    # Ubuntu's own zshrc may stop to ask about folder permissions, and eats the first key; this is its switch
    return {'HOME': str(tmp_path), 'PATH': os.environ['PATH'], 'TERM': 'dumb', 'LANG': 'C.UTF-8',
            'skip_global_compinit': '1'}


def run_shell(tmp_path, shell, typed, before='', term='dumb'):
    """Type lines into an interactive shell that loads shell-hook.sh, with a HOME of its own; what it showed"""
    import subprocess
    if not shutil.which(shell) or not shutil.which('script'):
        pytest.skip(f'{shell} or script is not installed')
    write_rc(tmp_path, shell, before)
    return subprocess.run(['script', '-qec', f'{shell} -i', '/dev/null'], input=typed.encode(), cwd=tmp_path,
                          env={**shell_env(tmp_path), 'TERM': term}, capture_output=True, timeout=30).stdout.decode()


@pytest.fixture
def hooked(tmp_path):
    """A command logger reading what the hook writes in this HOME"""
    command_logger = CommandLogger()
    command_logger.bash_history_file = str(tmp_path / '.bash_history')
    command_logger.zsh_history_file = str(tmp_path / '.zsh_history')
    command_logger.zsh_wizard_history_file = str(tmp_path / '.histfile')
    command_logger.hook_dir = str(tmp_path / '.local/share/agentic_logger/shell')
    command_logger.monitor_commands(check_interval=3600)
    yield command_logger
    command_logger.stop()


@pytest.mark.parametrize('shell', ['bash', 'zsh'])
def test_shell_hook_saves_exit_code_folder_and_duration(hooked, tmp_path, shell):
    run_shell(tmp_path, shell, 'mkdir sub\ncd sub\nsleep 0.3\n\nls /nope\necho "à\nb"\nexit\n')

    commands = hooked.read_new_commands()

    assert [c['command'] for c in commands] == ['mkdir sub', 'cd sub', 'sleep 0.3', 'ls /nope', 'echo "à\nb"']
    assert [c['exit_code'] == 0 for c in commands] == [True, True, True, False, True]
    assert [c['cwd'] for c in commands] == [str(tmp_path)] * 2 + [str(tmp_path / 'sub')] * 3
    assert 300 <= commands[2]['duration'] < 3000
    assert os.listdir(hooked.hook_dir) and not [f for f in os.listdir(hooked.hook_dir) if 'commands' in f]
    # The same commands are in the shell's own history, and are not reported again
    assert hooked.read_new_commands() == []


def test_shell_hook_knows_the_folder_a_key_binding_went_to(hooked, tmp_path):
    (tmp_path / 'sub').mkdir()
    run_shell(tmp_path, 'zsh', 'cd sub\necho below\n\x14echo above\nexit\n',
              before="up() { builtin cd ..; zle reset-prompt }; zle -N up; bindkey '^T' up")

    assert [(c['command'], c['cwd']) for c in hooked.read_new_commands()] == [
        ('cd sub', str(tmp_path)), ('echo below', str(tmp_path / 'sub')), ('echo above', str(tmp_path))]


@pytest.mark.parametrize('shell', ['bash', 'zsh'])
def test_shell_hook_leaves_out_commands_that_start_with_a_space(hooked, tmp_path, shell):
    run_shell(tmp_path, shell, 'echo one\n echo secret\necho two\nexit\n')
    assert [c['command'] for c in hooked.read_new_commands()] == ['echo one', 'echo two']


def test_a_damaged_hook_record_does_not_block_the_rest(hooked):
    with open(os.path.join(hooked.hook_dir, 'bash-1.commands'), 'wb') as f:
        f.write(b'bash\x001700000000000\0oops\x000\0/tmp\0bad\0bash\x001700000000000\x005\x000\0/tmp\0good\0')
    assert [c['command'] for c in hooked.read_new_commands()] == ['good']
    assert hooked.read_new_commands() == []


@pytest.mark.parametrize('shell', ['bash', 'zsh'])
def test_shell_hook_saves_a_command_still_running_when_the_terminal_closes(hooked, tmp_path, shell):
    import contextlib
    import signal
    import subprocess
    if not shutil.which(shell):
        pytest.skip(f'{shell} is not installed')
    def command_line(pid):
        try:
            with open(f'/proc/{pid}/cmdline') as f:
                return f.read()
        except OSError:  # Ended just now
            return ''

    write_rc(tmp_path, shell)
    main, terminal = os.openpty()
    process = subprocess.Popen([shell, '-i'], stdin=terminal, stdout=terminal, stderr=terminal, cwd=tmp_path,
                               env=shell_env(tmp_path), start_new_session=True)
    os.write(main, b'sleep 0.1\nsleep 20\n')
    deadline = time.monotonic() + 10
    children = f'/proc/{process.pid}/task/{process.pid}/children'
    while time.monotonic() < deadline:
        with open(children) as f:
            running = [int(pid) for pid in f.read().split() if '20' in command_line(pid)]
        if running:
            break
        time.sleep(0.05)
    os.killpg(process.pid, signal.SIGHUP)
    # Only the command, as a closing terminal does, not what the shell itself starts to save it
    for pid in running:
        with contextlib.suppress(ProcessLookupError):  # The shell may have ended it already
            os.kill(pid, signal.SIGHUP)
    process.wait(timeout=10)
    os.close(main)
    os.close(terminal)

    assert [(c['command'], c['exit_code']) for c in hooked.read_new_commands()] == [('sleep 0.1', 0), ('sleep 20', None)]


@pytest.mark.parametrize('shell', ['bash', 'zsh'])
def test_shell_hook_writes_nothing_once_capture_was_killed(hooked, tmp_path, shell):
    import subprocess
    gone = subprocess.Popen(['true'])
    gone.wait()
    with open(os.path.join(hooked.hook_dir, 'on'), 'w') as on:
        on.write(f'{gone.pid}\n')  # Left behind by a killed capture
    run_shell(tmp_path, shell, 'echo unseen\nexit\n')
    assert os.listdir(hooked.hook_dir) == ['on']


def test_bash_history_written_anew_without_duplicates_is_not_guessed_at(tmp_path):
    command_logger = CommandLogger()
    command_logger.bash_history_file = str(tmp_path / 'bash')
    command_logger.zsh_history_file = str(tmp_path / 'none')
    command_logger.zsh_wizard_history_file = str(tmp_path / 'none')
    history = tmp_path / 'bash'
    history.write_text('#1700000001\nmake\n#1700000002\npwd\n#1700000003\nls\n')
    command_logger._start_at_end(str(history))
    # erasedups and history -w: the earlier ls is gone
    history.write_text('#1700000001\nmake\n#1700000002\npwd\n#1700000004\ncd project\n#1700000005\nrm -rf build\n#1700000006\nls\n')
    assert [c['command'] for c in command_logger.read_new_commands()] == []
    with open(history, 'a') as f:
        f.write('#1700000007\nnext\n')
    assert [c['command'] for c in command_logger.read_new_commands()] == ['next']


@pytest.mark.parametrize('shell', ['bash', 'zsh'])
def test_shell_hook_works_with_noclobber(hooked, tmp_path, shell):
    run_shell(tmp_path, shell, 'set -o noclobber\necho one\necho two\nexit\n')
    assert [c['command'] for c in hooked.read_new_commands()][1:] == ['echo one', 'echo two']


@pytest.mark.parametrize('shell', ['bash', 'zsh'])
def test_history_does_not_give_away_a_command_typed_with_a_space(hooked, tmp_path, shell):
    run_shell(tmp_path, shell, ' echo unseen\nexit\n')
    assert 'echo unseen' in (tmp_path / f'.{shell}_history').read_text()
    assert hooked.read_new_commands() == []


def test_exit_codes_with_the_history_line_from_the_readme(hooked, tmp_path):
    with open(os.path.join(os.path.dirname(__file__), '..', 'README.md')) as readme:
        history_line = next(line for line in readme if line.startswith('PROMPT_COMMAND='))
    # Added after the hook, and a second time as if something else had set the prompt
    run_shell(tmp_path, 'bash', f'{history_line}{history_line}(exit 7)\nexit\n')
    assert [c['exit_code'] for c in hooked.read_new_commands() if c['command'] == '(exit 7)'] == [7]


def test_bash_hook_saves_repeated_commands_when_history_drops_them(hooked, tmp_path):
    run_shell(tmp_path, 'bash', 'HISTCONTROL=erasedups\nset -o noclobber\necho one\necho two\necho one\necho two\nexit\n')
    assert [c['command'] for c in hooked.read_new_commands()][2:] == ['echo one', 'echo two', 'echo one', 'echo two']


@pytest.mark.parametrize('shell', ['bash', 'zsh'])
def test_shell_hook_writes_nothing_while_paused_or_off(hooked, tmp_path, shell):
    paused = tmp_path / '.local/share/agentic_logger/paused'
    paused.touch()
    run_shell(tmp_path, shell, 'echo paused\nexit\n')
    paused.unlink()
    hooked.stop()
    run_shell(tmp_path, shell, 'echo off\nexit\n')
    assert os.listdir(hooked.hook_dir) == []


def test_history_is_read_again_once_the_hook_is_gone(hooked, tmp_path):
    marker = tmp_path / '.local/share/agentic_logger/shell/bash.hook'
    marker.touch()
    history = tmp_path / '.bash_history'
    history.write_text('covered by the hook\n')
    assert hooked.read_new_commands() == []

    two_days_ago = time.time() - 2 * 24 * 3600
    os.utime(marker, (two_days_ago, two_days_ago))
    with open(history, 'a') as f:
        f.write('from history\n')
    assert [c['command'] for c in hooked.read_new_commands()] == ['from history']


def test_nothing_is_saved_from_excluded_windows(app, orchestrator, monkeypatch):
    from datetime import datetime
    from models_extended import ActivityEvent, ClipboardEvent

    window = {'window_title': 'Bank - Mozilla Firefox Private Browsing', 'application': 'firefox', 'url': None,
              'timestamp': datetime.utcnow()}
    monkeypatch.setattr(orchestrator.activity_watcher, 'get_current', lambda: window)
    orchestrator._on_clipboard_event({'type': 'text', 'content': 'from a private window'})
    monkeypatch.setattr(orchestrator.ocr_agent, 'process_clipboard_image', lambda image: pytest.fail('image was read'))
    orchestrator._on_clipboard_event({'type': 'image', 'content': b'png'})
    orchestrator._on_activity_event(window)
    # Copied there, but already in the next window when the clipboard is checked
    watcher = orchestrator.activity_watcher
    monkeypatch.setattr(watcher, '_get_active_window', lambda: window)
    watcher.on_change_callback = None
    watcher._check_activity()
    editor = {'window_title': 'notes', 'application': 'editor', 'url': None, 'timestamp': datetime.utcnow()}
    monkeypatch.setattr(watcher, 'get_current', lambda: editor)
    orchestrator._on_clipboard_event({'type': 'text', 'content': 'from a private window'})
    # Also when the window was checked again in between
    monkeypatch.setattr(watcher, '_get_active_window', lambda: editor)
    watcher._check_activity()
    orchestrator._on_clipboard_event({'type': 'text', 'content': 'from a private window'})
    # Some seconds later copies count again
    watcher._seen = [(seen_at - 8, seen) for seen_at, seen in watcher._seen]
    watcher._check_activity()
    orchestrator._on_clipboard_event({'type': 'text', 'content': 'from the editor after it'})

    with app.app_context():
        assert not ClipboardEvent.query.filter_by(raw_content='from a private window').count()
        assert ClipboardEvent.query.filter_by(raw_content='from the editor after it').delete() == 1
        ClipboardEvent.query.session.commit()
        assert not ActivityEvent.query.filter(ActivityEvent.window_title.like('Bank%')).count()


def test_missing_summaries_are_queued_once_ollama_is_there(app, orchestrator, monkeypatch):
    from datetime import datetime, timedelta
    from extensions import db
    from models_extended import ClipboardEvent

    with app.app_context():
        event = ClipboardEvent(raw_content='saved while Ollama was off', embedding=[1.0])
        old = ClipboardEvent(raw_content='saved long ago', embedding=[1.0], timestamp=datetime.utcnow() - timedelta(days=31))
        db.session.add_all([event, old])
        db.session.commit()
        event_id, old_id = event.id, old.id

    monkeypatch.setattr(type(orchestrator.llm_processor), 'available', False)
    assert orchestrator.queue_missing_summaries() == 0
    monkeypatch.setattr(type(orchestrator.llm_processor), 'available', True)
    assert orchestrator.queue_missing_summaries() >= 1
    queued = [orchestrator.analysis_queue.get() for _ in range(orchestrator.analysis_queue.qsize())]
    assert event_id in queued and old_id not in queued
    # Not queued again while they are being analysed
    assert orchestrator.queue_missing_summaries() == 0
    for _ in queued:
        orchestrator.analysis_queue.task_done()

    def ollama(available):
        monkeypatch.setattr(type(orchestrator.llm_processor), 'available', available)
        orchestrator.analyse_clipboard_event(event_id)
        monkeypatch.setattr(type(orchestrator.llm_processor), 'available', True)
        orchestrator.queue_missing_summaries()
        found = [orchestrator.analysis_queue.get() for _ in range(orchestrator.analysis_queue.qsize())]
        for _ in found:
            orchestrator.analysis_queue.task_done()
        return event_id in found

    monkeypatch.setattr(orchestrator.llm_processor, '_call_ollama', lambda *a, **k: None)
    monkeypatch.setattr(orchestrator.llm_processor, 'generate_embedding', lambda text: None)
    # Ollama gone halfway through the queue: tried again once it is back
    assert ollama(available=False)
    # A summary that fails with Ollama there gets three tries, not endless ones
    assert [ollama(available=True) for _ in range(3)] == [True, True, False]
    # but more later: it may have been Ollama's fault
    times, last = orchestrator.ollama_failed[event_id]
    orchestrator.ollama_failed[event_id] = times, last - 3601
    orchestrator.queue_missing_summaries()
    assert orchestrator.analysis_queue.get_nowait() and not orchestrator.analysis_queue.task_done()
    assert not ollama(available=True)  # The fourth failure: two hours now
    orchestrator.ollama_failed.clear()
    # Only the tags failed: they are asked for again, and the summary stays
    monkeypatch.setattr(orchestrator.llm_processor, '_call_ollama', lambda prompt, **k: None if 'tags' in prompt else 'Sum')
    assert ollama(available=True)
    monkeypatch.setattr(orchestrator.llm_processor, '_call_ollama', lambda prompt, **k: '[]' if 'tags' in prompt else 'New')
    assert not ollama(available=True)  # No tags is an answer too
    with app.app_context():
        saved_event = db.session.get(ClipboardEvent, event_id)
        assert (saved_event.processed_summary, saved_event.tags) == ('Sum', '')

    with app.app_context():
        for saved in (event_id, old_id):
            db.session.delete(db.session.get(ClipboardEvent, saved))
        db.session.commit()


def test_ollama_without_the_model_is_not_available(monkeypatch, capsys):
    import requests
    from agents.llm_processor import LLMProcessor

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {'models': [{'name': 'other:1b'}, {'name': 'tagless:latest'}]}

    monkeypatch.setattr(requests, 'get', lambda *args, **kwargs: Response)
    assert LLMProcessor(model='tagless').available
    assert not LLMProcessor(model='missing:4b').available
    assert 'ollama pull missing:4b' in capsys.readouterr().out


@pytest.mark.parametrize('drop, unchanged', [(5, True), (5, False)])
def test_finds_its_place_in_a_rewritten_history(logger, drop, unchanged):
    command_logger, zsh = logger
    lines = [f': {1700000000 + i}:0;command {i}\n' for i in range(200)]
    zsh.write_text(''.join(lines))
    for path, _ in command_logger._history_files():
        command_logger._start_at_end(path)

    # The shell empties the file, then writes it again
    zsh.write_text('')
    assert command_logger.read_new_commands() == []
    # Old lines are gone and new ones added in one go, leaving the file longer or shorter
    kept = lines[drop:] if unchanged else lines[drop:180] + lines[185:]
    new = [f': 1700001000:0;new {i} {"x" * 50}\n' for i in range(5)]
    zsh.write_text(''.join(kept + new[:2]))
    first = command_logger.read_new_commands()
    zsh.write_text(''.join((kept + new)[50:]))
    second = command_logger.read_new_commands()

    assert [c['command'].split(' x')[0] for c in first + second] == [f'new {i}' for i in range(0 if unchanged else 2, 5)]


def test_a_window_that_could_not_be_saved_is_tried_again(monkeypatch):
    from agents.activity_watcher import ActivityWatcher

    saved = []

    def save(window):
        if not saved:
            saved.append('failed')
            raise RuntimeError('database is down')
        saved.append(window['window_title'])

    watcher = ActivityWatcher(on_change_callback=save)
    monkeypatch.setattr(watcher, '_get_active_window', lambda: {'window_title': 'Docs', 'application': 'Editor'})
    with pytest.raises(RuntimeError):
        watcher._check_activity()
    watcher._check_activity()
    watcher._check_activity()
    assert saved == ['failed', 'Docs']


def test_summary_leaves_out_its_own_length(monkeypatch):
    from agents.llm_processor import LLMProcessor

    monkeypatch.setattr(LLMProcessor, 'available', True)
    processor = LLMProcessor()
    monkeypatch.setattr(processor, '_call_ollama', lambda prompt, **kwargs: 'Budget is set. (137 characters)')
    assert processor.summarize_content('text') == 'Budget is set.'


def test_credentials_in_a_folder_name_are_filtered(app, orchestrator):
    from datetime import datetime
    from extensions import db
    from models_extended import CommandEvent
    from scrub import scrub

    orchestrator._on_command_event({'command': 'ls folderword', 'timestamp': datetime.utcnow(), 'cwd': '/srv/password=hunter2'})
    with app.app_context():
        db.session.add(CommandEvent(command='pwd folderword', working_directory='/srv/password=hunter2'))
        db.session.commit()
        scrub(apply=True)
        saved = CommandEvent.query.filter(CommandEvent.command.like('%folderword')).all()
        assert [event.working_directory for event in saved] == [SENSITIVE_PLACEHOLDER] * 2
        for event in saved:
            db.session.delete(event)
        db.session.commit()


@pytest.mark.parametrize('has_xprop, app_name', [(True, 'KeePassXC'), (False, None)])
def test_x11_window_has_its_app_name_when_xprop_is_there(monkeypatch, has_xprop, app_name):
    import subprocess
    from agents import activity_watcher

    def run(command, **_):
        if command[0] == 'xprop' and not has_xprop:
            raise FileNotFoundError
        out = {'getactivewindow': '42\n', 'getwindowname': 'Unlock\n',
               '-id': 'WM_CLASS(STRING) = "keepassxc", "KeePassXC"\n'}[command[1]]
        return subprocess.CompletedProcess(command, 0, out, '')

    monkeypatch.setattr(activity_watcher.subprocess, 'run', run)
    assert activity_watcher.ActivityWatcher()._read_x11_window() == ('Unlock', app_name)


@pytest.mark.parametrize('platform', ['xclip', 'wl-clipboard'])
def test_a_copy_without_text_is_not_saved_as_text(monkeypatch, platform):
    from agents import clipboard_watcher

    watcher = clipboard_watcher.ClipboardWatcher()
    watcher.platform = platform
    monkeypatch.setattr(clipboard_watcher.subprocess, 'run', lambda *a, **k: pytest.fail('read the copy'))
    assert watcher._read_clipboard(['image/gif']) is None


@pytest.mark.parametrize('targets, read', [
    (['image/jpeg', 'image/png', 'text/html'], 'image/png'), (['image/bmp', 'image/jpeg'], 'image/jpeg'),
    (['image/png', 'text/uri-list', 'UTF8_STRING'], 'image/png'),  # An image viewer
    (['image/png', 'text/html', 'UTF8_STRING'], None),  # Cells of a spreadsheet
    (['text/uri-list', 'UTF8_STRING'], None)])  # A file manager
def test_which_copies_are_pictures(targets, read):
    assert image_target(targets) == read


@pytest.mark.parametrize('kind, mode', [('JPEG', 'RGB'), ('JPEG', 'CMYK'), ('WEBP', 'RGBA'), ('BMP', 'RGB'), ('TIFF', 'L')])
def test_a_picture_in_another_format_is_saved_as_png(kind, mode):
    import io
    from PIL import Image
    from agents.ocr_agent import OCRAgent

    copied = io.BytesIO()
    exif = Image.Exif()
    exif[0x0112] = 6  # Turned by a quarter, as phones do
    Image.new(mode, (30, 20)).save(copied, kind, **({'exif': exif} if kind == 'JPEG' else {}))
    png = OCRAgent._as_png(copied.getvalue())
    with Image.open(io.BytesIO(png)) as image:
        assert image.format == 'PNG' and image.size == ((20, 30) if kind == 'JPEG' else (30, 20))
    assert OCRAgent._as_png(png) is png and OCRAgent._as_png(b'broken') == b'broken'


def test_image_whose_event_was_never_saved_is_removed(app, orchestrator, tmp_path, monkeypatch):
    from agents import ocr_agent

    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(tmp_path))
    image = tmp_path / 'orphan.png'
    image.write_bytes(b'png')
    monkeypatch.setattr(orchestrator.ocr_agent, 'process_clipboard_image',
                        lambda data: {'success': True, 'extracted_text': 'x', 'image_path': str(image)})
    monkeypatch.setattr(orchestrator, '_emit', lambda *a: None)
    commit = orchestrator.db.session.commit
    monkeypatch.setattr(orchestrator.db.session, 'commit', lambda: (_ for _ in ()).throw(OSError('database is away')))
    with pytest.raises(OSError):
        orchestrator._process_image_event(b'png')
    monkeypatch.setattr(orchestrator.db.session, 'commit', commit)
    assert image.exists()
    orchestrator.remove_deleted_images()
    assert not image.exists() and not orchestrator.unsaved_images


@pytest.mark.parametrize('shell', ['bash', 'zsh'])
def test_shell_hook_does_not_slow_the_prompt(hooked, tmp_path, shell):
    run_shell(tmp_path, shell, 'true\n' * 9 + 'exit\n')
    durations = sorted(c['duration'] for c in hooked.read_new_commands())
    assert len(durations) >= 1 and durations[len(durations) // 2] < 100


@pytest.mark.parametrize('shell', ['bash', 'zsh'])
def test_shell_hook_is_not_fooled_by_a_reused_process_id(hooked, tmp_path, shell):
    with open(os.path.join(hooked.hook_dir, 'on'), 'w') as on:
        on.write(f'{os.getpid()} 1\n')  # Alive, but not the capture that wrote the file
    run_shell(tmp_path, shell, 'echo unseen\nexit\n')
    assert os.listdir(hooked.hook_dir) == ['on']


def test_captured_text_is_not_printed(app, orchestrator, capsys):
    from datetime import datetime
    from extensions import db
    from models_extended import ActivityEvent, CommandEvent

    now = datetime.utcnow()
    orchestrator._on_command_event({'command': 'ls printedword', 'timestamp': now})
    orchestrator._on_activity_event({'window_title': 'printedword', 'application': 'printedword', 'timestamp': now})
    assert 'printedword' not in capsys.readouterr().out
    with app.app_context():
        CommandEvent.query.filter_by(command='ls printedword').delete()
        ActivityEvent.query.filter_by(window_title='printedword').delete()
        db.session.commit()


def test_cleanup_leaves_an_image_alone_while_its_event_is_saved(app, orchestrator, tmp_path, monkeypatch):
    from agents import ocr_agent
    from extensions import db
    from models_extended import DeletedImage

    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(tmp_path))
    image = tmp_path / 'again.png'
    with app.app_context():
        db.session.add(DeletedImage(path=str(image)))  # An earlier copy of the same image was deleted
        db.session.commit()

    def store(data):
        image.write_bytes(data)
        # The cleanup thread comes by now; it has to wait
        assert not orchestrator._image_lock.acquire(blocking=False)
        return {'success': True, 'extracted_text': 'againword', 'image_path': str(image)}

    monkeypatch.setattr(orchestrator.ocr_agent, 'process_clipboard_image', store)
    orchestrator._process_image_event(b'png')
    orchestrator.remove_deleted_images()
    assert image.exists() and not orchestrator.unsaved_images
    with app.app_context():
        from models_extended import ClipboardEvent
        db.session.delete(ClipboardEvent.query.filter_by(raw_content='againword').one())
        db.session.commit()


@pytest.mark.parametrize('answer, tags', [
    ('["flight", "schedule"]', ['flight', 'schedule']),
    (r'[\"flight\", \"schedule\"]', ['flight', 'schedule']),  # As qwen3.5 answers now and then
    ('```json\n["flight",\n "schedule"]\n```', ['flight', 'schedule']),
    ('Tags: [flight, schedule]', ['flight', 'schedule']),
    ('flight, schedule', ['flight', 'schedule']),
    ('["C#", "int[]", "Terminänderung", "会议"]', ['C#', 'int[]', 'Terminänderung', '会议']),
    ('[{"tag": "flight"}, 3, null, "schedule"]', ['schedule']),  # The dashboard can only show text
    ('[]', []),
    ('I cannot find any tags because this text has no content to speak of.', []),
])
def test_tags_are_clean_however_the_model_writes_them(monkeypatch, answer, tags):
    from agents.llm_processor import LLMProcessor

    processor = LLMProcessor()
    monkeypatch.setattr(LLMProcessor, 'available', True)
    monkeypatch.setattr(processor, '_call_ollama', lambda *a, **k: answer)
    assert processor.extract_tags('text') == tags


def test_a_stopped_analysis_thread_leaves_the_queue_ready(orchestrator, monkeypatch):
    monkeypatch.setattr(orchestrator, 'queue_unfinished_analysis', lambda: 0)  # Rows of other tests
    orchestrator.analysis_queue.put(None)
    orchestrator._analysis_loop()
    assert not orchestrator.analysis_queue.unfinished_tasks


@pytest.mark.parametrize('targets, asked', [
    ('TARGETS UTF8_STRING text/plain text/html', []),
    ('TARGETS text/html text/plain text/plain;charset=utf-8', ['-t', 'text/plain;charset=utf-8']),
    ('TARGETS text/plain', ['-t', 'text/plain']),
])
def test_text_offered_only_under_mime_names_is_read(monkeypatch, targets, asked):
    import subprocess
    from agents.clipboard_watcher import ClipboardWatcher

    monkeypatch.setattr(ClipboardWatcher, '_detect_platform', lambda self: 'xclip')
    watcher = ClipboardWatcher()
    read = []

    def run(command, **kwargs):
        if 'TARGETS' in command:
            return subprocess.CompletedProcess(command, 0, targets, '')
        read.append(command)
        return subprocess.CompletedProcess(command, 0, 'copied', '')

    monkeypatch.setattr(subprocess, 'run', run)
    assert watcher._get_clipboard_content()['content'] == 'copied'
    assert read == [['xclip', '-selection', 'clipboard', '-o', *asked]]


def test_what_began_in_a_pause_is_not_saved_after_it(app, orchestrator, tmp_path):
    from datetime import datetime, timedelta
    from extensions import db
    from models_extended import ClipboardEvent, CommandEvent

    now = time.time()
    # The long command below began in the first of these
    (tmp_path / 'paused-times').write_text(f'{now - 60:.0f} {now - 30:.0f}\n{now - 20:.0f} {now - 10:.0f}\n')

    def command(text, ago):
        started = (datetime.utcnow() - timedelta(seconds=ago)).replace(microsecond=0)
        orchestrator._on_command_event({'command': text, 'timestamp': started})

    command('pausetest before', 65)
    command('pausetest long one', 45)  # Still ran when the pause ended
    command('pausetest after', 5)

    watcher = orchestrator.clipboard_watcher
    watcher.previous_check = now - 18  # Busy with a big image since before the resume
    orchestrator._on_clipboard_event({'type': 'text', 'content': 'pausetest copied in the pause'})
    watcher.previous_check = now - 11  # A moment before the pause ended
    orchestrator._on_clipboard_event({'type': 'text', 'content': 'pausetest copied in its last second'})
    watcher.previous_check = now - 8
    orchestrator._on_clipboard_event({'type': 'text', 'content': 'pausetest copied after it'})

    with app.app_context():
        commands = CommandEvent.query.filter(CommandEvent.command.like('pausetest%'))
        copies = ClipboardEvent.query.filter(ClipboardEvent.raw_content.like('pausetest%'))
        assert [c.command for c in commands.order_by(CommandEvent.id)] == ['pausetest before', 'pausetest after']
        assert [c.raw_content for c in copies] == ['pausetest copied after it']
        commands.delete(synchronize_session=False)
        copies.delete(synchronize_session=False)
        db.session.commit()


def test_a_long_cleanup_does_not_hold_up_the_status(orchestrator, monkeypatch):
    import threading
    from agents import orchestrator as module

    class QuickStop(threading.Event):
        def wait(self, timeout=None):
            return super().wait(0.01)

    cleaning, release, reported = threading.Event(), threading.Event(), []
    orchestrator._stop_event = QuickStop()
    monkeypatch.setattr(module, 'RETENTION_DAYS', 0)
    monkeypatch.setattr(orchestrator, 'paused', cleaning.is_set)
    monkeypatch.setattr(orchestrator, 'report_status', reported.append)
    monkeypatch.setattr(orchestrator, 'queue_missing_summaries', lambda: None)
    monkeypatch.setattr(orchestrator, 'remove_deleted_images', lambda: (cleaning.set(), release.wait(10)))
    monkeypatch.setattr(orchestrator.clipboard_watcher, 'start', lambda: None)
    monkeypatch.setattr(orchestrator.activity_watcher, 'start', lambda: None)
    monkeypatch.setattr(orchestrator.command_logger, 'monitor_commands', lambda **kwargs: None)
    # The old loop waited for its half minute first
    now = time.time()
    clock = iter(range(0, 10 ** 9, 31))
    monkeypatch.setattr(module.time, 'time', lambda: now + next(clock))

    orchestrator.start()
    try:
        assert cleaning.wait(5)
        deadline = time.monotonic() + 2
        while 'paused' not in reported and time.monotonic() < deadline:
            time.sleep(0.01)
        assert 'paused' in reported
    finally:
        orchestrator._stop_event.set()
        release.set()
        orchestrator.analysis_queue.put(None)


def test_a_copy_has_the_time_it_was_made_not_when_it_was_read(app, orchestrator, monkeypatch):
    from datetime import datetime
    from extensions import db
    from models_extended import ClipboardEvent, OCRResult

    monkeypatch.setattr(orchestrator.ocr_agent, 'process_clipboard_image',
                        lambda image: {'success': True, 'extracted_text': 'timetest image', 'image_path': None})
    copied_at = datetime(2026, 5, 4, 3, 2, 1)
    orchestrator._on_clipboard_event({'type': 'image', 'content': b'png', 'timestamp': copied_at})
    orchestrator._process_image_event(*orchestrator.image_queue.get_nowait())
    orchestrator._on_clipboard_event({'type': 'text', 'content': 'timetest text', 'timestamp': copied_at})
    with app.app_context():
        saved = ClipboardEvent.query.filter(ClipboardEvent.raw_content.like('timetest%')).all()
        assert [event.timestamp for event in saved] == [copied_at, copied_at]
        for event in saved:
            OCRResult.query.filter_by(clipboard_event_id=event.id).delete()
            db.session.delete(event)
        db.session.commit()


def test_a_clock_set_back_after_a_pause_does_not_stop_saving(orchestrator, tmp_path):
    now = int(time.time())
    assert orchestrator.past_pauses() == []
    (tmp_path / 'paused-times').write_text(f'{now - 90} {now - 80}\n{now + 3600} {now + 3700}\n')
    assert orchestrator.past_pauses() == [(now - 90, now - 79)]


def test_a_clock_set_back_during_a_command_gives_no_duration(hooked):
    with open(os.path.join(hooked.hook_dir, 'bash.1.commands'), 'w') as f:
        f.write('bash\x001767000000123\x00-19740000\x000\x00/tmp\x00make\x00')
    assert [(c['command'], c['duration']) for c in hooked.read_new_commands()] == [('make', None)]


def test_zsh_history_where_its_first_run_questions_put_it(hooked, tmp_path):
    (tmp_path / '.histfile').write_bytes(b': 1767000000:0;echo wizard caf\xc3\x83\x89\n')  # As zsh writes an e with accent
    assert [(c['command'], c['shell']) for c in hooked.read_new_commands()] == [('echo wizard café', 'zsh')]


@pytest.mark.parametrize('shell', ['bash', 'zsh'])
def test_shell_hook_saves_a_command_once_when_a_part_of_it_exits(hooked, tmp_path, shell):
    typed = ['(exit 9)', 'x=$(exit 3)', 'echo a | (cat; exit 2)']
    run_shell(tmp_path, shell, '\n'.join([*typed, 'exit']) + '\n')
    assert [(c['command'], c['exit_code']) for c in hooked.read_new_commands()] == list(zip(typed, [9, 3, 2]))


@pytest.mark.parametrize('languages, readable', [('eng\nosd\n', True), ('afr\nosd\n', False)])
def test_tesseract_without_english_is_reported_at_the_start(monkeypatch, capsys, languages, readable):
    import subprocess
    from agents.ocr_agent import OCRAgent

    monkeypatch.setattr(subprocess, 'run', lambda command, **kwargs: subprocess.CompletedProcess(
        command, 0, 'List of available languages in "/usr/share/tessdata/" (2):\n' + languages, ''))
    assert OCRAgent().tesseract_available is readable
    assert ('not saved' in capsys.readouterr().out) is not readable


@pytest.mark.parametrize('env, code, expected', [
    ({'EXCLUDE_WINDOWS': 'KeePassXC, My Bank'}, '''from agents.orchestrator import is_excluded
print([is_excluded({'window_title': title}) for title in ('x - Private Browsing', 'keepassxc', 'my bank', 'notes')])''',
     '[True, True, True, False]'),
    ({'EXCLUDE_WINDOWS': 'KeePassXC,"My Bank", \'Notes\', ""'}, '''from agents.orchestrator import is_excluded
print([is_excluded({'window_title': title}) for title in ('my bank - x', 'notes', 'mail')])''', '[True, True, False]'),
    ({'EXCLUDE_WINDOWS': 'KeePassXC,\nMy Bank,\xa0Notes'}, '''from agents.orchestrator import is_excluded
print([is_excluded({'window_title': title}) for title in ('my bank - x', 'notes', 'mail')])''', '[True, True, False]'),
    ({'EXCLUDE_WINDOWS': ''}, '''from agents.orchestrator import is_excluded
print(is_excluded({'window_title': '[InPrivate] page'}), is_excluded({'window_title': 'notes'}))''', 'True False'),
    ({'IMAGE_DIR': '$HOME/my shots'}, 'from agents.ocr_agent import IMAGE_DIR; print(IMAGE_DIR)', '/home/me/my shots'),
    ({'OLLAMA_URL': '10.0.0.5:11434/', 'OLLAMA_MODEL': ''}, '''import llm_processor
from agents.llm_processor import OLLAMA_URL, OLLAMA_MODEL
print(OLLAMA_URL, OLLAMA_MODEL, llm_processor.OLLAMA_URL)''',
     'http://10.0.0.5:11434 qwen3.5:4b http://10.0.0.5:11434'),
    ({'OLLAMA_URL': ''}, 'from agents.llm_processor import OLLAMA_URL; print(OLLAMA_URL)', 'http://localhost:11434'),
])
def test_settings_as_people_type_them(env, code, expected):
    import subprocess
    import sys
    done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=60,
                          cwd=os.path.join(os.path.dirname(os.path.dirname(__file__)), 'backend'),
                          env={'PATH': os.environ['PATH'], 'HOME': '/home/me', 'PYTHONDONTWRITEBYTECODE': '1', **env})
    assert done.stdout.strip() == expected, done.stderr


def test_capture_sh_writes_down_each_pause(tmp_path):
    import subprocess
    (tmp_path / 'sleep').write_text('#!/bin/sh\n')
    (tmp_path / 'sleep').chmod(0o755)

    def capture(command):
        return subprocess.run(['bash', os.path.join(os.path.dirname(os.path.dirname(__file__)), 'capture.sh'), command],
                              env={'HOME': str(tmp_path), 'PATH': f"{tmp_path}:{os.environ['PATH']}"}, timeout=30,
                              capture_output=True, text=True, check=True).stdout

    folder = tmp_path / '.local/share/agentic_logger'
    assert 'not paused' in capture('resume')
    for _ in range(2):
        capture('pause')
        os.utime(folder / 'paused', (1000, 1000))
        capture('pause')  # Again: the pause still began at the first
        capture('resume')
        assert not (folder / 'paused').exists()
    pauses = [line.split() for line in (folder / 'paused-times').read_text().splitlines()]
    assert [began for began, _ in pauses] == ['1000', '1000'] and all(abs(int(e) - time.time()) < 60 for _, e in pauses)


@pytest.mark.parametrize('meanwhile, ends', [('pause', False), ('resume', True)])
def test_a_resume_that_waits_gives_way_to_what_comes_after(tmp_path, meanwhile, ends):
    import subprocess
    # The wait lasts until the test allows it to end
    (tmp_path / 'sleep').write_text('#!/bin/sh\nwhile [ ! -e $HOME/go ]; do /bin/sleep 0.05; done\n')
    (tmp_path / 'sleep').chmod(0o755)
    folder = tmp_path / '.local/share/agentic_logger'

    def capture(command):
        return subprocess.Popen(['bash', os.path.join(os.path.dirname(os.path.dirname(__file__)), 'capture.sh'), command],
                                env={'HOME': str(tmp_path), 'PATH': f"{tmp_path}:{os.environ['PATH']}"},
                                stdout=subprocess.PIPE, text=True)

    capture('pause').communicate(timeout=30)
    first = capture('resume')
    first.stdout.readline()
    second = capture(meanwhile)
    second.stdout.readline()
    (tmp_path / 'go').touch()
    assert 'Left to' in first.communicate(timeout=30)[0]
    second.communicate(timeout=30)
    assert (folder / 'paused').exists() is not ends
    if ends:
        assert len((folder / 'paused-times').read_text().split()) == 2


def test_a_broken_line_does_not_hide_the_other_pauses(orchestrator, tmp_path):
    (tmp_path / 'paused-times').write_text(' 2000\n1000 1010\nx y\n')
    assert orchestrator.past_pauses() == [(1000, 1011)]


@pytest.mark.parametrize('content, is_json', [
    ('{"a": 1}', True), (' [1, 2]\n', True), ('4200', False), ('true', False), ('"quoted"', False), ('[' * 100_000, False),
])
def test_what_counts_as_json(app, orchestrator, content, is_json):
    from extensions import db
    from models_extended import ClipboardEvent
    orchestrator._on_clipboard_event({'type': 'text', 'content': content})
    with app.app_context():
        event = ClipboardEvent.query.filter_by(raw_content=content).one()
        assert event.event_metadata['content']['is_json'] is is_json
        db.session.delete(event)
        db.session.commit()


def test_bash_hook_saves_every_line_of_a_pasted_block(hooked, tmp_path):
    pasted = 'mkdir sub\ncd sub\nls /nope\n echo secret\necho "a\nb"\nsleep 0.3\necho last'
    run_shell(tmp_path, 'bash', f'HISTCONTROL=ignoreboth\n\x1b[200~{pasted}\x1b[201~\necho after\nexit\n', term='xterm')

    commands = hooked.read_new_commands()[1:]

    assert [c['command'] for c in commands] == [
        'mkdir sub', 'cd sub', 'ls /nope', 'echo "a\nb"', 'sleep 0.3', 'echo last', 'echo after']
    assert [c['exit_code'] == 0 for c in commands] == [True, True, False, True, True, True, True]
    assert [c['cwd'] for c in commands] == [str(tmp_path)] * 2 + [str(tmp_path / 'sub')] * 5
    assert 300 <= commands[4]['duration'] < 3000


@pytest.mark.parametrize('shell', ['bash', 'zsh'])
def test_shell_hook_survives_loading_the_settings_again(hooked, tmp_path, shell):
    file = {'bash': '.bashrc', 'zsh': '.zshrc'}[shell]
    run_shell(tmp_path, shell, f'echo one\nsource ~/{file}\necho two\nsource ~/{file}\n(exit 3)\nexit\n',
              before="PROMPT_COMMAND='history -a'; PS0=; precmd_functions=()")
    commands = [(c['command'], c['exit_code']) for c in hooked.read_new_commands()]
    assert commands == [('echo one', 0), (f'source ~/{file}', 0), ('echo two', 0), (f'source ~/{file}', 0), ('(exit 3)', 3)]


@pytest.mark.parametrize('share', ['history -a; history -n', 'history -a; history -c; history -r'])
@pytest.mark.parametrize('control', ['ignoreboth', 'ignoreboth:erasedups'])
@pytest.mark.parametrize('setting', ["PROMPT_COMMAND='{}'", "PROMPT_COMMAND=(: '{}')"])
def test_bash_hook_leaves_commands_of_other_terminals_to_them(hooked, tmp_path, share, control, setting):
    typed = 'echo mine\necho other >> ~/.bash_history\n echo secret\necho "last"\nexit\n'
    run_shell(tmp_path, 'bash', typed, before=f'HISTCONTROL={control}; {setting.format(share)}')
    assert [c['command'] for c in hooked.read_new_commands()] == [
        'echo mine', 'echo other >> ~/.bash_history', 'echo "last"']


@pytest.mark.parametrize('shell, settings', [
    ('bash', "IFS=$'\\n'"), ('bash', 'IFS='), ('bash', 'set -u'), ('bash', 'set +B'), ('bash', 'set -f'), ('bash', 'set -e'),
    ('bash', 'set -o posix'), ('bash', 'shopt -s nullglob failglob extglob nocasematch'),
    ('zsh', "IFS=$'\\n'"), ('zsh', 'setopt no_unset'), ('zsh', 'setopt ignore_braces'), ('zsh', 'setopt ksh_arrays'),
    ('zsh', 'setopt sh_word_split glob_subst'), ('zsh', 'set -e'), ('zsh', 'setopt warn_create_global warn_nested_var'),
])
@pytest.mark.parametrize('place', ['before', 'typed'])
def test_shell_hook_works_whatever_the_user_has_set(hooked, tmp_path, shell, settings, place):
    typed = 'echo one\n\n! true\necho three\nexit\n'
    shown = run_shell(tmp_path, shell, typed if place == 'before' else f'{settings}\n{typed}',
                      before=settings if place == 'before' else '')
    assert [c['command'] for c in hooked.read_new_commands()][-3:] == ['echo one', '! true', 'echo three']
    assert '__agl' not in shown


@pytest.mark.parametrize('shell', ['bash', 'zsh'])
def test_shell_hook_does_not_close_the_terminal_while_capture_is_off(hooked, tmp_path, shell):
    hooked.stop()
    assert 'still 42' in run_shell(tmp_path, shell, 'set -e\n\necho still $((6 * 7))\nexit\n')


@pytest.mark.parametrize('shell, trap', [('bash', 'ERR'), ('zsh', 'ZERR')])
def test_shell_hook_does_not_set_off_an_error_trap(hooked, tmp_path, shell, trap):
    shown = run_shell(tmp_path, shell, f"trap 'echo failed $((6 * 7))' {trap}\nfalse\n\n\nexit\n")
    assert shown.count('failed 42') == 1


def test_bash_hook_leaves_the_last_match_and_child_shells_alone(hooked, tmp_path):
    shown = run_shell(tmp_path, 'bash', '[[ foo123 =~ ([0-9]+) ]]\necho "<${BASH_REMATCH[1]}>"\nbash --norc\n\nexit\nexit\n',
                      before="export PS0= PROMPT_COMMAND=:")
    assert '<123>' in shown
    assert 'not found' not in shown


def test_what_happens_while_the_database_is_away_is_saved_later(app, orchestrator, tmp_path, monkeypatch):
    from datetime import datetime
    from sqlalchemy.exc import OperationalError
    from agents import ocr_agent
    from extensions import db
    from models_extended import ActivityEvent, ClipboardEvent, CommandEvent, OCRResult

    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(tmp_path))
    monkeypatch.setattr(orchestrator.ocr_agent, 'process_image',
                        lambda path: {'success': True, 'extracted_text': 'awayword image', 'confidence': 0.9})
    at = datetime(2026, 1, 2, 3, 4, 5)
    commit = db.session.commit

    def refuse():
        db.session.flush()  # The connection may break this late
        raise OperationalError('', {}, Exception('connection refused'))

    monkeypatch.setattr(db.session, 'commit', refuse)
    orchestrator._on_clipboard_event({'type': 'text', 'content': 'awayword one', 'timestamp': at})
    orchestrator._on_clipboard_event({'type': 'text', 'content': 'awayword two', 'timestamp': at})
    orchestrator._on_clipboard_event({'type': 'image', 'content': b'awayimage', 'timestamp': at})
    orchestrator._process_image_event(*orchestrator.image_queue.get_nowait())
    orchestrator._on_activity_event({'window_title': 'awayword', 'application': 'app', 'timestamp': at})
    orchestrator._on_command_event({'command': 'echo awayword', 'timestamp': at})
    orchestrator.save_waiting()
    assert len(orchestrator.waiting) == 5 and orchestrator.analysis_queue.empty()

    monkeypatch.setattr(db.session, 'commit', commit)
    orchestrator.save_waiting()

    assert not orchestrator.waiting and orchestrator.analysis_queue.qsize() == 3
    with app.app_context():
        copies = ClipboardEvent.query.filter(ClipboardEvent.raw_content.like('awayword%')).order_by(ClipboardEvent.id).all()
        window = ActivityEvent.query.filter_by(window_title='awayword').one()
        command = CommandEvent.query.filter_by(command='echo awayword').one()
        assert [copy.raw_content for copy in copies] == ['awayword one', 'awayword two', 'awayword image']
        assert OCRResult.query.filter_by(clipboard_event_id=copies[2].id).one().confidence == 0.9
        assert os.listdir(tmp_path) == [os.path.basename(copies[2].image_path)]
        assert {row.timestamp for row in [*copies, window, command]} == {at}
        for row in [*copies, window, command]:
            db.session.delete(row)
        db.session.commit()


def test_an_event_the_database_refuses_does_not_block_the_waiting_ones(app, orchestrator, monkeypatch):
    from extensions import db
    from models_extended import CommandEvent

    orchestrator.waiting = [('command', CommandEvent(command=object())), ('command', CommandEvent(command='echo waited'))]
    orchestrator.save_waiting()
    assert not orchestrator.waiting
    with app.app_context():
        db.session.delete(CommandEvent.query.filter_by(command='echo waited').one())
        db.session.commit()


def test_an_image_left_by_a_capture_that_stopped_before_saving_is_removed(app, orchestrator, tmp_path, monkeypatch):
    import images
    from agents import ocr_agent

    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(tmp_path))
    source = tmp_path / 'source'
    source.write_bytes(b'left')
    ocr_agent.OCRAgent._store_image(b'left')
    (tmp_path / 'other.png').touch()  # Not known to this database, so not ours to judge

    orchestrator.unsaved_images |= images.left_unsaved()
    orchestrator.remove_deleted_images()

    assert sorted(os.listdir(tmp_path)) == ['other.png', 'source']


def test_embeddings_are_made_once_the_model_works_again(app, orchestrator, monkeypatch):
    from extensions import db
    from models_extended import ClipboardEvent

    works = False
    monkeypatch.setattr(orchestrator, '_analyse', lambda text: (None, None, [1.0] if works else None))
    with app.app_context():
        events = [ClipboardEvent(raw_content=f'modelword {i}', content_type='text') for i in range(3)]
        db.session.add_all(events)
        db.session.commit()
        ids = [event.id for event in events]
    orchestrator.queue_unfinished_analysis()
    assert not orchestrator.embeddings_missing
    while not orchestrator.analysis_queue.empty():
        orchestrator.analysis_queue.get()

    orchestrator.analyse_clipboard_event(ids[0])
    assert orchestrator.embeddings_missing and not orchestrator.embeddings_work
    works = True
    orchestrator.analyse_clipboard_event(ids[1])
    assert orchestrator.embeddings_missing and orchestrator.embeddings_work
    assert set(ids) - {ids[1]} <= set(_drain(orchestrator, orchestrator.queue_unfinished_analysis))
    with app.app_context():
        ClipboardEvent.query.filter(ClipboardEvent.id.in_(ids)).delete()
        db.session.commit()


def test_a_new_copy_shows_that_the_model_works_again(app, orchestrator, monkeypatch):
    from extensions import db
    from models_extended import ClipboardEvent

    orchestrator.embeddings_work = False
    monkeypatch.setattr(orchestrator.llm_processor, 'generate_embedding', lambda text: [1.0])
    orchestrator._process_text_event('copied when the model was back')
    orchestrator.save_embedding(orchestrator.embedding_queue.get())
    assert orchestrator.embeddings_work
    with app.app_context():
        ClipboardEvent.query.filter_by(raw_content='copied when the model was back').delete()
        db.session.commit()


def test_a_window_title_that_is_not_utf8_is_read(monkeypatch, tmp_path):
    from agents.activity_watcher import ActivityWatcher

    xdotool = tmp_path / 'xdotool'
    xdotool.write_text('#!/bin/sh\n[ $1 = getactivewindow ] && echo 42 || printf "My Bank \\334bersicht\\n"\n')
    xdotool.chmod(0o755)
    monkeypatch.setenv('PATH', f"{tmp_path}:{os.environ['PATH']}")
    window = ActivityWatcher()._read_x11_window()
    assert window and window[0] == 'My Bank Übersicht'


def test_bash_hook_keeps_a_pasted_block_apart_when_history_drops_old_repeats(hooked, tmp_path):
    (tmp_path / 'sub').mkdir()
    run_shell(tmp_path, 'bash', 'echo a\necho b\n\x1b[200~cd sub\nfalse\necho c\necho a\necho b\x1b[201~\n echo secret\nexit\n',
              before='HISTCONTROL=ignoreboth:erasedups', term='xterm')
    assert [(c['command'], c['exit_code'], c['cwd'] == str(tmp_path)) for c in hooked.read_new_commands()] == [
        ('echo a', 0, True), ('echo b', 0, True), ('cd sub', 0, True), ('false', 1, False), ('echo c', 0, False),
        ('echo a', 0, False), ('echo b', 0, False)]


def test_bash_hook_does_not_save_the_last_command_of_an_earlier_terminal(hooked, tmp_path):
    (tmp_path / '.bash_history').write_text('echo from yesterday\n')
    run_shell(tmp_path, 'bash', ' echo secret\necho today\nexit\n', before='HISTCONTROL=ignoreboth:erasedups')
    assert [c['command'] for c in hooked.read_new_commands()] == ['echo today']


@pytest.mark.parametrize('kind, content', [('text', 'gapword'), ('image', b'gapimage')])
def test_a_connection_lost_right_after_a_save_does_not_make_it_wait(app, orchestrator, tmp_path, monkeypatch, kind, content):
    from sqlalchemy.exc import OperationalError
    from agents import ocr_agent
    from extensions import db
    from models_extended import ClipboardEvent, OCRResult

    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(tmp_path))
    monkeypatch.setattr(orchestrator.ocr_agent, 'process_image', lambda path: {'success': True, 'extracted_text': 'gapword'})
    commit = db.session.commit

    def commit_then_lose_the_connection():
        commit()
        monkeypatch.setattr(db.session(), 'execute', lose)
        monkeypatch.setattr(db.session(), 'connection', lose)

    def lose(*args, **kwargs):
        raise OperationalError('', {}, Exception('server closed the connection'))

    monkeypatch.setattr(db.session, 'commit', commit_then_lose_the_connection)
    orchestrator._on_clipboard_event({'type': kind, 'content': content})
    if kind == 'image':
        orchestrator._process_image_event(*orchestrator.image_queue.get_nowait())
    monkeypatch.setattr(db.session, 'commit', commit)

    assert not orchestrator.waiting and orchestrator.analysis_queue.qsize() == 1
    with app.app_context():
        OCRResult.query.delete()
        assert ClipboardEvent.query.filter_by(raw_content='gapword').delete() == 1
        db.session.commit()


def test_bash_hook_works_where_the_history_date_is_read_only(hooked, tmp_path):
    run_shell(tmp_path, 'bash', 'echo one\n echo secret\necho "a\nb"\nexit\n', before='readonly HISTTIMEFORMAT="%F %T "')
    assert [c['command'] for c in hooked.read_new_commands()] == ['echo one', 'echo "a\nb"']


def test_a_working_model_for_commands_brings_back_embeddings_for_copies(app, orchestrator, monkeypatch):
    from extensions import db
    from models_extended import ActivityEvent, CommandEvent

    orchestrator.embeddings_work = False
    with app.app_context():
        db.session.add(CommandEvent(command='echo modelback'))
        db.session.commit()
        db.session.add(ActivityEvent(window_title='modelback'))
        db.session.commit()
    tries = []
    monkeypatch.setattr(orchestrator.llm_processor, 'generate_embeddings', tries.append)
    orchestrator.embed_new_texts()
    # Not once more for windows: a try without the model takes over a minute
    assert not orchestrator.embeddings_work and len(tries) == 1 and orchestrator.embed_again_at > time.monotonic() + 500
    monkeypatch.setattr(orchestrator.llm_processor, 'generate_embeddings', lambda texts: [[0.1] * 384 for _ in texts])
    orchestrator.embed_new_texts()
    assert orchestrator.embeddings_work
    with app.app_context():
        CommandEvent.query.filter_by(command='echo modelback').delete()
        ActivityEvent.query.filter_by(window_title='modelback').delete()
        db.session.commit()


def test_copies_go_on_while_a_picture_is_read(app, orchestrator, monkeypatch):
    import threading
    from datetime import datetime

    window = {'window_title': 'first', 'application': 'viewer', 'url': None}
    monkeypatch.setattr(orchestrator.activity_watcher, 'get_current', lambda: dict(window))
    reading, go_on = threading.Event(), threading.Event()
    saved = []

    def read(image):
        reading.set()
        assert go_on.wait(10)
        return {'success': False, 'error': 'made up'}

    monkeypatch.setattr(orchestrator.ocr_agent, 'process_clipboard_image', read)
    monkeypatch.setattr(orchestrator, '_process_text_event', lambda content, at, window: saved.append(content))
    real = orchestrator._process_image_event
    monkeypatch.setattr(orchestrator, '_process_image_event', lambda *image: (saved.append(image), real(*image)))
    at = datetime(2026, 1, 2)
    worker = threading.Thread(target=orchestrator._image_loop)
    worker.start()
    try:
        orchestrator._on_clipboard_event({'type': 'image', 'content': b'big', 'timestamp': at})
        assert reading.wait(5)
        window['window_title'] = 'second'
        orchestrator._on_clipboard_event({'type': 'text', 'content': 'meanwhile'})
        assert saved == [(b'big', at, {'window_title': 'first', 'application': 'viewer', 'url': None}), 'meanwhile']
    finally:
        orchestrator._stop_event.set()
        go_on.set()
        worker.join(10)


def test_a_picture_is_read_without_leaving_a_file(monkeypatch, tmp_path):
    import subprocess
    from agents.ocr_agent import OCRAgent

    monkeypatch.setenv('TMPDIR', str(tmp_path))
    agent = OCRAgent()
    agent.tesseract_available = True

    def run(command, input, **kwargs):
        assert input == b'png' and not os.listdir(tmp_path)
        return subprocess.CompletedProcess(command, 0, 'password: caf\u00e9'.encode(), b'')

    monkeypatch.setattr(subprocess, 'run', run)
    result = agent.process_clipboard_image(b'png')
    assert result['extracted_text'] == SENSITIVE_PLACEHOLDER and result['image_path'] is None


@pytest.mark.parametrize('stamp, reads', [(b'1234\n', 1), (b'0\n', 3), (None, 3)])
def test_a_picture_is_fetched_once_for_each_copy(monkeypatch, stamp, reads):
    import subprocess
    from agents.clipboard_watcher import ClipboardWatcher

    fetched = []

    def run(command, **kwargs):
        target = command[command.index('-t') + 1]
        if target == 'image/png':
            fetched.append(target)
        out = {'TARGETS': 'TIMESTAMP\nimage/png\n' if stamp else 'image/png\n', 'TIMESTAMP': stamp, 'image/png': b'png'}[target]
        return subprocess.CompletedProcess(command, 0, out, b'')

    saved = []
    watcher = ClipboardWatcher(on_change_callback=saved.append)
    watcher.platform = 'xclip'
    monkeypatch.setattr(subprocess, 'run', run)
    for _ in range(3):
        watcher._check_clipboard()
    assert len(fetched) == reads and len(saved) == 1


@pytest.mark.parametrize('text, card', [
    ('4111 1111 1111 1111', True), ('4111 111111111111', True), ('411111111111 1111', True), ('4111-1111-1111-1111', True),
    ('3782822463 10005', True), ('3782 822463 10005', True), ('4111 1111 1111 1112', False), ('4111-1111 1111-1111', False)])
def test_card_numbers_with_spaces_lost_in_a_picture(text, card):
    from agents.ocr_agent import filter_sensitive_content
    assert (filter_sensitive_content(f'Card {text} valid') == SENSITIVE_PLACEHOLDER) == card


def test_an_event_saved_as_the_connection_broke_is_not_saved_twice(app, orchestrator, monkeypatch):
    from datetime import datetime
    from sqlalchemy.exc import OperationalError
    from extensions import db
    from models_extended import ClipboardEvent, CommandEvent

    commit = db.session.commit

    def commit_without_an_answer():
        commit()
        raise OperationalError('', {}, Exception('server closed the connection'))

    monkeypatch.setattr(db.session, 'commit', commit_without_an_answer)
    orchestrator._on_clipboard_event({'type': 'text', 'content': 'onceword', 'timestamp': datetime(2026, 1, 2)})
    orchestrator._on_command_event({'command': 'echo onceword', 'timestamp': datetime(2026, 1, 2)})
    assert len(orchestrator.waiting) == 2
    monkeypatch.setattr(db.session, 'commit', commit)
    orchestrator.save_waiting()

    assert not orchestrator.waiting and orchestrator.analysis_queue.qsize() == 1
    with app.app_context():
        db.session.delete(ClipboardEvent.query.filter_by(raw_content='onceword').one())
        db.session.delete(CommandEvent.query.filter_by(command='echo onceword').one())
        db.session.commit()


def test_only_markers_from_capture_count_as_unsaved_images(monkeypatch, tmp_path):
    import images
    from agents import ocr_agent

    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(tmp_path))
    mine = tmp_path / ('a1' * 32 + '.png')
    for name in (mine.name, 'draft.png'):
        (tmp_path / f'{name}.unsaved').touch()
    assert images.left_unsaved() == {str(mine)}


def test_a_long_title_is_checked_whole_and_saved_short(orchestrator, monkeypatch):
    from agents.orchestrator import filter_window, is_excluded

    title = 'a long page ' * 60 + '- Private Browsing'
    monkeypatch.setattr(orchestrator.activity_watcher, '_is_gnome_wayland', lambda: False)
    monkeypatch.setattr(orchestrator.activity_watcher, '_read_x11_window', lambda: (title, 'Firefox'))
    window = orchestrator.activity_watcher._get_active_window()
    assert is_excluded(window) and len(filter_window(window)['window_title']) == 500


def test_copying_an_image_again_does_not_write_its_file_again(monkeypatch, tmp_path):
    from agents import ocr_agent

    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(tmp_path))
    path = ocr_agent.OCRAgent._store_image(b'png')
    os.utime(path, (1, 1))
    assert ocr_agent.OCRAgent._store_image(b'png') == path and os.path.getmtime(path) == 1
    with open(path, 'wb') as broken:
        broken.write(b'pn, cut off')
    ocr_agent.OCRAgent._store_image(b'png')
    with open(path, 'rb') as image:
        assert image.read() == b'png'


def test_stopping_saves_the_commands_already_read(logger):
    import threading

    command_logger, zsh = logger
    saving, saved = threading.Event(), []

    def save(command):
        saving.set()
        time.sleep(0.1)
        saved.append(command['command'])

    command_logger.monitor_commands(save, check_interval=0.05)
    command_logger.read_new_commands = lambda: [{'command': 'echo one'}, {'command': 'echo two'}] if not saving.is_set() else []
    assert saving.wait(5)
    command_logger.stop()
    assert saved == ['echo one', 'echo two']


def test_a_command_from_just_before_a_pause_is_saved(app, orchestrator, tmp_path):
    from datetime import datetime, timedelta
    from extensions import db
    from models_extended import CommandEvent

    pause = tmp_path / 'paused'
    pause.touch()
    now = int(time.time())

    def command(text, began, ago):
        os.utime(pause, (began, began))
        orchestrator._on_command_event({'command': text, 'timestamp': datetime(1970, 1, 1) + timedelta(seconds=now - ago)})

    command('edgeword before', now - 3, 4)
    command('edgeword same second', now - 3, 3)
    command('edgeword during', now - 3, 1)
    command('edgeword clock set back', now + 3600, 1)
    with app.app_context():
        saved = CommandEvent.query.filter(CommandEvent.command.like('edgeword%')).all()
        assert [row.command for row in saved] == ['edgeword before']
        db.session.delete(saved[0])
        db.session.commit()


def test_the_window_open_after_a_pause_is_saved_then(app, orchestrator, tmp_path, monkeypatch):
    from datetime import datetime
    from extensions import db
    from models_extended import ActivityEvent

    watcher = orchestrator.activity_watcher
    pause = tmp_path / 'paused'
    for title, paused in (('edge editor', False), ('edge bank', True), ('edge terminal', True), ('edge terminal', False),
                          ('edge terminal', False)):
        monkeypatch.setattr(watcher, '_get_active_window', lambda title=title: {
            'window_title': title, 'application': 'app', 'url': None, 'timestamp': datetime.utcnow()})
        pause.touch() if paused else pause.unlink(missing_ok=True)
        watcher._check_activity()
    with app.app_context():
        saved = ActivityEvent.query.filter(ActivityEvent.window_title.like('edge %')).order_by(ActivityEvent.id).all()
        assert [row.window_title for row in saved] == ['edge editor', 'edge terminal']
        for row in saved:
            db.session.delete(row)
        db.session.commit()


def test_a_command_from_just_before_a_stop_is_saved(logger):
    command_logger, zsh = logger
    seen = []
    command_logger.monitor_commands(lambda command: seen.append(command['command']), check_interval=60)
    append(zsh, 'just before')
    command_logger.stop()
    assert seen == ['just before']


def test_a_stop_leaves_the_hook_file_for_the_next_start(hooked):
    seen = []
    hooked.monitor_commands(lambda command: seen.append(command['command']), check_interval=60)
    with open(os.path.join(hooked.hook_dir, 'bash.1.commands'), 'w') as f:
        f.write('bash\x001767000000123\x005\x000\x00/tmp\x00make\x00')
    hooked.stop()
    assert not seen and [(c['command'], c['user']) for c in hooked.read_new_commands()] == [('make', hooked.user)]


def test_commands_without_a_time_are_left_out_when_a_pause_may_cover_them(orchestrator, tmp_path):
    now = int(time.time())
    pause = tmp_path / 'paused'
    (tmp_path / 'paused-times').write_text(f'{now - 100} {now - 50}\n')
    assert not orchestrator._in_a_pause(now - 110, now - 105)
    assert orchestrator._in_a_pause(now - 110, now - 95)
    assert orchestrator._in_a_pause(now - 52, now - 45)  # Typed while the resume waited, read after it
    assert not orchestrator._in_a_pause(now - 47, now - 45)
    pause.touch()
    os.utime(pause, (now - 10, now - 10))
    assert not orchestrator._in_a_pause(now - 15, now - 12)
    assert orchestrator._in_a_pause(now - 15, now - 9)


def test_history_without_times_says_when_it_can_have_run(hooked, tmp_path):
    bash = tmp_path / '.bash_history'
    bash.write_text('')
    hooked._start_at_end(str(bash))
    hooked.open_since = 1000.0
    bash.write_text('echo plain\n')
    os.utime(bash, (1004, 1004))
    command, = hooked.read_new_commands()
    assert command['since'] == 1000.0 and command['timestamp'].isoformat() == '1970-01-01T00:16:44'
    bash.write_text('echo plain\n#1767000000\necho timed\n')
    command, = hooked.read_new_commands()
    assert command['command'] == 'echo timed' and 'since' not in command


def test_zsh_history_written_anew_without_times_goes_on_after_it(logger):
    command_logger, zsh = logger
    old = [f'old {n}' for n in range(200)]
    append(zsh, *old, 'c1')
    command_logger.read_new_commands()
    # Another terminal exits: all times are gone, so nobody can tell what is new
    zsh.write_text('\n'.join([*old, 'c1', 'c2', 'c3']) + '\n: 1767000000:0;c4\n')
    assert [c['command'] for c in command_logger.read_new_commands()] == []
    append(zsh, 'c5')
    assert [c['command'] for c in command_logger.read_new_commands()] == ['c5']


def test_a_clock_set_back_in_a_pause_dates_the_pause_anew(orchestrator, tmp_path):
    orchestrator._follow_clock()
    pause = tmp_path / 'paused'
    pause.touch()
    before = pause.stat().st_mtime
    orchestrator._follow_clock()
    assert pause.stat().st_mtime == before
    os.utime(pause, (time.time() + 3600,) * 2)
    orchestrator._follow_clock()
    assert time.time() - 10 < pause.stat().st_mtime < time.time()


@pytest.mark.parametrize('before, after, new', [
    # zsh with HIST_IGNORE_ALL_DUPS writes the file anew at each exit, without the older copies of what was typed again.
    # Nothing surely tells the new ones from old ones, which may be from a pause: none is saved
    ([': 1700000001:0;make', ': 1700000002:0;ls'], [': 1700000001:0;make', ': 1700000009:0;true one', ': 1700000010:0;ls'], []),
    (['make', 'true in a pause', 'exit'], ['make', 'true in a pause', 'true one', 'exit'], []),
    ([': 1700000001:0;make', ': 1700000002:0;: > app.log', ': 1700000003:0;true in a pause'],
     ['make', '\\: > app.log', 'true in a pause', 'exit'], []),
    # The last lines were deleted by hand; the ls that is left is an older one
    (['ls', 'true old', *(f'true {n}' for n in range(90)), 'ls'], ['ls', 'true old', 'true new'], []),
    # Only the oldest lines were dropped, to keep the size
    ([f'true {n}' for n in range(300)], [*(f'true {n}' for n in range(50, 300)), 'true new'], ['true new']),
])
def test_only_what_is_surely_new_is_read_from_a_history_written_anew(logger, before, after, new):
    command_logger, zsh = logger
    zsh.write_text('\n'.join(['echo old', *before]) + '\n')
    for path, _ in command_logger._history_files():
        command_logger._start_at_end(path)
    zsh.write_text('\n'.join(after) + '\n')
    assert [c['command'] for c in command_logger.read_new_commands()] == new


@pytest.mark.parametrize('setting', ['PROMPT_COMMAND="history -a; $PROMPT_COMMAND"',
                                     'PROMPT_COMMAND="${PROMPT_COMMAND:+$PROMPT_COMMAND; }history -a"',
                                     'PROMPT_COMMAND=("history -a" "${PROMPT_COMMAND[@]}")'])
def test_bash_hook_keeps_exit_codes_after_loading_the_settings_again(hooked, tmp_path, setting):
    reload = 'source ~/.bashrc'
    run_shell(tmp_path, 'bash', f'false\n{reload}\n(exit 3)\n{reload}\n(exit 4)\nnosuch\nexit\n', before=setting)
    codes = [(c['command'], c['exit_code']) for c in hooked.read_new_commands() if c['command'] != reload]
    assert codes == [('false', 1), ('(exit 3)', 3), ('(exit 4)', 4), ('nosuch', 127)]


@pytest.mark.parametrize('tool', [
    # As direnv and bash-preexec look for themselves
    'P=";$PROMPT_COMMAND;"; [[ $P == *";tool;"* ]] || PROMPT_COMMAND="tool${PROMPT_COMMAND:+;$PROMPT_COMMAND}"',
    '[[ -n $loaded ]] || PROMPT_COMMAND=("__bp_precmd_invoke_cmd" "${PROMPT_COMMAND[@]}" "tool"); loaded=1',
])
def test_bash_hook_gets_along_with_other_tools_after_loading_the_settings_again(hooked, tmp_path, tool):
    reload = 'source ~/.bashrc\n'
    shown = run_shell(tmp_path, 'bash', f'{reload * 5}(exit 3)\necho "[${{PROMPT_COMMAND[*]}}]" "last=${{PROMPT_COMMAND[-1]}}"\nexit\n',
                      before='tool() { return $?; }; __bp_precmd_invoke_cmd() { return $?; }\n' + tool)
    assert ('(exit 3)', 3) in [(c['command'], c['exit_code']) for c in hooked.read_new_commands()]
    commands = shown.rpartition('\n[')[2] if '\n[' in shown else shown.rpartition('[$')[2]
    assert commands.count('tool') <= 3


def test_bash_hook_keeps_exit_codes_with_bash_preexec_and_another_tool(hooked, tmp_path):
    tools = ('__bp_precmd_invoke_cmd() { return $?; }; PROMPT_COMMAND="true; $PROMPT_COMMAND"\n'
             '[[ -n $loaded ]] || PROMPT_COMMAND=("__bp_precmd_invoke_cmd" "$PROMPT_COMMAND"); loaded=1')
    run_shell(tmp_path, 'bash', 'source ~/.bashrc\n(exit 3)\nexit\n', before=tools)
    assert ('(exit 3)', 3) in [(c['command'], c['exit_code']) for c in hooked.read_new_commands()]


@pytest.mark.parametrize('file', ['.bash_history', '.zsh_history'])
def test_a_deleted_last_line_does_not_bring_old_commands_back(hooked, tmp_path, file):
    # The same command stands further up, before what was typed in a pause
    before = ['true start', 'df -h', *(f'true {n}' for n in range(100)), 'true in a pause', *(f'true {n}' for n in range(200, 250))]
    history = tmp_path / file
    history.write_text('\n'.join([*before, 'true password', 'df -h', '']))
    hooked._start_at_end(str(history))
    history.write_text('\n'.join([*before, 'true new', '']))
    assert [c['command'] for c in hooked.read_new_commands()] in ([], ['true new'])


@pytest.mark.parametrize('shell', ['bash', 'zsh'])
def test_a_command_without_a_time_counts_from_when_its_terminal_was_opened(hooked, tmp_path, shell):
    import pty
    if not shutil.which(shell):
        pytest.skip(f'{shell} is not installed')
    pid, terminal = pty.fork()
    if not pid:
        os.execvpe(shell, [shell, '-c', 'sleep 30; true'], shell_env(tmp_path))
    try:
        opened = time.time()
        assert wait_for(lambda: hooked._terminals_open_since() < time.time() - 0.5)
        hooked.open_since = 0
        hooked._read_history()
        assert hooked.open_since <= opened + 0.1  # Another one may be open since longer on this machine
        history = tmp_path / '.bash_history'  # Some keep it when they move to zsh
        history.write_text('true typed any time\n')
        command, = hooked.read_new_commands()
        assert command['since'] <= opened + 0.1
    finally:
        os.kill(pid, 9)
        os.close(terminal)
        os.waitpid(pid, 0)


def test_lines_glued_to_a_timed_bash_command_count_as_without_a_time(hooked, tmp_path, orchestrator):
    # A terminal that writes no times closes right after one that does has written: its lines look like the same command
    history = tmp_path / '.bash_history'
    history.write_text('')
    hooked._start_at_end(str(history))
    hooked.open_since = 1000.0
    history.write_text('#1700000000\ntrue timed\n#1700000001\ntrue timed\ntrue in a pause\n')
    os.utime(history, (1700000500, 1700000500))
    one, glued = hooked.read_new_commands()
    assert 'since' not in one
    assert (glued['since'], glued['until']) == (1000.0, 1700000500)


def test_a_terminal_counts_as_open_while_capture_runs_in_its_background(hooked, tmp_path):
    import subprocess
    import sys
    code = ('import os, sys; sys.path.insert(0, sys.argv[1])\n'
            'from agents.command_logger import CommandLogger\n'
            'print("open", CommandLogger._terminals_open_since(), flush=True)')
    (tmp_path / 'look.py').write_text(code)
    backend = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'backend')
    look = f'{sys.executable} {tmp_path}/look.py {backend}'
    started = time.time()
    shown = subprocess.run(['script', '-qec', 'bash --norc -i', '/dev/null'], cwd=tmp_path, env=shell_env(tmp_path),
                           input=f'sleep 1\n{look} &\nwait\nexit\n'.encode(), capture_output=True, timeout=30).stdout.decode()
    opened = float(shown.rpartition('open ')[2].split()[0])
    assert opened < started + 0.7  # Before the sleep; another terminal may be open since longer


def test_a_busy_program_at_the_start_does_not_turn_copies_off(monkeypatch):
    import subprocess
    from agents.clipboard_watcher import ClipboardWatcher

    def busy(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs['timeout'])

    monkeypatch.setenv('DISPLAY', ':99')
    monkeypatch.setattr(shutil, 'which', lambda name: f'/usr/bin/{name}')
    monkeypatch.setattr(subprocess, 'run', busy)
    assert ClipboardWatcher()._detect_platform() == 'xclip'


@pytest.mark.parametrize('text, hidden', [
    # As tesseract reads them: a space in the key, I as l, J as a bracket
    ('Personal access token\nghp_aB3dE5f67hI9KL ImN2pQ4rS6tUBVWOxY22A4', True),
    ('Your key AlzaSyB3dE5f67 hI9KLmN2pQ4rS6t', True), ('ey}hbGciOiJIUzI1NiJ9.ey}zdWIi', True), ('glpat -aB3dE5f67hI9', True),
    ('sk-ant -api03-aB3dE5f67', True), ('AK1A QWERTY2345', True), ('AKTIA3Z4LLJ4E2AA', True), ('gl pat - 8aSmUqTYMN', True), ('npm_r6d@FEMpYds', True), ('APLKEY=aB3dE5f67', True), ('sk_live_aB3d E5f6', True),
    ('APl_KEY = MySecretValue', True),
    ('sk-proj-ts3 vpKaaBd', True), ('path = hf_hub_download(repo_id="bert")', False),
    ('ASIA PACIFIC 2026 results', False), ('Alzamiento de 1936', False), ('npm_config_registry', False), ('pypi-package', False),
    ('they} say (hey) keyboard', False), ('return (ex, ey)\nreturn 5', False), ('grid[ey][ex]==2', False),
    ('ey Jonathan broke the build', False), ('Alza 3,5% en alquileres, AlzaPlus+', False), ('AKTA OSOBOWE', False),
    ('ghp_ Personal access token, github_pat_ fine-grained, glpat- GitLab', False), ('if sk_test_mode: pass', False), ('pip install ghp_import', False), ('func(ex, ey) Returns a vector', False), ('| ey | Country |', False),
    ('sk_test_Fixture', False), ('if (ey) setError(err)', False), ('| ey | US_EAST |', False), ('set sk-proj-your-key or sk-ant-...', False), ('commit 3f2a9bc81d7e4f60a1b2c3d4e5f60718293a4b5c', False), ('sk-learn and hf_hub', False),
])
def test_keys_in_pictures_are_hidden_also_when_misread(text, hidden):
    assert (filter_picture_text(text) == SENSITIVE_PLACEHOLDER) == hidden


@pytest.mark.parametrize('text, kind', [
    ('[ERROR] disk full on server nine', 'text'), ('More functionality is planned for spring', 'text'),
    ('{"a": [1, 2]}', 'json'), ('function add(a, b) { return a + b }', 'code'), ('<script src="a.js"></script>', 'code'),
    ('const next = function() { return 1 }', 'code'), ('{"cell": "import os"}', 'json'),
])
def test_the_kind_of_a_copy_is_the_one_its_filter_finds(orchestrator, text, kind):
    from agents.clipboard_watcher import ClipboardEventExtractor

    found = orchestrator._content_metadata(text)
    assert ClipboardEventExtractor.get_content_type(text) == kind
    assert (found['is_json'], found['is_code']) == (kind == 'json', kind == 'code')


def test_a_shell_in_a_container_of_another_user_is_not_an_open_terminal(monkeypatch, tmp_path):
    from agents import command_logger

    (tmp_path / 'stat').write_text(f'7 (sh) S 1 7 7 34816 7 {"0 " * 13}1 0\n')
    (tmp_path / 'status').write_text('Name:\tsh\nNSpid:\t7\t1\n')
    monkeypatch.setattr(command_logger.glob, 'glob', lambda pattern: [str(tmp_path)])
    assert CommandLogger._terminals_open_since() < time.time() - 1  # One's own, as in rootless podman, may share the home
    monkeypatch.setattr(command_logger.os, 'getuid', lambda: os.stat(tmp_path).st_uid + 1)
    assert CommandLogger._terminals_open_since() > time.time() - 1
    (tmp_path / 'status').write_text('Name:\tsh\nNSpid:\t7\n')  # As with sudo
    assert CommandLogger._terminals_open_since() < time.time() - 1


@pytest.mark.parametrize('watch, platform', [
    ('echo; exec sleep 60', 'wl-clipboard'),  # KDE and sway
    ('exec sleep 60', 'wl-clipboard'),  # The same with nothing copied yet, before wl-clipboard 2.2
    ('echo "Watch mode requires a compositor that supports ..." >&2; exit 1', 'xclip'),  # GNOME
])
def test_wayland_copies_are_read_the_way_the_desktop_allows(monkeypatch, tmp_path, watch, platform):
    from agents.clipboard_watcher import ClipboardWatcher

    for name, script in (('wl-paste', watch), ('xclip', 'exit 1')):
        (tmp_path / name).write_text(f'#!/bin/sh\n{script}\n')
        (tmp_path / name).chmod(0o755)
    monkeypatch.setenv('PATH', f'{tmp_path}:{os.environ["PATH"]}')
    monkeypatch.setenv('DISPLAY', ':0')
    monkeypatch.setenv('WAYLAND_DISPLAY', 'wayland-0')
    watcher = ClipboardWatcher()
    watcher.stop()
    assert watcher.platform == platform


def test_a_copy_that_stays_on_a_wayland_clipboard_is_read_once(monkeypatch, tmp_path):
    from agents.clipboard_watcher import ClipboardWatcher

    (tmp_path / 'wl-paste').write_text(f"""#!/bin/sh
case "$*" in
--watch*) echo; while :; do if [ -e {tmp_path}/copied ]; then rm {tmp_path}/copied; echo; fi; sleep 0.02; done;;
--list-types) echo image/png;;
*) echo read >> {tmp_path}/reads; cat {tmp_path}/copy;;
esac
""")
    (tmp_path / 'wl-paste').chmod(0o755)
    (tmp_path / 'copy').write_text('first')
    monkeypatch.setenv('PATH', f'{tmp_path}:{os.environ["PATH"]}')
    monkeypatch.setenv('WAYLAND_DISPLAY', 'wayland-0')
    seen = []
    watcher = ClipboardWatcher(lambda copy: seen.append(copy['content']))
    try:
        for _ in range(3):
            watcher._check_clipboard()
        assert (seen, (tmp_path / 'reads').read_text()) == ([b'first'], 'read\n')
        (tmp_path / 'copy').write_text('second')
        (tmp_path / 'copied').touch()
        assert wait_for(lambda: watcher._check_clipboard() or seen == [b'first', b'second'])
        # Without the watch every check reads, so nothing is missed
        assert watcher.wl_watch
        watcher.wl_watch.kill()
        watcher.wl_watch.wait()
        (tmp_path / 'copy').write_text('third')
        assert wait_for(lambda: watcher._check_clipboard() or seen[2:] == [b'third'])
    finally:
        watcher.stop()


def test_a_program_that_hangs_on_wayland_does_not_hold_up_later_copies(monkeypatch, tmp_path):
    from agents.clipboard_watcher import ClipboardWatcher

    # Like the real one, it runs the command for one copy after the other. Here nobody ever finishes the first copy
    (tmp_path / 'wl-paste').write_text('#!/bin/bash\nshift; "$@" < <(exec sleep 5); echo next | "$@"; exec sleep 5\n')
    (tmp_path / 'timeout').write_text(f'#!/bin/sh\nshift; exec {shutil.which("timeout")} 0.3 "$@"\n')
    for name in ('wl-paste', 'timeout'):
        (tmp_path / name).chmod(0o755)
    monkeypatch.setenv('PATH', f'{tmp_path}:{os.environ["PATH"]}')
    monkeypatch.setenv('WAYLAND_DISPLAY', 'wayland-0')
    watcher = ClipboardWatcher()
    try:
        assert wait_for(lambda: watcher._copied_at([]) == b'1')
    finally:
        watcher.stop()


def test_a_wayland_copy_is_reported_before_its_program_has_answered(monkeypatch, tmp_path):
    from agents.clipboard_watcher import ClipboardWatcher

    (tmp_path / 'wl-paste').write_text('#!/bin/bash\nshift; "$@" < <(exec sleep 5)\n')
    (tmp_path / 'wl-paste').chmod(0o755)
    monkeypatch.setenv('PATH', f'{tmp_path}:{os.environ["PATH"]}')
    monkeypatch.setenv('WAYLAND_DISPLAY', 'wayland-0')
    began = time.monotonic()
    watcher = ClipboardWatcher()
    watcher.stop()
    assert watcher.platform == 'wl-clipboard' and time.monotonic() - began < 3


def test_an_excluded_window_counts_for_all_of_a_long_clipboard_check(app, orchestrator, monkeypatch):
    watcher = orchestrator.activity_watcher
    monkeypatch.setattr(orchestrator, '_process_text_event', lambda *args: pytest.fail('saved'))
    watcher._seen = [(time.monotonic() - 20, {'window_title': 'x - Private Browsing', 'application': 'Firefox'})]
    orchestrator.clipboard_watcher.previous_check = time.time() - 18
    orchestrator._on_clipboard_event({'type': 'text', 'content': 'copied there during the check'})


def test_a_password_stays_unsaved_when_its_manager_closes(monkeypatch):
    import subprocess
    from agents.clipboard_watcher import ClipboardWatcher

    copy = {}

    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, copy['formats' if 'TARGETS' in command else 'text'], '')

    saved = []
    watcher = ClipboardWatcher(on_change_callback=lambda data: saved.append(data['content']))
    watcher.platform = 'xclip'
    monkeypatch.setattr(subprocess, 'run', fake_run)
    # GNOME keeps the text when the program closes, but only the text; a clipboard manager can bring back any
    for text, formats in [('before', 'UTF8_STRING'), ('hunter2', 'UTF8_STRING\nx-kde-passwordManagerHint'),
                          ('hunter3', 'UTF8_STRING\nx-kde-passwordManagerHint'), ('', 'x-kde-passwordManagerHint'),
                          ('hunter3', 'UTF8_STRING'),
                          ('hunter2', 'UTF8_STRING'), ('after', 'UTF8_STRING'), ('hunter2', 'UTF8_STRING')]:
        copy.update(text=text, formats=formats)
        watcher._check_clipboard()
    assert saved == ['before', 'after']


@pytest.mark.parametrize('title', [
    'Bank — Mozilla Firefox Privater Modus', 'Banque — Navigation privée de Mozilla Firefox',
    'Banco — Mozilla Firefox Navegación privada', 'Банк — Приватный просмотр Mozilla Firefox',
    '銀行 — Mozilla Firefox プライベートブラウジング'])
def test_private_firefox_windows_are_known_in_other_languages(title):
    from agents.orchestrator import is_excluded

    assert is_excluded({'window_title': title, 'application': 'firefox'})
    assert not is_excluded({'window_title': 'Bank — Mozilla Firefox', 'application': 'firefox'})


def test_a_silent_window_extension_is_reported_once(monkeypatch, capsys):
    import subprocess
    from agents.activity_watcher import ActivityWatcher

    monkeypatch.setenv('XDG_SESSION_TYPE', 'wayland')
    monkeypatch.setenv('XDG_CURRENT_DESKTOP', 'ubuntu:GNOME')
    answer = {}
    monkeypatch.setattr(subprocess, 'run', lambda command, **kwargs: subprocess.CompletedProcess(command, *answer['now'], ''))
    watcher = ActivityWatcher()
    said = []
    for answer['now'] in [(0, "('[]',)\n"), (1, ''), (1, ''), (0, "('[]',)\n")]:  # Nothing in focus is no problem
        watcher._check_activity()
        said.append(capsys.readouterr().out)
    assert [bool(line) for line in said] == [False, True, False, True]
    assert 'does not answer' in said[1] and 'windows are tracked' in said[3]


@pytest.mark.parametrize('text', [
    'The yoga class starts on Monday', 'We import tea from Assam', 'First class tickets to Rome', 'class of 1998',
    'It has a function (see page 3)', 'The function of the liver', 'by def the best', 'Class Monday: bring a mat',
    'let me know if a = b', 'for people in need:', 'Select one from the menu', 'Update the page', 'Ann <ann@example.com>', 'I <3 tea',
    '<ann@example.com> wrote:', '<name of the author>',
    '<program> comes with no warranty', 'SELECT the best FROM', 'variables {a} and {b}'])
def test_plain_sentences_are_not_code(text):
    from agents.clipboard_watcher import ClipboardEventExtractor

    assert ClipboardEventExtractor.get_content_type(text) == 'text'


@pytest.mark.parametrize('text', [
    'def add(a, b):', '    async def read(self) -> str:', 'def name', 'x = 1\nclass Shop(Base):', 'public final class Main {',
    'export default class App extends Component {', 'class Main\n{', 'import numpy as np', 'import os, sys  # both',
    'import java.util.List;', 'import java.util.*;', 'from os import path', "import React, { useState } from 'react';",
    "import { a } from 'b'", 'import (\n  "fmt"\n)', '>>> import os', '+def add(a):', 'items.map(function (item) {',
    'function greet {', 'function* ids() {', 'import os\r\nimport sys\r\n', 'public partial class MainForm : Form\n{', 'class << self',
    'def ==(other)', 'def save # note', 'final def name: String', 'import pdb; pdb.set_trace()', 'class Main\r\n{', 'CREATE OR REPLACE FUNCTION add(a int)', '<?php echo 1;',
    'const a = await fetch("/api");', 'let {a, b} = props', 'SELECT id, name\nFROM users WHERE id = 3;', 'select * from users',
    'UPDATE users SET name = 1', '<div class="a">hello</div>', '<br/>', '<ul>\n  <li>tea</li>\n</ul>', '<!DOCTYPE html>', '.card {\n  color: red;\n}', 'for i in range(3):\n    print(i)',
    'fn main() {', 'pub fn add(a: i32)', 'func (s *Server) Run() error {', '#include <stdio.h>', '#!/bin/bash\nls', 'if (a > b) {'])
def test_code_is_seen_as_code(text):
    from agents.clipboard_watcher import ClipboardEventExtractor

    assert ClipboardEventExtractor.get_content_type(text) == 'code'


def test_big_texts_are_checked_for_code_quickly():
    import time
    from agents.clipboard_watcher import ClipboardEventExtractor

    began = time.monotonic()
    for part in ('function (', 'import a, ', '   ', '\n', 'class ', 'export ', 'import a from ', 'function ', 'a.b,', '<a ', 'SELECT ', 'let a',
                 'for a in ', 'a {'):
        ClipboardEventExtractor.is_code(part * (300_000 // len(part)))
        ClipboardEventExtractor.is_code('import ' + part * (300_000 // len(part)))
    assert time.monotonic() - began < 10


def test_checks_that_fail_do_not_make_a_copy_look_new(monkeypatch):
    """A program that hangs from the pause until after it must not get its copy from the pause saved"""
    import subprocess
    from agents.clipboard_watcher import ClipboardWatcher

    seen = []
    watcher = ClipboardWatcher(on_change_callback=lambda copy: seen.append(watcher.previous_check))
    watcher.platform = 'xclip'
    worked = watcher.this_check = time.time() - 30

    def hangs(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 2)

    monkeypatch.setattr(subprocess, 'run', hangs)
    for _ in range(3):
        watcher._check_clipboard()
    formats = iter(['a late answer', 'UTF8_STRING', 'UTF8_STRING', 'UTF8_STRING'])  # Two for each check
    monkeypatch.setattr(subprocess, 'run', lambda command, **kwargs: subprocess.CompletedProcess(
        command, 0, next(formats) if 'TARGETS' in command else 'copied in the pause', ''))
    watcher._check_clipboard()
    watcher._check_clipboard()
    assert seen == [worked]


def test_a_program_that_lists_its_formats_in_another_order_is_read(monkeypatch):
    import subprocess
    from agents.clipboard_watcher import ClipboardWatcher

    seen = []
    watcher = ClipboardWatcher(on_change_callback=seen.append)
    watcher.platform = 'xclip'
    formats = iter(['UTF8_STRING\nSTRING\n', 'STRING\nUTF8_STRING\n'])
    monkeypatch.setattr(subprocess, 'run', lambda command, **kwargs: subprocess.CompletedProcess(
        command, 0, next(formats) if 'TARGETS' in command else 'a copy', ''))
    watcher._check_clipboard()
    assert [copy['content'] for copy in seen] == ['a copy']


def test_a_new_copy_gets_its_embedding_without_waiting_for_ollama(app, orchestrator, monkeypatch):
    from extensions import db
    from models_extended import ClipboardEvent

    def embed(text):
        if text == 'scrubbed meanwhile':
            ClipboardEvent.query.filter_by(raw_content=text).update({'raw_content': SENSITIVE_PLACEHOLDER})
            db.session.commit()
        return [1.0, 0.0]

    monkeypatch.setattr(orchestrator.llm_processor, 'generate_embedding', embed)
    monkeypatch.setattr(orchestrator, '_analyse', lambda text: pytest.fail('waits for Ollama'))
    for text in ('a new copy', 'password=hunter2', 'scrubbed meanwhile'):
        orchestrator._process_text_event(text)
    orchestrator.embedding_queue.put(None)
    orchestrator._embedding_loop()

    with app.app_context():
        copies = ClipboardEvent.query.order_by(ClipboardEvent.id.desc()).limit(3).all()
        assert [copy.embedding for copy in copies] == [None, None, [1.0, 0.0]]
        for copy in copies:
            db.session.delete(copy)
        db.session.commit()


def test_a_copy_from_before_the_start_stays_out_when_its_program_hangs_at_the_start(monkeypatch):
    import subprocess
    from agents.clipboard_watcher import ClipboardWatcher

    seen = []
    watcher = ClipboardWatcher(on_change_callback=lambda copy: seen.append(copy['content']))
    watcher.platform = 'xclip'
    copy = [None]

    def xclip(command, **kwargs):
        if copy[0] is None:
            raise subprocess.TimeoutExpired(command, 2)
        return subprocess.CompletedProcess(command, 0, 'UTF8_STRING' if 'TARGETS' in command else copy[0], '')

    monkeypatch.setattr(subprocess, 'run', xclip)
    monkeypatch.setattr(watcher, '_watch_loop', lambda: None)
    watcher.start()
    for copy[0] in (None, 'copied in a pause', 'copied in a pause', 'a new copy'):
        watcher._check_clipboard()
    watcher.stop()
    assert seen == ['a new copy']


def test_a_picture_that_does_not_fit_on_the_disk_leaves_the_space_free(monkeypatch, tmp_path):
    import errno
    from agents import ocr_agent

    def full_disk(fd, mode):
        os.write(fd, b'half')
        os.close(fd)
        raise OSError(errno.ENOSPC, 'No space left on device')

    monkeypatch.setattr(ocr_agent, 'IMAGE_DIR', str(tmp_path))
    monkeypatch.setattr(ocr_agent.os, 'fdopen', full_disk)
    with pytest.raises(OSError):
        ocr_agent.OCRAgent._store_image(b'a big picture')
    assert [path.stat().st_size for path in tmp_path.glob('*.png')] == [0]


@pytest.mark.parametrize('checks_ago, unchecked, saved', [
    ([17, 12, 7, 2], 1, True), ([17, 12, 7, 2], 15, True),  # On time
    ([20, 15, 2], 18, False), ([20, 15], 18, False),  # Late in the time in question, or still not done
    ([40, 20, 15, 10, 5], 3, True), ([], 3, True)])  # Late long before, or no window tracking
def test_a_copy_is_left_out_when_its_window_may_have_gone_unseen(orchestrator, monkeypatch, checks_ago, unchecked, saved):
    done = []
    monkeypatch.setattr(orchestrator, '_process_text_event', lambda *args: done.append(args[0]))
    window = {'window_title': 'notes', 'application': 'editor'}
    orchestrator.activity_watcher._seen = [(time.monotonic() - ago, window) for ago in checks_ago]
    orchestrator.clipboard_watcher.previous_check = time.time() - unchecked
    orchestrator._on_clipboard_event({'type': 'text', 'content': 'a copy'})
    assert done == ['a copy'] * saved


def test_only_the_start_of_a_big_copy_goes_to_the_search_model():
    from types import SimpleNamespace
    import numpy
    from agents.llm_processor import LLMProcessor

    given = []
    processor = LLMProcessor()
    processor.embedding_model = SimpleNamespace(encode=lambda texts: given.extend(texts) or numpy.array([[1.0]]))
    assert processor.generate_embedding(' ' * 20_000 + 'start ' + 'x' * 1_000_000) == [1.0]
    assert given[0].startswith('start x') and len(given[0]) == 10_000


@pytest.mark.parametrize('downloaded, loads', [(256, [True]), (512, [True, False]), (None, [True, False])])
def test_a_downloaded_search_model_is_loaded_without_asking_the_network(monkeypatch, downloaded, loads):
    from types import SimpleNamespace
    import numpy
    from agents.llm_processor import LLMProcessor

    asked = []

    def load(name, local_files_only=False):
        asked.append(local_files_only)
        if local_files_only and not downloaded:
            raise OSError('not in the cache')
        return SimpleNamespace(encode=lambda texts: numpy.array([[1.0]]), max_seq_length=downloaded)

    monkeypatch.setitem(sys.modules, 'sentence_transformers', SimpleNamespace(SentenceTransformer=load))
    processor = LLMProcessor()
    assert processor.generate_embedding('a') == processor.generate_embedding('b') == [1.0]
    assert asked == loads


def test_a_private_key_pasted_into_a_bash_without_the_hook_is_not_saved(app, orchestrator):
    from models_extended import CommandEvent, db
    from scrub import scrub

    key = 'b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gt'
    kept = ['cat > key <<EOF', 'EOF', 'sha256sum -c ' + 'a1' * 32, '/home/me/Projects/2026/Something/Very/Long/That/Goes/On/run']
    logger = CommandLogger()
    for command in logger._parse_bash_history([kept[0], '-----BEGIN OPENSSH PRIVATE KEY-----', key, *kept[1:]]):
        orchestrator._on_command_event({**command, 'timestamp': datetime(2026, 1, 1)})
    with app.app_context():
        rows = CommandEvent.query.order_by(CommandEvent.id).all()
        assert [row.command for row in rows] == [kept[0], SENSITIVE_PLACEHOLDER, SENSITIVE_PLACEHOLDER, *kept[1:]]
        rows[0].command = key  # Saved before the filter knew it
        rows[1].working_directory = folder = '/home/me/Projects/2026/Something/Very/Long/That/Goes/On/And/On'
        db.session.commit()
        found = scrub(apply=True)['commands']
        assert found == [rows[0].id] and rows[0].command == SENSITIVE_PLACEHOLDER
        assert rows[1].working_directory == folder
        CommandEvent.query.delete()
        db.session.commit()


def test_commands_typed_with_a_space_are_left_out_without_the_hook_too():
    logger = CommandLogger()
    secret = ' mysql -u me hidden'
    bash = logger._parse_bash_history([secret, 'ls', '#1700000000', secret, '#1700000001', 'for i in 1; do', '  echo $i', 'done', '#1700000002'])
    zsh = logger._parse_zsh_history([secret, 'ls', f': 1700000000:0;{secret}', ': 1700000001:0;echo a\\', '  b'])
    assert [command['command'] for command in bash] == ['ls', 'for i in 1; do\n  echo $i\ndone']
    assert [command['command'] for command in zsh] == ['ls', 'echo a\n  b']


@pytest.mark.parametrize('text', [
    'password = input("Password: ")', 'password = getpass.getpass()', 'token = request.headers.get("Authorization")',
    'token = os.environ["GITHUB_TOKEN"]', 'api_key = os.getenv("OPENAI_API_KEY")', "const token = localStorage.getItem('token')",
    'const password = req.body.password', 'apiKey: process.env.API_KEY', 'password = data["password"]', 'token = generate_token(user)',
    'export API_KEY=$(pass show api)', 'password: ${{ secrets.DB_PASSWORD }}', 'password: str = Field(min_length=8)',
    "const token = localStorage.getItem('accessToken');", 'token := os.Getenv("API_TOKEN")', 'token = response.json()["access_token"]',
    'connect(user=user, password=os.environ["DB_PASSWORD"])', 'token = str(uuid.uuid4())\nprint(user)', 'PGPASSWORD=$(pass show db) psql -h db',
    'export API_KEY="$(pass show api)"', '{ apiKey: process.env.OPENAI, model }', 'password = data.get("password", "")', 'token = get_token()\n    if token is None:\n        return None',
])
def test_code_that_only_fetches_a_secret_is_kept(text):
    assert filter_sensitive_content(text) == text
    assert filter_sensitive_content(f'def login(user):\n    {text}\n\n    return user\n') != SENSITIVE_PLACEHOLDER


@pytest.mark.parametrize('text', [
    'password = os.getenv("X", "real-default")', 'password = os.getenv("DB_PASSWORD", "password")', 'token = os.getenv("API_TOKEN") or "hunter2"',
    'const token = process.env.API_KEY || "hunter2"', 'const token = process.env.API_KEY\n  || "hunter2"', 'token = os.getenv("API_TOKEN") \\\n  or "hunter2"',
    'password = getpass.getpass()  # hunter2', 'password = SecretStr("hunter2")', 'password = hash_password("correcthorse")',
    'password = Field(default="hunter2")', 'token = login(user, password="hunter2")', 'token = Token(abc123def456)', 'token = client("sk-' + 'a1B2' * 8 + '")',
    'password: hunter2(old)', 'password=hunter2[1]', 'password=abc(def', 'password=abc(d)ef', 'password=abc(d),ef', 'password = "input()"', 'password: "data[x]"',
    'token: MTk4NjIyNDgz.Cl2FMQ.ZnCjm1XVW7vRze4b', 'password=correct.horse.battery', 'password: www.example.com', 'password: blue.monkey',
    'API_KEY=$(echo hunter2)', 'API_KEY=$(base64 -d <<< aHVudGVyMg==)', 'API_KEY=$(curl -u me:hunter2 https://x)', 'API_KEY=$(pass show api)hunter2',
    'password: ${{ secrets.PW || \'hunter2\' }}', 'PASSWORD=$PW', 'PASSWORD=$(', 'PASSWORD=$(G4#t&x)', 'password = input("Password: ") + "hunter2"',
    'child.expect("Password: ")\nchild.sendline("hunter2")', 'if input("Password: ") == "hunter2": pass',
    'password = input("Password: ")\nadmin_password = "hunter2"', 'password = str(12345678)', 'connect(password=get_password()\n  if ask else "hunter2")', 'password = SecretStr("winter home password")',
])
def test_a_secret_beside_a_fetch_stays_hidden(text):
    assert filter_sensitive_content(text) == SENSITIVE_PLACEHOLDER


def test_random_logins_and_keys_are_hidden_and_harmless_ones_kept():
    pick = random.Random(52)
    letters = string.ascii_letters + string.digits

    def word(length, more=''):
        return ''.join(pick.choice(letters + more) for _ in range(length))

    for _ in range(300):
        password = word(12, '!@#%^*-_=+.,:?/&;|~')
        tool = pick.choice(['docker login -u me --password-stdin', 'gpg --passphrase-fd 0 -d a.gpg', 'sudo -S ls', 'chpasswd'])
        before = pick.choice(['', 'cd app && ', 'echo "Logging in"; ']) + pick.choice(['echo ', "printf '%s' "])
        for quoted in (f"'{password}$'", f'"{password}"'):
            assert filter_sensitive_content(f'{before}{quoted} | {tool}') == SENSITIVE_PLACEHOLDER, quoted
        for harmless in ('"$USER:$PW"', '"$PW"', '$PW', '"$(cat pw)"', '`cat pw`', '"$PW\\n"', '"${{ secrets.PW }}"', '$(cat $(ls pw))'):
            line = f'{before}{harmless} | {tool}'
            assert filter_sensitive_content(line) == line

        key = pick.choice(['ghp_', 'gho_', 'sk-proj-', 'glpat-', 'AKIA', 'npm_', 'hf_', 'sk_live_', 'xoxb-'])
        key += word(36).upper()[:16] if key == 'AKIA' else word(36) + '7'
        misread = key[:len(key) - 6] + ' ' + key[len(key) - 6:]  # Text recognition puts spaces into long words
        for text in (key, f'export X={key}', f'Your new key\n{misread}\nCopy it now'):
            assert filter_picture_text(text) == SENSITIVE_PLACEHOLDER, text
        assert filter_sensitive_content(f'deploy --token {word(12)}') == SENSITIVE_PLACEHOLDER


def test_random_copies_are_a_picture_or_text_never_the_wrong_one():
    from PIL import Image
    pick = random.Random(52)
    pictures, texts = ['image/png', 'image/jpeg', 'image/webp', 'image/bmp', 'image/tiff'], ['UTF8_STRING', 'STRING', 'text/plain']
    for _ in range(300):
        offered = pick.sample(pictures, pick.randint(0, 3)) + pick.sample(texts, pick.randint(0, 2)) + pick.sample(['TARGETS', 'image/gif', 'text/html'], 2)
        pick.shuffle(offered)
        target = image_target(offered)
        is_picture = bool(set(offered) & set(pictures)) and not set(offered) & set(texts)
        assert (target in offered) if is_picture else target is None, offered

    for mode, kind in [('RGB', 'JPEG'), ('L', 'JPEG'), ('CMYK', 'JPEG'), ('RGBA', 'WEBP'), ('RGB', 'BMP'), ('P', 'BMP'), ('1', 'TIFF'),
                       ('CMYK', 'TIFF'), ('LAB', 'TIFF'), ('F', 'TIFF'), ('RGBA', 'TIFF')]:
        size, copied = (pick.randint(1, 300), pick.randint(1, 300)), io.BytesIO()
        Image.new(mode, size).save(copied, kind)
        with Image.open(io.BytesIO(OCRAgent._as_png(copied.getvalue()))) as saved:
            assert (saved.format, saved.size) == ('PNG', size), (mode, kind)


def test_hook_leaves_out_a_hidden_command_whose_space_zsh_takes_away(hooked, tmp_path):
    run_shell(tmp_path, 'zsh', 'setopt HIST_REDUCE_BLANKS\n echo hidden\necho  shown\nexit\n')
    assert [c['command'] for c in hooked.read_new_commands()] == ['setopt HIST_REDUCE_BLANKS', 'echo shown']


@pytest.mark.parametrize('copied_before', [False, True])
def test_the_path_gnome_keeps_of_a_copied_picture_is_not_a_copy(monkeypatch, copied_before):
    from agents.clipboard_watcher import ClipboardWatcher

    viewer = {'image/png': b'\x89PNG', 'UTF8_STRING': 'file:///a.png', 'text/uri-list': 'file:///a.png'}
    offered = {}

    def fake_run(command, **kwargs):
        target = command[command.index('-t') + 1] if '-t' in command else 'UTF8_STRING'
        content = '\n'.join(offered) if target == 'TARGETS' else offered.get(target, '')
        return subprocess.CompletedProcess(command, 0 if content else 1, content, '')

    saved = []
    watcher = ClipboardWatcher(on_change_callback=lambda copy: saved.append(copy['content']))
    watcher.platform = 'xclip'
    monkeypatch.setattr(subprocess, 'run', fake_run)
    offered.update(viewer)
    if copied_before:
        watcher._skip_current_copy()  # As when capture starts
    watcher._check_clipboard()
    # The viewer is closed, something else is copied, then the path itself
    for text in ('file:///a.png', 'next', 'file:///a.png'):
        offered.clear()
        offered['UTF8_STRING'] = text
        watcher._check_clipboard()
    assert saved == ([] if copied_before else [b'\x89PNG']) + ['next', 'file:///a.png']


def test_zsh_opened_before_an_update_keeps_its_history_when_zshrc_is_loaded_again(hooked, tmp_path):
    shown = run_shell(tmp_path, 'zsh', 'unfunction __agl_typed\nsource ~/.zshrc\necho after\nfc -l -1\nexit\n')
    assert 'definition file not found' not in shown
    assert 'echo after' in [c['command'] for c in hooked.read_new_commands()]


def test_an_old_entry_kde_puts_back_is_not_a_copy(monkeypatch):
    from agents.clipboard_watcher import ClipboardWatcher

    put_back = 'application/x-kde-onlyReplaceEmpty'
    offered = {}

    def fake_run(command, **kwargs):
        target = command[command.index('-t') + 1] if '-t' in command else 'UTF8_STRING'
        content = '\n'.join(offered) if target == 'TARGETS' else offered.get(target, '')
        return subprocess.CompletedProcess(command, 0 if content else 1, content, '')

    saved = []
    watcher = ClipboardWatcher(on_change_callback=lambda copy: saved.append(copy['content']))
    watcher.platform = 'xclip'
    monkeypatch.setattr(subprocess, 'run', fake_run)
    for copy in ({'UTF8_STRING': 'from a pause', put_back: ''}, {'image/png': b'unknown', put_back: ''},
                 {'UTF8_STRING': 'text'}, {'image/png': b'screenshot of a tool that closed', put_back: ''},
                 {'image/png': b'picture'}, {'image/png': b'the same, packed anew', put_back: ''},
                 {'UTF8_STRING': 'text', put_back: ''}, {'UTF8_STRING': 'picked from the history'}):
        offered.clear()
        offered.update(copy)
        watcher._check_clipboard()
    assert saved == ['text', b'screenshot of a tool that closed', b'picture', 'picked from the history']


def test_a_password_marked_only_for_x_programs_is_skipped_on_wayland(monkeypatch):
    from agents.clipboard_watcher import ClipboardWatcher

    now = {'wayland': 'hunter2', 'x': 'hunter2'}

    def fake_run(command, **kwargs):
        if command[0] == 'wl-paste':
            out = 'text/plain\n' if '--list-types' in command else now['wayland']
        else:
            out = 'UTF8_STRING\nx-kde-passwordManagerHint\n' if 'TARGETS' in command else now['x'].encode()
        return subprocess.CompletedProcess(command, 0, out, '')

    saved = []
    watcher = ClipboardWatcher(on_change_callback=lambda copy: saved.append(copy['content']))
    watcher.platform = 'wl-clipboard'
    monkeypatch.setenv('DISPLAY', ':0')
    monkeypatch.setattr(shutil, 'which', lambda name: name)
    monkeypatch.setattr(subprocess, 'run', fake_run)
    watcher._check_clipboard()
    now['wayland'] = 'copied in a Wayland program since'
    watcher._check_clipboard()
    assert saved == ['copied in a Wayland program since']


@pytest.mark.parametrize('why', ['pause', 'excluded window'])
def test_a_copy_left_out_stays_out_when_a_clipboard_manager_puts_it_back(orchestrator, monkeypatch, tmp_path, why):
    from agents import orchestrator as orchestrator_module

    now = {'text': ''}
    monkeypatch.setattr(orchestrator_module, 'PAUSE_FILE', str(tmp_path / 'paused'))
    monkeypatch.setattr(orchestrator_module, 'EXCLUDE_WINDOWS', ['my bank'])
    monkeypatch.setattr(orchestrator.activity_watcher, 'recently_seen', lambda seconds: [])
    monkeypatch.setattr(orchestrator.activity_watcher, 'missed_some', lambda seconds: False)
    window = {'window_title': 'Notes', 'application': 'editor'}
    monkeypatch.setattr(orchestrator.activity_watcher, 'get_current', lambda: window)
    watcher = orchestrator.clipboard_watcher
    watcher.platform = 'xclip'
    monkeypatch.setattr(watcher, '_list_targets', lambda: ['UTF8_STRING'])
    monkeypatch.setattr(watcher, '_read_clipboard', lambda targets: {'type': 'text', 'content': now['text']})
    saved = []
    monkeypatch.setattr(orchestrator, '_process_text_event', lambda text, *rest: saved.append(text))

    def copy(text):
        now['text'] = text
        watcher._check_clipboard()

    copy('before')
    if why == 'pause':
        (tmp_path / 'paused').touch()
        copy('private')
        (tmp_path / 'paused').unlink()
    else:
        window['window_title'] = 'My Bank'
        copy('private')
        window['window_title'] = 'Notes'
    for text in ('between', 'private', 'after', 'before'):
        copy(text)
    assert saved == ['before', 'between', 'after', 'before']
