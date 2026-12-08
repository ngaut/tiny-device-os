"""Badge Studio access: one owner key, private to the Mac account that runs Studio.

Whoever can read ~/.badge-studio/owner.key can already use this account's USB identity
(badge_debug, installers), so the key is the same trust boundary, not a new one. Studio
opens http://127.0.0.1:8766/#key=... once; the page keeps the key in this origin's storage
and sends it as a header, which other websites cannot do (Host and Origin are checked too).
Lock rotates the key: every browser holding the old one loses access at once.
"""

import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import threading
import time

BADGE_ID = r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}"
KEY = r"[0-9a-f]{64}"
FRAME_SECONDS = 15
MAX_TABS = 16


class OwnerKey:
    """The owner key file, owner-only, outside the project. Re-read when it changes."""

    def __init__(self, directory=None):
        self.directory = directory or Path.home() / ".badge-studio"
        self.directory.mkdir(mode=0o700, exist_ok=True)
        s = self.directory.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
            raise PermissionError("Unsafe Badge Studio directory")
        self.path = self.directory / "owner.key"
        self._seen = None
        self._key = None

    def _read(self):
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None, None
        with os.fdopen(fd) as f:
            s = os.fstat(fd)
            if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
                raise PermissionError("Unsafe Badge Studio key file")
            key = f.read(128).strip()
        if not re.fullmatch(KEY, key):
            raise ValueError("Invalid Badge Studio key")
        return key, (s.st_ino, s.st_mtime_ns, s.st_size)

    def current(self):
        """The key now, or None after a lock until Studio makes a new one."""
        try:
            s = os.stat(self.path, follow_symlinks=False)
            seen = (s.st_ino, s.st_mtime_ns, s.st_size)
        except FileNotFoundError:
            self._seen = self._key = None
            return None
        if seen != self._seen:
            self._key, self._seen = self._read()
        return self._key

    def get(self):
        """The key, made on first use."""
        return self.current() or self.rotate()

    def rotate(self):
        key = secrets.token_hex(32)
        with tempfile.NamedTemporaryFile("w", dir=self.directory, delete=False) as f:
            path = Path(f.name)
            try:
                os.chmod(path, 0o600)
                f.write(key + "\n")
                f.flush()
                os.fsync(f.fileno())
                path.replace(self.path)
            finally:
                path.unlink(missing_ok=True)
        self._seen = None
        return self.current()

    def lock(self):
        """Revoke every browser. The next Studio start (or --open) makes a new key."""
        self.path.unlink(missing_ok=True)
        self._seen = self._key = None


class Access:
    def __init__(self, key, badge=""):
        self.lock = threading.RLock()
        self.key = key
        self.suffix = badge.replace(":", "").upper()
        self.frames = {}
        self.last_uptime = None

    def valid(self, token):
        k = self.key.current()
        return bool(k and isinstance(token, str) and secrets.compare_digest(k, token))

    def matches(self, badge):
        return bool(re.fullmatch(BADGE_ID, badge or "")) and badge.replace(":", "").endswith(self.suffix)

    # Gestures act on the frame a tab last saw. Each tab has its own, so two tabs never
    # invalidate each other; any change of badge or a restart discards them all.
    def offer(self, tab):
        self.frames.pop(tab, None)
        while len(self.frames) >= MAX_TABS:
            self.frames.pop(next(iter(self.frames)))
        frame = secrets.token_hex(16)
        self.frames[tab] = (frame, time.monotonic() + FRAME_SECONDS)
        return frame

    def take(self, tab, frame):
        expected, until = self.frames.pop(tab, (None, 0))
        return bool(expected and isinstance(frame, str) and until > time.monotonic()
                    and secrets.compare_digest(expected, frame))

    def fresh(self, tab, frame):
        expected, until = self.frames.get(tab, (None, 0))
        return bool(expected and isinstance(frame, str) and until > time.monotonic()
                    and secrets.compare_digest(expected, frame))

    def interrupted(self):
        self.frames.clear()
        self.last_uptime = None

    def observe(self, s):
        if s.get("usb_security") != "mutual TLS" or not self.matches(s.get("badge")):
            self.interrupted()
            raise PermissionError("Wrong badge")
        if self.last_uptime is not None and s["uptime_ms"] < self.last_uptime:
            self.frames.clear()  # a restart: no gesture may act on a screen from before it
        self.last_uptime = s["uptime_ms"]
