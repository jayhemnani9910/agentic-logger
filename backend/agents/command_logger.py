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

BASH_TIMESTAMP = re.compile(r'#(\d{9,})')  # Not a typed #4521
ZSH_ENTRY = re.compile(r': (\d+):\d+;(.*)', re.DOTALL)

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
        # The bytes just before each position, to see whether the shell wrote its file anew
        self.tails: Dict[str, bytes] = {}
        # The earliest a command that is written next can have run: when the oldest terminal was opened
        self.open_since = self._terminals_open_since()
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
            if not data.startswith(tail):
                f.seek(0)
                data = f.read()
                if not data:
                    # About to be written again; when still empty at the next read, the user cleared it: start over
                    self.tails[path] = tail if position else b''
                    self.positions[path] = 0
                    return []
                # The same end is still there when only the oldest lines were dropped, to keep the file at its size limit.
                # Else nothing is taken: old commands, and some from a pause, look like new ones, and may have new times
                found = data.rfind(tail)
                position = found + len(tail) if found >= 0 else len(data)
                tail, data = data[:position], data[position:]
            else:
                data = data[len(tail):]

        # A line still being written is left for the next read
        end = data.rfind(b'\n') + 1
        self.positions[path] = position + end
        self.tails[path] = (tail + data[:end])[-TAIL_BYTES:]
        return self._decode(path, data[:end])

    @staticmethod
    def _terminals_open_since() -> float:
        """When the oldest terminal that is open with bash or zsh was opened; now if there is none"""
        now = time.time()
        if not os.path.exists('/proc/self/stat'):
            return 0.0  # Not known
        oldest = now
        for path in glob.glob('/proc/[0-9]*'):
            try:
                with open(f'{path}/stat') as f:
                    name, _, fields = f.read().partition('(')[2].rpartition(')')
                if name != 'sh' and not name.endswith(('bash', 'zsh')):  # Also rbash; sh is bash on Fedora and Arch
                    continue
                terminal, foreground, started = (int(fields.split()[n]) for n in (4, 5, 19))
                # A shell in a container of another user, with a process number of its own there, has its own history
                if os.stat(path).st_uid != os.getuid():
                    with open(f'{path}/status') as f:
                        if re.search(r'^NSpid:\s+\d+\s+\d', f.read(), re.MULTILINE):
                            continue
                # Nothing can be typed in a terminal while capture runs in it, unless in the background
                if terminal and foreground != os.getpgrp():
                    running = time.clock_gettime(time.CLOCK_BOOTTIME) - started / os.sysconf('SC_CLK_TCK')
                    oldest = min(oldest, now - running)
            except (OSError, ValueError):
                continue  # It ended meanwhile
        return oldest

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
                for timestamp, command_lines in entries
                # Typed with a space in front to keep it out of the history, whatever the shell is set to
                if not ''.join(command_lines[:1]).startswith(' ')
                if (command := '\n'.join(command_lines).strip())]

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

            if command.strip() and not command.startswith(' '):  # As in bash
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
        open_before, self.open_since = self.open_since, self._terminals_open_since()
        for path, parse in self._history_files():
            try:
                lines = self._read_new_lines(path)
                shell = 'bash' if path == self.bash_history_file else 'zsh'
                if lines and not self._hook_covers(shell, path):
                    written = os.path.getmtime(path)
                    for command in parse(lines):
                        # Lines from a bash that writes no times look like more lines of the command before
                        if command['timestamp'] is None or shell == 'bash' and '\n' in command['command']:
                            # It ran before the last change of the file, but many shells write only when they exit
                            command.update(timestamp=command['timestamp'] or _utc_from_epoch(written),
                                           since=open_before, until=written)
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
        self.open_since = self._terminals_open_since()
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
