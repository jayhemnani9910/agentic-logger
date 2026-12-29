"""
Command Logger Agent - Track shell commands executed
"""
import getpass
import glob
import os
import re
import threading
import time
from datetime import datetime, timezone
from typing import Optional, Dict, Any

BASH_TIMESTAMP = re.compile(r'#(\d+)')
ZSH_ENTRY = re.compile(r': (\d+):\d+;(.*)', re.DOTALL)
ZSH_TIME = re.compile(rb'^: \d+:\d+;')
ZSH_NOT_A_TIME = re.compile(rb'^\\(?=:)')  # Before a command that starts with a colon, in a history without times


# Where shell-hook.sh leaves commands with their exit code, folder and duration
HOOK_DIR = os.path.expanduser('~/.local/share/agentic_logger/shell')
HOOK_FIELDS = 6

# A shell whose history grows this long after its hook last ran has no hook any more
HOOK_EXPIRES_SECONDS = 24 * 3600

TAIL_BYTES = 1024

# About five minutes of checks, so a short database outage loses nothing
MAX_DELIVERY_TRIES = 60


def _unmetafy(data: bytes) -> bytes:
    """Undo zsh's history encoding: some bytes of non-ASCII text are saved as 0x83 and the byte xor 32"""
    return re.sub(rb'\x83(.)', lambda match: bytes([match.group(1)[0] ^ 32]), data, flags=re.DOTALL)


def _utc_from_epoch(seconds: str | float) -> datetime:
    """Naive UTC datetime, like datetime.utcnow(), from a history timestamp; now if it is out of range"""
    try:
        return datetime.fromtimestamp(int(seconds), timezone.utc).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        return datetime.utcnow()


def _started() -> str:
    """When this process started, as in /proc: tells it from a later one with the same id. Empty without /proc"""
    try:
        with open('/proc/self/stat') as stat:
            return stat.read().rpartition(')')[2].split()[19]
    except OSError:
        return ''


class CommandLogger:
    """Log shell commands executed"""

    def __init__(self):
        """Initialize command logger"""
        self.bash_history_file = os.path.expanduser('~/.bash_history')
        self.zsh_history_file = os.path.expanduser('~/.zsh_history')
        # Where zsh's own first-run questions put it
        self.zsh_wizard_history_file = os.path.expanduser('~/.histfile')
        self.hook_dir = HOOK_DIR
        self.positions: Dict[str, int] = {}
        # The bytes just before each position, to find the place again when the shell rewrites its file
        self.tails: Dict[str, bytes] = {}
        # When the history was read last
        self.read_at = time.time()
        # Read from history but not saved yet
        self.pending: list[Dict[str, Any]] = []
        self.active_history = None
        self.user = getpass.getuser()
        self.thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

    def _history_files(self) -> list[tuple[str, Any]]:
        """Existing history files with the parser for each"""
        return [(path, parse) for path, parse in ((self.bash_history_file, self._parse_bash_history),
                                                  (self.zsh_history_file, self._parse_zsh_history),
                                                  (self.zsh_wizard_history_file, self._parse_zsh_history))
                if os.path.exists(path)]

    def _get_active_shell_history(self) -> Optional[str]:
        """The most recently written shell history file"""
        files = [path for path, _ in self._history_files()]
        return max(files, key=os.path.getmtime) if files else None

    def _read_new_lines(self, path: str) -> list[str]:
        """Complete lines added to a history file since the last read"""
        position = self.positions.get(path, 0)
        tail = self.tails.get(path, b'')
        with open(path, 'rb') as f:
            f.seek(max(0, position - len(tail)))
            data = f.read()
            if data.startswith(tail):
                data = data[len(tail):]
            else:
                # The shell dropped old lines to keep the file at its size limit, so everything moved
                f.seek(0)
                data = f.read()
                if not data:
                    # Emptied, or about to be written again: start over, but still skip what was read before
                    self.positions[path] = 0
                    return []
                find_place = self._find_place if path == self.bash_history_file else self._find_zsh_place
                found = find_place(data, tail)
                # Lines that cannot be told apart from old ones are skipped, except in a file that was emptied
                position = found if found is not None else len(data) if position else 0
                tail, data = data[:position], data[position:]

        # A line still being written is left for the next read
        end = data.rfind(b'\n') + 1
        self.positions[path] = position + end
        self.tails[path] = (tail + data[:end])[-TAIL_BYTES:]
        return self._decode(path, data[:end])

    @staticmethod
    def _find_place(data: bytes, tail: bytes) -> Optional[int]:
        """Where the lines after tail start in a rewritten history file"""
        found = data.rfind(tail)
        if found >= 0:
            return found + len(tail)

        # The last line alone is enough when lines before it were removed as duplicates
        *_, line_before, last_line = [b''] + [b'\n' + line + b'\n' for line in tail.rstrip(b'\n').split(b'\n')]
        found = data.rfind(last_line)
        if found < 0:
            return None
        # That may be a later run of the same command: then new lines sit between it and the line before
        before = data.rfind(line_before) + len(line_before) if line_before and line_before in data else None
        return before if before is not None and before <= found else found + len(last_line)

    @classmethod
    def _find_zsh_place(cls, data: bytes, tail: bytes) -> Optional[int]:
        """The same for zsh, which writes its whole history anew at an exit, often without duplicates"""
        found = data.rfind(tail)
        if found >= 0:
            return found + len(tail)

        lines = data.split(b'\n')[:-1]
        old = (tail.split(b'\n', 1)[-1] or tail).split(b'\n')[:-1]  # The first may be cut
        # Lines before it were removed, as duplicates or to keep the size: go by the times that are still there
        place = cls._after_old_lines(lines, old, {line for line in old if ZSH_TIME.match(line)})
        if place is None:
            # Without EXTENDED_HISTORY the times are dropped
            plain, old = ([ZSH_NOT_A_TIME.sub(b'', ZSH_TIME.sub(b'', line)) for line in some] for some in (lines, old))
            whole = b'\n'.join([b'', *plain, b''])
            found = whole.rfind(b'\n'.join([b'', *old, b'']))
            if found >= 0:
                place = whole.count(b'\n', 0, found) + len(old)
            else:
                known = set(old) - cls._continued(old)
                # When most are gone, the user deleted them, and the rest may be older runs of the same commands
                if 2 * len(known.intersection(plain)) >= len(known):
                    place = cls._after_old_lines(plain, old, known)
        return None if place is None else sum(len(line) + 1 for line in lines[:place])

    @staticmethod
    def _continued(lines: list[bytes]) -> set[bytes]:
        """Lines inside a command of several lines; a done or fi is in many of them, so it tells nothing"""
        return {line for before, line in zip(lines, lines[1:]) if before.endswith(b'\\')}

    @staticmethod
    def _after_old_lines(lines: list[bytes], old: list[bytes], known: set[bytes]) -> Optional[int]:
        """The first new line: the one after the oldest known line and the old ones that follow it"""
        # A command typed again moved to the end, so the others tell where the old ones end
        last = {line: number for number, line in enumerate(lines) if line in known}
        if not last:
            return None
        place = min(last.values())
        while place < len(lines) and lines[place] in old:
            place += 1
        # Not into the middle of a command of several lines
        while place and lines[place - 1].endswith(b'\\'):
            place -= 1
        return place

    def _start_at_end(self, path: str):
        with open(path, 'rb') as f:
            self.positions[path] = f.seek(0, os.SEEK_END)
            f.seek(max(0, self.positions[path] - TAIL_BYTES))
            self.tails[path] = f.read()

    def _decode(self, path: str, data: bytes) -> list[str]:
        """Lines of raw history; NUL is dropped because PostgreSQL text cannot hold it"""
        if path != self.bash_history_file:
            data = _unmetafy(data)
        return data.decode('utf-8', errors='ignore').replace('\x00', '').rstrip('\n').split('\n')

    def _hook_covers(self, shell: str, path: str) -> bool:
        """Whether shell-hook.sh already reports this shell's commands, so its history would save them twice"""
        try:
            return os.path.getmtime(path) - os.path.getmtime(
                os.path.join(self.hook_dir, f'{shell}.hook')) < HOOK_EXPIRES_SECONDS
        except OSError:
            return False

    def _read_hooked_commands(self) -> list[Dict[str, Any]]:
        """Take the commands shell-hook.sh wrote since the last read"""
        taken = []
        for path in glob.glob(os.path.join(glob.escape(self.hook_dir), '*.commands')):
            # A name of its own, so it never replaces one a stopped run left behind
            taken.append(f'{path}.{time.time_ns()}.taken')
            os.replace(path, taken[-1])
        if taken:
            time.sleep(0.05)  # A shell that opened its file just before the rename is still writing to it

        commands = []
        # Also files left by a run that stopped between taking and reading them
        for path in glob.glob(os.path.join(glob.escape(self.hook_dir), '*.taken')):
            with open(path, 'rb') as f:
                fields = f.read().decode('utf-8', errors='replace').split('\0')[:-1]
            for i in range(0, len(fields) - HOOK_FIELDS + 1, HOOK_FIELDS):
                shell, start, duration, exit_code, cwd, command = fields[i:i + HOOK_FIELDS]
                if not command.strip():
                    continue
                try:
                    commands.append({
                        'command': command.strip(),
                        'shell': shell,
                        'timestamp': _utc_from_epoch(start[:-3]),
                        # Below zero when the clock was set back meanwhile
                        'duration': int(duration) if int(duration) >= 0 else None,
                        'exit_code': int(exit_code) if exit_code else None,
                        'cwd': cwd[:500],
                    })
                except (ValueError, OverflowError, OSError):
                    print('Skipped a damaged record from shell-hook.sh')
            os.remove(path)
        return sorted(commands, key=lambda command: command['timestamp'])

    def _parse_bash_history(self, lines: list[str]) -> list[Dict[str, Any]]:
        """Parse bash history lines, with '#<epoch>' lines when HISTTIMEFORMAT is set"""
        # As bash does: with timestamps, every line up to the next one is part of the same command
        entries: list[tuple[Optional[datetime], list[str]]] = []
        for line in lines:
            match = BASH_TIMESTAMP.fullmatch(line.strip())
            if match:
                entries.append((_utc_from_epoch(match.group(1)), []))
            elif entries and entries[-1][0]:
                entries[-1][1].append(line)
            else:
                entries.append((None, [line]))

        return [{'command': command, 'shell': 'bash', 'timestamp': timestamp}
                for timestamp, command_lines in entries if (command := '\n'.join(command_lines).strip())]

    def _parse_zsh_history(self, lines: list[str]) -> list[Dict[str, Any]]:
        """Parse zsh history lines (extended format, multi-line commands end lines with a backslash)"""
        entries = []
        for line in lines:
            if entries and entries[-1].endswith('\\'):
                entries[-1] = entries[-1][:-1] + '\n' + line
            else:
                entries.append(line)

        commands = []
        for entry in entries:
            if not entry.strip():
                continue

            match = ZSH_ENTRY.match(entry)
            if match:
                command, timestamp = match.group(2), _utc_from_epoch(match.group(1))
            else:
                command, timestamp = entry.removeprefix('\\') if entry.startswith('\\:') else entry, None

            if command.strip():
                commands.append({
                    'command': command.strip(),
                    'shell': 'zsh',
                    'timestamp': timestamp
                })

        return commands

    def read_new_commands(self) -> list[Dict[str, Any]]:
        """Commands added to any history file since the last read, oldest first per file"""
        commands = []
        try:
            commands.extend(self._read_hooked_commands())
        except (OSError, ValueError) as e:
            print(f"Error reading commands from shell-hook.sh: {e}")
        for command in commands:
            command['user'] = self.user
        return commands + self._read_history()

    def _read_history(self) -> list[Dict[str, Any]]:
        """The part of read_new_commands that comes from the history files"""
        commands = []
        last_read, self.read_at = self.read_at, time.time()
        for path, parse in self._history_files():
            try:
                lines = self._read_new_lines(path)
                shell = 'bash' if path == self.bash_history_file else 'zsh'
                if lines and not self._hook_covers(shell, path):
                    written = os.path.getmtime(path)
                    for command in parse(lines):
                        if command['timestamp'] is None:
                            # It ran somewhere between the last read and the last change of the file
                            command.update(timestamp=_utc_from_epoch(written), since=last_read)
                        commands.append(command)
            except OSError as e:
                print(f"Error reading command history {path}: {e}")
        for command in commands:
            command['user'] = self.user
        self.active_history = self._get_active_shell_history()
        return commands

    def get_recent_commands(self, limit: int = 100) -> list[Dict[str, Any]]:
        """The last commands in the most recently written history file, newest first"""
        history_file = self._get_active_shell_history()
        if not history_file:
            return []

        parse = dict(self._history_files())[history_file]
        with open(history_file, 'rb') as f:
            start = max(0, os.path.getsize(history_file) - 10000)  # Last ~10KB
            f.seek(start)
            lines = self._decode(history_file, f.read())

        # Starting mid-file, the first line may be cut
        commands = parse(lines[1:] if start else lines)
        return list(reversed(commands))[:limit]

    def _deliver_pending(self, on_command_callback):
        """Hand pending commands over in order; one that fails stays first in line for the next check"""
        while self.pending:
            command = self.pending[0]
            try:
                if on_command_callback:
                    on_command_callback(command)
            except Exception as e:
                command['failures'] = command.get('failures', 0) + 1
                if command['failures'] < MAX_DELIVERY_TRIES:
                    print(f"Saving a command failed, will retry: {e}")
                    return
                print(f"Dropping a command after {MAX_DELIVERY_TRIES} failed saves: {e}")
            self.pending.pop(0)

    def monitor_commands(self, on_command_callback=None, check_interval: int = 5):
        """Log every command written to the history after this call"""
        self._stop_event.clear()
        # The hook writes only while this file exists
        os.makedirs(self.hook_dir, mode=0o700, exist_ok=True)
        os.chmod(self.hook_dir, 0o700)
        with open(os.path.join(self.hook_dir, 'on'), 'w') as on:
            on.write(f'{os.getpid()} {_started()}\n')
        self.read_at = time.time()
        for path, _ in self._history_files():
            self._start_at_end(path)
        self.active_history = self._get_active_shell_history()

        def monitor_loop():
            stopping = False
            while not stopping:
                stopping = self._stop_event.wait(check_interval)
                try:
                    # The next start begins at the end of the history, but reads what the hook left
                    self.pending.extend(self._read_history() if stopping else self.read_new_commands())
                    self._deliver_pending(on_command_callback)
                except Exception as e:
                    print(f"Error in command monitor: {e}")

        self.thread = threading.Thread(target=monitor_loop, daemon=True)
        self.thread.start()

    def stop(self):
        """Stop monitoring commands"""
        self._stop_event.set()
        if os.path.exists(on := os.path.join(self.hook_dir, 'on')):
            os.remove(on)
        # Commands taken from the hook's file are nowhere else until they are saved
        if self.thread:
            self.thread.join(timeout=10)
            if self.thread.is_alive():
                print(f"   Stopped before {len(self.pending)} commands were saved")


if __name__ == '__main__':
    # Test command logger
    logger = CommandLogger()

    print("📝 Recent Commands:")
    recent = logger.get_recent_commands(limit=10)
    for cmd in recent:
        print(f"  {cmd['timestamp']}: {cmd['command']}")
