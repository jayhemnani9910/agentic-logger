"""
Command Logger Agent - Track shell commands executed
"""
import os
import re
import threading
from datetime import datetime, timezone
from typing import Optional, Dict, Any

BASH_TIMESTAMP = re.compile(r'#(\d+)')
ZSH_ENTRY = re.compile(r': (\d+):\d+;(.*)', re.DOTALL)


# About five minutes of checks, so a short database outage loses nothing
MAX_DELIVERY_TRIES = 60


def _utc_from_epoch(seconds: str) -> datetime:
    """Naive UTC datetime, like datetime.utcnow(), from a history timestamp; now if it is out of range"""
    try:
        return datetime.fromtimestamp(int(seconds), timezone.utc).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        return datetime.utcnow()


class CommandLogger:
    """Log shell commands executed"""

    def __init__(self):
        """Initialize command logger"""
        self.bash_history_file = os.path.expanduser('~/.bash_history')
        self.zsh_history_file = os.path.expanduser('~/.zsh_history')
        self.positions: Dict[str, int] = {}
        # Read from history but not saved yet
        self.pending: list[Dict[str, Any]] = []
        self.active_history = None
        self._stop_event = threading.Event()

    def _history_files(self) -> list[tuple[str, Any]]:
        """Existing history files with the parser for each"""
        return [(path, parse) for path, parse in ((self.bash_history_file, self._parse_bash_history),
                                                  (self.zsh_history_file, self._parse_zsh_history))
                if os.path.exists(path)]

    def _get_active_shell_history(self) -> Optional[str]:
        """The most recently written shell history file"""
        files = [path for path, _ in self._history_files()]
        return max(files, key=os.path.getmtime) if files else None

    def _read_new_lines(self, path: str) -> list[str]:
        """Complete lines added to a history file since the last read"""
        size = os.path.getsize(path)
        position = self.positions.get(path, 0)
        if position > size:
            # File was trimmed: carry on from its end
            self.positions[path] = size
            return []

        with open(path, 'rb') as f:
            f.seek(position)
            data = f.read()

        # A line still being written is left for the next read
        end = data.rfind(b'\n') + 1
        self.positions[path] = position + end
        return data[:end].decode('utf-8', errors='ignore').splitlines()

    def _parse_bash_history(self, lines: list[str]) -> list[Dict[str, Any]]:
        """Parse bash history lines, with '#<epoch>' lines when HISTTIMEFORMAT is set"""
        commands = []
        timestamp = None
        for line in lines:
            if not line.strip():
                continue
            match = BASH_TIMESTAMP.fullmatch(line.strip())
            if match:
                timestamp = _utc_from_epoch(match.group(1))
                continue
            commands.append({
                'command': line.strip(),
                'shell': 'bash',
                'timestamp': timestamp or datetime.utcnow()
            })
            timestamp = None
        return commands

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
                command, timestamp = entry, datetime.utcnow()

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
        for path, parse in self._history_files():
            try:
                commands.extend(parse(self._read_new_lines(path)))
            except OSError as e:
                print(f"Error reading command history {path}: {e}")
        self.active_history = self._get_active_shell_history()
        return commands

    def get_recent_commands(self, limit: int = 100) -> list[Dict[str, Any]]:
        """The last commands in the most recently written history file, newest first"""
        history_file = self._get_active_shell_history()
        if not history_file:
            return []

        parse = dict(self._history_files())[history_file]
        with open(history_file, 'r', encoding='utf-8', errors='ignore') as f:
            start = max(0, os.path.getsize(history_file) - 10000)  # Last ~10KB
            f.seek(start)
            lines = f.read().splitlines()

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
        self.positions = {path: os.path.getsize(path) for path, _ in self._history_files()}
        self.active_history = self._get_active_shell_history()

        def monitor_loop():
            while not self._stop_event.wait(check_interval):
                try:
                    self.pending.extend(self.read_new_commands())
                    self._deliver_pending(on_command_callback)
                except Exception as e:
                    print(f"Error in command monitor: {e}")

        thread = threading.Thread(target=monitor_loop, daemon=True)
        thread.start()
        return thread

    def stop(self):
        """Stop monitoring commands"""
        self._stop_event.set()


if __name__ == '__main__':
    # Test command logger
    logger = CommandLogger()

    print("📝 Recent Commands:")
    recent = logger.get_recent_commands(limit=10)
    for cmd in recent:
        print(f"  {cmd['timestamp']}: {cmd['command']}")
