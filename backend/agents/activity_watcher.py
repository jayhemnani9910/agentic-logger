"""
Activity Watcher Agent - Track active window/application
"""
import ast
import json
import os
import re
import shutil
import threading
import time
import subprocess
from datetime import datetime
from typing import Optional, Dict, Any

class ActivityWatcher:
    """Watch active window and application"""
    
    def __init__(self, on_change_callback=None, check_interval=5.0):
        """
        Initialize activity watcher
        Args:
            on_change_callback: Function to call when active window changes
            check_interval: How often to check (seconds)
        """
        self.on_change_callback = on_change_callback
        self.check_interval = check_interval
        self.running = False
        self._stop_event = threading.Event()
        self.thread = None
        self.last_window = None
        self.last_app = None
        self.window_calls_answers = True
        self._warned = False
        self._seen: list[tuple[float, Optional[Dict[str, Any]]]] = []  # Windows of the last checks, with the time
    
    @staticmethod
    def _call_window_calls(method: str, *args: str) -> Optional[str]:
        """Call the GNOME Window Calls extension and return its string result"""
        result = subprocess.run(
            ['gdbus', 'call', '--session',
             '--dest', 'org.gnome.Shell',
             '--object-path', '/org/gnome/Shell/Extensions/Windows',
             '--method', f'org.gnome.Shell.Extensions.Windows.{method}', *args],
            capture_output=True,
            timeout=2,
            text=True
        )
        if result.returncode != 0:
            return None
        return ast.literal_eval(result.stdout.strip())[0]

    def _read_gnome_window(self) -> Optional[tuple[str, Optional[str]]]:
        """Return (title, app name) of the focused window on GNOME Wayland"""
        listing = None
        try:
            listing = self._call_window_calls('List')
        finally:
            self.window_calls_answers = listing is not None
        if not listing:
            return None

        focused = next((window for window in json.loads(listing) if window.get('focus')), None)
        if not focused:
            return None

        title = focused.get('title') or self._call_window_calls('GetTitle', str(focused['id']))
        return (title, focused.get('wm_class')) if title else None

    def _read_x11_window(self) -> Optional[tuple[str, Optional[str]]]:
        """Return (title, app name) of the focused window through xdotool"""
        def read(*command: str) -> Optional[str]:
            # Old programs give their title in Latin-1; without it an excluded window would go unnoticed
            for encoding in ('utf-8', 'latin-1'):
                try:
                    result = subprocess.run(command, capture_output=True, timeout=2, encoding=encoding)
                    return result.stdout.strip() if result.returncode == 0 else None
                except UnicodeDecodeError:
                    continue

        window_id = read('xdotool', 'getactivewindow')
        title = window_id and read('xdotool', 'getwindowname', window_id)
        if title is None or not window_id:
            return None
        try:
            # WM_CLASS(STRING) = "keepassxc", "KeePassXC". Most xdotool versions cannot tell it
            names = re.findall(r'"([^"]*)"', read('xprop', '-id', window_id, 'WM_CLASS') or '')
        except FileNotFoundError:
            names = []
        return title, (names[-1] if names else None)

    @staticmethod
    def _is_gnome_wayland() -> bool:
        return (os.environ.get('XDG_SESSION_TYPE') == 'wayland'
                and 'GNOME' in os.environ.get('XDG_CURRENT_DESKTOP', ''))

    def _get_active_window(self) -> Optional[Dict[str, Any]]:
        """Get current active window information"""
        read_window = self._read_gnome_window if self._is_gnome_wayland() else self._read_x11_window
        try:
            window = read_window()
        except (FileNotFoundError, subprocess.SubprocessError, OSError, ValueError, SyntaxError):
            return None

        if not window:
            return None

        window_title, app_name = window

        # Without a reported app name, fall back to parsing the title
        if not app_name:
            if ' - ' in window_title:
                app_name = window_title.split(' - ')[-1]
            elif ':' in window_title:
                app_name = window_title.split(':')[0]
            else:
                app_name = window_title

        url = None
        if any(browser in app_name.lower() for browser in
               ['firefox', 'chrome', 'chromium', 'safari', 'edge']):
            url = self._extract_browser_url(window_title)

        return {
            'window_title': window_title,
            'application': app_name,
            'url': url,
            'timestamp': datetime.utcnow()
        }

    @staticmethod
    def _extract_browser_url(window_title: str) -> Optional[str]:
        """Return a URL shown in a browser window title, if there is one"""
        match = re.search(r'https?://\S+', window_title)
        return match.group(0) if match else None

    def _check_activity(self):
        """Check if active window changed"""
        window_info = self._get_active_window()
        self._seen = [*self._seen[-60:], (time.monotonic(), window_info)]
        if self._warned == self.window_calls_answers:
            self._warned = not self.window_calls_answers
            print("Warning: the 'Window Calls' GNOME extension does not answer (usual while the screen is locked). Until it "
                  "does, no windows are saved, and copies from private or excluded windows are not left out."
                  if self._warned else "The 'Window Calls' GNOME extension answers: windows are tracked.")

        if not window_info:
            return
        
        current_window = window_info['window_title']
        current_app = window_info['application']
        
        # Check if changed
        if (current_window != self.last_window or current_app != self.last_app):
            if self.on_change_callback and self.on_change_callback(window_info) is False:
                return  # Paused: when it is still open after that, it counts from then on
            # Only after the callback succeeded, so a failed save is retried on the next check
            self.last_window = current_window
            self.last_app = current_app
    
    def recently_seen(self, seconds: float) -> list:
        """The windows open in the last seconds; each may have been seen up to one check earlier"""
        since = time.monotonic() - self.check_interval - max(seconds, 2)
        return [window for seen_at, window in self._seen if seen_at > since]

    def missed_some(self, seconds: float) -> bool:
        """Whether a window may have come and gone unseen in the last seconds: checking a copy of many megabytes for
        passwords can hold up all else"""
        now = time.monotonic()
        times = [seen_at for seen_at, _ in self._seen] + [now]
        return any(after - before > 2 * self.check_interval and after > now - seconds
                   for before, after in zip(times, times[1:]))

    def _watch_loop(self):
        """Main watch loop"""
        while self.running:
            try:
                self._check_activity()
            except Exception as e:
                print(f"Error in activity watch loop: {e}")
            self._stop_event.wait(self.check_interval)
    
    def start(self):
        """Start watching activity"""
        if self.running:
            return

        # On GNOME Wayland each check tells whether the extension answers; no window in focus is no problem
        if not self._is_gnome_wayland() and self._get_active_window() is None:
            if os.environ.get('XDG_SESSION_TYPE') == 'wayland':
                print("Warning: window tracking on Wayland works on GNOME only. No window data will be saved.")
            else:
                print("No active window found yet." if shutil.which('xdotool') else
                      "Warning: xdotool is not installed. No window data will be saved.")

        self.running = True
        self._stop_event.clear()
        self.thread = threading.Thread(target=self._watch_loop, daemon=True)
        self.thread.start()
        print(f"Activity watcher started (check interval: {self.check_interval}s)")
    
    def stop(self):
        """Stop watching activity"""
        self.running = False
        self._stop_event.set()
        if self.thread:
            self.thread.join(timeout=5)
        print("Activity watcher stopped")
    
    def get_current(self) -> Optional[Dict[str, Any]]:
        """Get current window activity"""
        return self._get_active_window()


if __name__ == '__main__':
    # Test activity watcher
    def on_activity_change(info):
        print("\n🪟 Activity Changed:")
        print(f"   App: {info['application']}")
        print(f"   Window: {info['window_title']}")
        if info.get('url'):
            print(f"   URL: {info['url']}")
        print(f"   Time: {info['timestamp']}")
    
    watcher = ActivityWatcher(on_change_callback=on_activity_change, check_interval=2)
    watcher.start()
    
    try:
        print("Watching activity... (Ctrl+C to stop)")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        watcher.stop()
        print("\nStopped")
