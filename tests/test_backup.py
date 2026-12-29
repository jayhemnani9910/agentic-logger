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
