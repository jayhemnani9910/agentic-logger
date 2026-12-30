"""
Clipboard Watcher Agent
Monitors clipboard for copy/paste events with event-driven architecture
"""
import importlib.util
import json
import os
import re
import select
import shutil
import sys
import threading
import time
from datetime import datetime
import subprocess
import hashlib
from typing import Optional, Dict, Any
import logging

logger = logging.getLogger(__name__)

# A copy that offers any of these is treated as text, even if it also has an image
TEXT_TARGETS = ('UTF8_STRING', 'STRING', 'TEXT', 'text/plain', 'text/plain;charset=utf-8')

# As offered, the best first; saved as PNG
IMAGE_TARGETS = ('image/png', 'image/jpeg', 'image/webp', 'image/bmp', 'image/tiff')

# --no-newline, or wl-paste adds one that was never copied
READ_TEXT = {
    'xclip': ['xclip', '-selection', 'clipboard', '-o'],
    'wl-clipboard': ['wl-paste', '--no-newline'],
}

# A copy whose save keeps failing is given up on after this many checks, about a minute
MAX_SAVE_TRIES = 60

# KeePassXC, Bitwarden and others add this to copies of passwords so clipboard history skips them
PASSWORD_HINT = 'x-kde-passwordManagerHint'

# KDE's clipboard history adds this when it puts its last entry back, once the program that held the copy is closed
PUT_BACK = 'application/x-kde-onlyReplaceEmpty'


def image_target(targets: list) -> Optional[str]:
    """The format to read a copied picture in, None when the copy is not a picture"""
    # Office programs offer a picture of copied text too. An image viewer offers the path of its file as text
    if any(target in targets for target in TEXT_TARGETS) and 'text/uri-list' not in targets:
        return None
    return next((target for target in IMAGE_TARGETS if target in targets), None)


# Lines as in code: words like class, import and function are common in plain sentences too
CODE = re.compile(r'''
    ^[-+>\ \t]{0,80}(?:
        (?:(?:async|private|protected|override|static|final|implicit|abstract)\ )*def\ [^\s(:;]{1,100}\ ?(?:[(:=\[;\#]|\r?$)
      | (?:(?:export|default|public|private|protected|internal|abstract|final|static|sealed|data|open|case|partial|
            enum|value|readonly|inner)\ )*
        class\ \w+\ ?(?:[:({<;]|extends\ |implements\ |\r?$)
      | class\ <<\ 
      | import\ (?:static\ |type\ )?(?:[{*"'(]|\w[\w.]*(?:\ as\ \w+)?(?:,\ ?\w[\w.]*(?:\ as\ \w+)?)*[*]?\ *(?:;|\r?$|\#|//)|\w+(?:,\ \S.*)?\ from\ ["'])
      | from\ [\w.]+\ import\ 
      | for\ [\w,\ ]{1,60}\ in\ .{0,200}[\])]:
      | (?:const|let|var)\ (?:mut\ )?(?:[{\[][^=\n]{0,200}|[\w$]+(?::[^=\n]{0,80})?)\ ?=
      | (?:pub\ )?fn\ \w+[(<]
      | func\ (?:\([^)\n]{0,80}\)\ )?\w+\(
      | \#include\ ?[<"]
      | \#!/
      | <(?:!DOCTYPE\ |/[a-zA-Z][\w-]*>|[a-zA-Z][\w-]*(?:\s[^<>=]{1,100}=[^<>]{0,300}>|\s?/>|>[^\n]{0,300}</))
      | (?:SELECT\ [^;]{1,300}\sFROM|(?i:select\ \*\ from)|INSERT\ INTO|UPDATE\ \S+\ SET|DELETE\ FROM|CREATE\ TABLE|ALTER\ TABLE)\s
      | [^\n]{0,300}[\w)>"'\]]\ ?\{[\ \t\r]*$)
  | \bfunction(?:\(|\*?\ [\w$]+\(|\*?\ ?[\w$-]*\ ?(?:\([^)]{0,300}\)\s{0,9})?\{)
  | (?i:\bcreate\ (?:or\ replace\ )?function\ |<\?php|<%|<script)
''', re.MULTILINE | re.VERBOSE)


class ClipboardWatcher:
    """Watch system clipboard for changes using event-driven X11 monitoring"""
    
    def __init__(self, on_change_callback=None, check_interval=1.0):
        """
        Initialize clipboard watcher with event-driven architecture
        Args:
            on_change_callback: Function to call when clipboard changes
            check_interval: Fallback polling interval if event monitoring unavailable (seconds)
        """
        self.on_change_callback = on_change_callback
        self.last_clipboard_content = ""
        self.last_hash = ""
        self.failed_hash = ""
        self.left_out: set[str] = set()  # Hashes of copies marked by a password manager, made in a pause or in an excluded window
        self.picture_path = ''  # Hash of the path offered with the picture copied last
        self.last_type = ''  # Of the copy read last
        self.failures = 0
        # When the copy handled last was made, where the desktop tells
        self.seen_stamp = b''
        # wl-paste, printing a line for each new copy, and how much it printed
        self.wl_watch: Optional[subprocess.Popen] = None
        self.wl_changes = 0
        self.running = False
        self._stop_event = threading.Event()
        self.thread = None
        self.check_interval = check_interval
        self.platform = self._detect_platform()
        self.previous_check = self.this_check = time.time()  # When the last two checks that worked began
        self.fallback_polling = False

        self.fallback_polling = self.platform == 'pyperclip' or self.platform == 'none'
    
    def _detect_platform(self) -> str:
        """Detect clipboard manager available on system"""
        wayland = os.environ.get('WAYLAND_DISPLAY')
        # KDE and sway show copies of Wayland programs to X programs like xclip only while an X window is active
        if wayland and shutil.which('wl-paste') and self._start_wl_watch():
            return 'wl-clipboard'
        if wayland and not shutil.which('wl-paste') and 'GNOME' not in os.environ.get('XDG_CURRENT_DESKTOP', ''):
            print("Warning: install wl-clipboard too, or most copies are missed on KDE, sway and other Wayland desktops.")

        # xclip exits non-zero on an empty clipboard too, so only a display error rules it out
        if os.environ.get('DISPLAY') and shutil.which('xclip'):
            try:
                result = subprocess.run(['xclip', '-selection', 'clipboard', '-o'],
                                        capture_output=True, timeout=5, text=True, errors='ignore')
                if 'open display' not in result.stderr:
                    return 'xclip'
            except subprocess.TimeoutExpired:
                return 'xclip'  # The program that holds the copy is busy, so there is a display
            except (subprocess.SubprocessError, OSError):
                pass

        if sys.platform != 'linux' and importlib.util.find_spec('pyperclip'):
            return 'pyperclip'

        return 'none'

    def _start_wl_watch(self) -> bool:
        """False on GNOME, where wl-paste would take the focus for each check. Its watch mode ends there at once;
        elsewhere it reports the current copy, or older versions wait for the first one"""
        # wc reads all of the copy: xclip hangs when the reader of a big one goes away, and nobody can paste it then
        # The line comes first: a late one would make a copy from a pause look like one made after it. The next copy is
        # only reported after this command, so a program that hangs must not hold it up for good. Reading in the
        # background instead breaks copies of X programs over 1 MB
        watch = subprocess.Popen(['wl-paste', '--watch', 'sh', '-c', 'echo; timeout 10 wc -c >/dev/null'],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        assert watch.stdout
        if select.select([watch.stdout], [], [], 5)[0] and not os.read(watch.stdout.fileno(), 1):
            watch.communicate()
            return False
        self.wl_watch = watch
        return True

    def _list_targets(self) -> Optional[list]:
        """Formats the current copy is offered in; empty where formats are not known, None when listing failed"""
        if self.platform == 'xclip':
            command = ['xclip', '-selection', 'clipboard', '-t', 'TARGETS', '-o']
        elif self.platform == 'wl-clipboard':
            command = ['wl-paste', '--list-types']
        else:
            return []
        targets = subprocess.run(command, capture_output=True, timeout=2, text=True)
        return targets.stdout.split() if targets.returncode == 0 else None

    def _read_clipboard_image(self, available: list) -> Optional[bytes]:
        """Return the image file the clipboard holds, if it is a picture"""
        target = image_target(available)
        if not target:
            return None
        if self.platform == 'xclip':
            read_image = ['xclip', '-selection', 'clipboard', '-t', target, '-o']
        elif self.platform == 'wl-clipboard':
            read_image = ['wl-paste', '--type', target]
        else:
            return None

        # An image viewer packs a photo of 50 megapixels for 6 s and more, and starts anew when asked again
        image = subprocess.run(read_image, capture_output=True, timeout=15)
        return image.stdout if image.returncode == 0 and image.stdout else None

    def _copied_at(self, targets: list) -> bytes:
        """What differs for each new copy: X11's own time stamp of a picture, a count on Wayland; empty if not known"""
        if self.wl_watch and self.wl_watch.stdout:
            while select.select([self.wl_watch.stdout], [], [], 0)[0]:
                lines = os.read(self.wl_watch.stdout.fileno(), 4096)
                if not lines:
                    return b''  # It ended, as when the desktop was started anew
                self.wl_changes += len(lines)
            return b'%d' % self.wl_changes
        if self.platform != 'xclip' or 'TIMESTAMP' not in targets or not image_target(targets):
            return b''
        stamp = subprocess.run(['xclip', '-selection', 'clipboard', '-t', 'TIMESTAMP', '-o'], capture_output=True, timeout=2)
        # Some give 0 for all
        return stamp.stdout if stamp.returncode == 0 and stamp.stdout.strip(b'\0\n 0') else b''

    def _get_clipboard_content(self) -> Optional[Dict[str, Any]]:
        """Get current clipboard content"""
        try:
            targets = self._list_targets()
            # Without the formats the password hint cannot be checked, so skip this check
            if targets is None:
                return None
            if PASSWORD_HINT in targets:
                # GNOME and clipboard managers offer the text again without the hint. On KDE and sway it is not read:
                # some offer it for one paste only
                secret = self._read_clipboard(targets) if self.platform == 'xclip' else None
                if secret:
                    self.left_out.add(self._hash(secret['content']))
                return None
            # An old entry, maybe from a pause. Only a picture after a text may be new, as from a screenshot tool that
            # closes at once: one put back is packed anew, so it cannot be told by its content
            if PUT_BACK in targets and not (image_target(targets) and self.last_type == 'text'):
                return None
            # The program that offers a picture may have to pack it anew each time it is read
            copied_at = self._copied_at(targets)
            if copied_at and copied_at == self.seen_stamp:
                return None
            content = self._read_clipboard(targets)
            # Something else was copied in between, maybe a password. The next check gets it
            if sorted(self._list_targets() or []) != sorted(targets):
                raise RuntimeError('it changed meanwhile')
            if content and content['type'] == 'image' and 'text/uri-list' in targets and self.platform == 'xclip':
                # GNOME offers only the path of the file once the image viewer is closed, like a new copy
                path = self._read_clipboard([target for target in targets if target in TEXT_TARGETS])
                self.picture_path = self._hash(path['content']) if path else ''
            elif content and self._hash(content['content']) == self.picture_path:
                return None
            elif content:
                self.picture_path = ''
            if content:
                self.last_type = content['type']
                if self.platform == 'wl-clipboard' and content['type'] == 'text' and self._marked_on_x(content['content']):
                    self.left_out.add(self._hash(content['content']))
            if content and self._hash(content['content']) in self.left_out:
                return None
            return {**content, 'stamp': copied_at} if content else None
        except Exception as e:
            print(f"Error reading clipboard: {e}")
            self.this_check = self.previous_check  # It saw nothing: the copy may be as old as the check before
            return None

    @staticmethod
    def _marked_on_x(text: str) -> bool:
        """KDE drops the mark of a password manager that runs as an X program, but X programs like xclip still see it"""
        if not os.environ.get('DISPLAY') or not shutil.which('xclip'):
            return False
        read = ['xclip', '-selection', 'clipboard', '-o']
        try:
            if PASSWORD_HINT not in subprocess.run([*read, '-t', 'TARGETS'], capture_output=True, timeout=2, text=True).stdout:
                return False
            # An older copy, when a Wayland program has copied since
            return subprocess.run(read, capture_output=True, timeout=2).stdout == text.encode()
        except subprocess.TimeoutExpired:
            return False

    def _read_clipboard(self, targets: list) -> Optional[Dict[str, Any]]:
        """The current copy: its image, or its text"""
        image = self._read_clipboard_image(targets)
        if image:
            return {
                'type': 'image',
                'content': image,
                'timestamp': datetime.utcnow()
            }

        # Both programs give whatever there is, also a GIF or a file of some other program
        if self.platform in READ_TEXT and not any(t in TEXT_TARGETS or t.startswith('text/') for t in targets):
            return None

        if self.platform in READ_TEXT:
            # Copies are not always valid UTF-8; keep the readable part rather than lose the copy
            read_text = READ_TEXT[self.platform]
            if self.platform == 'xclip' and not any(t in targets for t in TEXT_TARGETS[:3]):
                # xclip asks for the old X names on its own, and some programs only offer the MIME ones
                read_text = read_text + [part for t in TEXT_TARGETS[:2:-1] if t in targets for part in ('-t', t)][:2]
            result = subprocess.run(read_text, capture_output=True, timeout=2,
                                    encoding='utf-8', errors='replace')
            if result.returncode == 0:
                return {
                    'type': 'text',
                    'content': result.stdout.replace('\x00', ''),  # PostgreSQL text cannot hold NUL
                    'timestamp': datetime.utcnow()
                }

        elif self.platform == 'pyperclip':
            import pyperclip
            content = pyperclip.paste()
            if content:
                return {
                    'type': 'text',
                    'content': content,
                    'timestamp': datetime.utcnow()
                }

        return None

    def leave_out(self, content):
        """Clipboard managers put an old copy back once the program that made a newer one is closed: not as a new copy"""
        self.left_out.add(self._hash(content))

    @staticmethod
    def _hash(content) -> str:
        return hashlib.md5(content if isinstance(content, bytes) else content.encode()).hexdigest()

    def _skip_current_copy(self):
        """Count what is on the clipboard now as seen, or every restart saves it again, even after it was deleted"""
        self.this_check = time.time()
        current = self._get_clipboard_content()
        if current and current['content']:
            self.last_hash = self._hash(current['content'])
            self.seen_stamp = current.get('stamp', b'')

    def _check_clipboard(self):
        """Check if clipboard content changed"""
        self.previous_check, self.this_check = self.this_check, time.time()
        content_data = self._get_clipboard_content()
        
        if not content_data:
            return
        
        content = content_data['content']
        if not content or (isinstance(content, str) and not content.strip()):
            return

        content_hash = self._hash(content)
        if content_hash != self.last_hash:
            # Without a check that worked before, the copy may be from before the start
            if self.on_change_callback and self.previous_check:
                try:
                    self.on_change_callback(content_data)
                except Exception:
                    # Retried on the next checks, but a copy that can never be saved is given up on
                    self.failures = self.failures + 1 if content_hash == self.failed_hash else 1
                    self.failed_hash = content_hash
                    if self.failures < MAX_SAVE_TRIES:
                        raise
                    print(f"Giving up on a copy after {MAX_SAVE_TRIES} failed saves")
            # Only after the callback succeeded, so a failed save is retried on the next check
            self.last_hash = content_hash
        self.seen_stamp = content_data.get('stamp', b'')
    
    def _watch_loop(self):
        """Main watch loop"""
        while self.running:
            began = time.monotonic()
            try:
                self._check_clipboard()
            except Exception as e:
                print(f"Error in clipboard watch loop: {e}")
            # On a busy machine a check takes long; the next one is not put off for it, or short copies are missed
            self._stop_event.wait(max(0.1, self.check_interval - (time.monotonic() - began)))
    
    def start(self):
        """Start watching clipboard"""
        if self.running:
            return
        
        if self.platform == 'none':
            print("Warning: No clipboard manager detected. Clipboard watching disabled. Install xclip (X11, GNOME) "
                  "or wl-clipboard (other Wayland desktops).")
            return
        
        self.previous_check = 0.0
        self._skip_current_copy()
        self.running = True
        self._stop_event.clear()
        self.thread = threading.Thread(target=self._watch_loop, daemon=True)
        self.thread.start()
        print(f"Clipboard watcher started (platform: {self.platform})")
    
    def stop(self):
        """Stop watching clipboard"""
        self.running = False
        self._stop_event.set()
        if self.thread:
            self.thread.join(timeout=5)
        if self.wl_watch:
            self.wl_watch.kill()
            self.wl_watch.wait()
            if self.wl_watch.stdout:
                self.wl_watch.stdout.close()  # Not read to its end: that could wait for a program that hangs
            self.wl_watch = None
        print("Clipboard watcher stopped")
    
    def get_current(self) -> Optional[Dict[str, Any]]:
        """Get current clipboard content immediately"""
        return self._get_clipboard_content()


class ClipboardEventExtractor:
    """Extract metadata from clipboard events"""

    @staticmethod
    def is_code(content: str) -> bool:
        return bool(CODE.search(content)) and not ClipboardEventExtractor.is_json(content)

    @staticmethod
    def is_json(content: str) -> bool:
        # A number or a word like true is valid JSON too, but nobody calls it that
        if not content.lstrip().startswith(('{', '[')):
            return False
        try:
            json.loads(content)
            return True
        except (ValueError, RecursionError):  # The second for thousands of brackets inside each other
            return False

    @staticmethod
    def get_content_type(content: str) -> str:
        """Determine type of clipboard content"""
        if not content:
            return 'unknown'
        
        # Check for file paths
        if content.startswith('/') and '\n' not in content and len(content) < 500:
            return 'file_path'
        
        # Check for URLs
        if content.startswith(('http://', 'https://', 'ftp://')):
            return 'url'
        
        # Check for code patterns
        if ClipboardEventExtractor.is_code(content):
            return 'code'
        
        # Check for JSON
        if ClipboardEventExtractor.is_json(content):
            return 'json'
        
        # Check for command
        if content.startswith(('$', '#', '>', '%')) or any(
            cmd in content.split()[0:1] for cmd in 
            ['sudo', 'docker', 'git', 'npm', 'pip', 'curl', 'wget']):
            return 'command'
        
        # Default
        return 'text'
    
    @staticmethod
    def get_active_window() -> Dict[str, Any]:
        """Get current active window information"""
        try:
            result = subprocess.run(
                ['xdotool', 'getactivewindow', 'getwindowname'],
                capture_output=True,
                timeout=2,
                text=True
            )
            if result.returncode == 0:
                window_title = result.stdout.strip()
                app_name = window_title.split(' - ')[-1] if ' - ' in window_title else 'Unknown'
                return {
                    'window_title': window_title,
                    'application': app_name,
                    'timestamp': datetime.utcnow()
                }
        except (subprocess.TimeoutExpired, FileNotFoundError):
            pass

        return {
            'window_title': 'Unknown',
            'application': 'Unknown',
            'timestamp': datetime.utcnow()
        }


if __name__ == '__main__':
    # Test clipboard watcher
    def on_clipboard_change(data):
        is_text = data['type'] == 'text'
        content_type = ClipboardEventExtractor.get_content_type(data['content']) if is_text else 'image'
        window_info = ClipboardEventExtractor.get_active_window()
        print("\n📋 Clipboard Event:")
        print(f"   Type: {content_type}")
        preview = data['content'][:100] if is_text else f"{len(data['content'])} bytes"
        print(f"   Content: {preview}")
        print(f"   App: {window_info['application']}")
        print(f"   Time: {data['timestamp']}")
    
    watcher = ClipboardWatcher(on_change_callback=on_clipboard_change)
    watcher.start()
    
    try:
        print("Watching clipboard... (Ctrl+C to stop)")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        watcher.stop()
        print("\nStopped")
