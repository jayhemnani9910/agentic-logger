import json
import os
import shutil
import subprocess
import tarfile

import pytest

ROOT = os.path.join(os.path.dirname(__file__), '..')
IMAGE = 'a1' * 32 + '.png'


@pytest.fixture
def backup(tmp_path):
    """backup.sh on made-up images, with a stand-in for docker and for tar's exit code"""
    for script in ('backup.sh', 'sudo-user.sh'):
        shutil.copy(os.path.join(ROOT, script), tmp_path)
    (tmp_path / 'pics').mkdir()
    (tmp_path / 'pics' / IMAGE).write_bytes(b'png')
    (tmp_path / 'pics' / 'holiday.png').write_bytes(b'not from capture')
    (tmp_path / 'bin').mkdir()

    def run(tar_code, *args, **env):
        for path, body in (('image-folder.sh', f'echo "{tmp_path}/pics"'), ('bin/docker', 'echo dump'),
                           ('bin/tar', f'{shutil.which("tar")} "$@"; exit {tar_code}')):
            (tmp_path / path).write_text(f'#!/bin/bash\n{body}\n')
            (tmp_path / path).chmod(0o755)
        return subprocess.run(['bash', 'backup.sh', *(args or ['saved.tar.gz'])], cwd=tmp_path, input='yes\n',
                              capture_output=True, text=True,
                              env={**os.environ, 'TMPDIR': str(tmp_path), 'PATH': f"{tmp_path}/bin:{os.environ['PATH']}", **env})
    return run


def test_backup_is_fine_when_an_image_arrives_meanwhile(backup, tmp_path):
    done = backup(1)  # What tar answers when the folder changed while it was read
    assert done.returncode == 0 and 'Saved to' in done.stdout
    with tarfile.open(tmp_path / 'saved.tar.gz') as saved:
        assert set(saved.getnames()) == {'history.dump', f'images/{IMAGE}'}


def test_failed_backup_leaves_no_file(backup, tmp_path):
    assert backup(2).returncode != 0
    assert not list(tmp_path.glob('saved.tar.gz*'))


def test_restore_leaves_other_pictures_alone(backup, tmp_path):
    # Backups made before this was fixed hold the other pictures too
    (tmp_path / 'images').mkdir()
    for name in (IMAGE, 'holiday.png'):
        (tmp_path / 'images' / name).write_bytes(b'from the backup')
    (tmp_path / 'history.dump').write_text('dump')
    with tarfile.open(tmp_path / 'older.tar.gz', 'w:gz') as older:
        older.add(tmp_path / 'history.dump', 'history.dump')
        older.add(tmp_path / 'images', 'images')
    assert backup(0, 'restore', 'older.tar.gz').returncode == 0
    assert (tmp_path / 'pics' / IMAGE).read_bytes() == b'from the backup'
    assert (tmp_path / 'pics' / 'holiday.png').read_bytes() == b'not from capture'


@pytest.mark.parametrize('url, saved', [
    ('postgresql://me:p@db.example:5432/history', False),
    ('postgresql://postgres:postgres@localhost:5432/other', False),
    ('postgresql://postgres:p%40@localhost:5432/agentic_logger', True),
    ('postgresql://postgres:postgres@127.0.0.1/agentic_logger', True),
    ('postgresql://postgres:postgres@localhost:5433/agentic_logger', False),
    ('postgresql://postgres:postgres@localhost:5432/agentic_logger?sslmode=disable', True),
    ('postgresql://postgres@localhost:5432/agentic_logger?host=archive-db', False),
    ('postgresql://postgres@localhost/agentic_logger?sslmode=disable&port=5433', False),
    ('', True),
])
def test_backup_refuses_when_capture_writes_elsewhere(backup, tmp_path, url, saved):
    done = backup(0, POSTGRES_URL=url)
    assert (done.returncode == 0) is saved and (tmp_path / 'saved.tar.gz').exists() is saved
    if not saved:
        assert 'POSTGRES_URL' in done.stdout and url not in done.stdout
    (tmp_path / '.env').write_text(f'# made up\r\nPOSTGRES_URL="{url}"  # mine\r\n', newline='')
    assert (backup(0, 'again.tar.gz').returncode == 0) is saved
    (tmp_path / '.env').write_text(f'export POSTGRES_URL={url}\n')
    assert (backup(0, 'exported.tar.gz').returncode == 0) is saved


def test_backup_and_restore_follow_a_link_to_the_images(backup, tmp_path):
    (tmp_path / 'pics').rename(tmp_path / 'other-drive')
    (tmp_path / 'pics').symlink_to('other-drive')
    assert backup(0).returncode == 0
    with tarfile.open(tmp_path / 'saved.tar.gz') as saved:
        assert set(saved.getnames()) == {'history.dump', f'images/{IMAGE}'}
    later = tmp_path / 'other-drive' / ('b2' * 32 + '.png')
    later.write_bytes(b'copied after the backup')
    assert backup(0, 'restore', 'saved.tar.gz').returncode == 0
    assert not later.exists() and (tmp_path / 'pics' / IMAGE).exists()


@pytest.mark.parametrize('folder', [
    '/home/me/shots', "/it's: mine #1", '/home/$me', '/a "b" \\ c', '/R&D <x>', '/home/me/📷',
    '/media/me/Seagate Backup Plus Drive/Pictures and Screenshots/Agentic Logger/Clipboard images and more'])
def test_image_folder_reads_names_as_compose_shows_them(tmp_path, folder):
    shutil.copy(os.path.join(ROOT, 'image-folder.sh'), tmp_path)
    volumes = [{'type': 'bind', 'source': source.replace('$', '$$'), 'target': target}
               for source, target in (('/other', '/app'), (folder, '/images'), ('/last', '/logs'))]
    shown = json.dumps({'services': {'backend': {'volumes': volumes}}}, indent=2, ensure_ascii=False)
    for char, code in ('&', '\\u0026'), ('<', '\\u003c'), ('>', '\\u003e'):  # As Go writes JSON
        shown = shown.replace(char, code)
    (tmp_path / 'shown').write_text(shown)
    (tmp_path / 'docker').write_text(f'#!/bin/sh\ncat {tmp_path}/shown\n')
    (tmp_path / 'docker').chmod(0o755)
    done = subprocess.run(['bash', 'image-folder.sh'], cwd=tmp_path, capture_output=True, text=True,
                          env={**os.environ, 'PATH': f"{tmp_path}:{os.environ['PATH']}"})
    assert done.stdout == f'{folder}\n'


@pytest.mark.skipif(not shutil.which('systemd-analyze'), reason='systemd is not installed')
def test_autostart_works_from_a_folder_with_an_odd_name(tmp_path):
    repo = tmp_path / '100%h $x "q" \\ it\'s'
    repo.mkdir()
    shutil.copy(os.path.join(ROOT, 'capture.sh'), repo)
    (tmp_path / 'systemctl').write_text('#!/bin/sh\n')
    (tmp_path / 'systemctl').chmod(0o755)
    subprocess.run(['bash', 'capture.sh', 'autostart', 'on'], cwd=repo, check=True, capture_output=True,
                   env={**os.environ, 'PATH': f"{tmp_path}:{os.environ['PATH']}", 'XDG_CONFIG_HOME': str(tmp_path / 'config')})
    service = tmp_path / 'config/systemd/user/agentic-logger.service'
    checked = subprocess.run(['systemd-analyze', 'verify', '--user', str(service)], capture_output=True, text=True)
    assert 'agentic-logger.service' not in checked.stderr


def test_two_backups_to_one_name_do_not_mix(backup, tmp_path):
    # The other one ends while this one packs its file
    other = tmp_path / 'saved.tar.gz'
    done = backup(f'$(echo other > {other}; echo 0)', 'saved.tar.gz')
    assert done.returncode == 1 and 'Another backup' in done.stdout
    assert other.read_text() == 'other\n' and not list(tmp_path.glob('*.part'))


@pytest.mark.skipif(os.geteuid() == 0, reason='root can read everything')
def test_backup_fails_when_an_image_cannot_be_read(backup, tmp_path):
    (tmp_path / 'pics' / IMAGE).chmod(0)
    done = backup(0)
    assert done.returncode == 1 and 'cannot be read' in done.stdout and not list(tmp_path.glob('saved*'))
