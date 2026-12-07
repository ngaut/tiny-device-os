"""One owner-approved browser key, one live tab and one exact USB badge."""

import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import threading
import time

TEMP_SECONDS = 30 * 60
TRUST_IDLE = 5 * 60
PAIR_SECONDS = 180
BADGE_ID = r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}"
PUBLIC_KEY = r"04[0-9a-f]{128}"  # uncompressed P-256 point


def public_key(key):
    from cryptography.hazmat.primitives.asymmetric import ec

    if not isinstance(key, str) or not re.fullmatch(PUBLIC_KEY, key):
        raise ValueError("Browser key unavailable")
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), bytes.fromhex(key))


class TrustStore:
    """Public key only. Private to the Mac account, outside the project."""

    def __init__(self, directory=None):
        self.directory = directory or Path.home() / ".badge-studio"
        self.directory.mkdir(mode=0o700, exist_ok=True)
        s = self.directory.lstat()
        if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
            raise PermissionError("Unsafe Badge Studio directory")
        self.path = self.directory / "browser.json"

    def read(self):
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(fd) as f:
            s = os.fstat(fd)
            if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
                raise PermissionError("Unsafe Badge Studio trust file")
            grant = json.loads(f.read(2048))
        if (
            not isinstance(grant, dict)
            or type(grant.get("control")) is not bool
            or not re.fullmatch(BADGE_ID, grant.get("badge", ""))
        ):
            raise ValueError("Invalid Badge Studio grant")
        public_key(grant["key"])
        return grant

    def save(self, grant):
        with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as f:
            path = Path(f.name)
            try:
                f.write(json.dumps(grant).encode())
                f.flush()
                os.fsync(f.fileno())
                path.replace(self.path)
            finally:
                path.unlink(missing_ok=True)

    def revoke(self):
        self.path.unlink(missing_ok=True)


class Access:
    def __init__(self, store=None, badge=""):
        self.lock = threading.RLock()
        self.pending = {}
        self.challenges = {}
        self.suffix = badge.replace(":", "").upper()
        self.store = store
        self.grant = store.read() if store else None
        self.clear()

    def clear(self):
        self.active = None
        self.deadline = self.expires = 0
        self.control = self.trusted = False
        self.device = self.last_uptime = self.frame = None

    def revoke(self):
        self.clear()
        self.challenges.clear()
        self.pending.clear()
        self.grant = None
        if self.store:
            self.store.revoke()

    def _renew(self):
        duration = TRUST_IDLE if self.trusted else TEMP_SECONDS
        self.deadline = time.monotonic() + duration
        self.expires = time.time() + duration

    def _start(self, token, control, device=None):
        self.clear()
        self.active, self.control = token, control
        self.trusted = device is not None
        self.device = device
        self._renew()

    def pair(self, token, key=None):
        if key is not None and (not isinstance(key, str) or not re.fullmatch(PUBLIC_KEY, key)):
            raise ValueError("Invalid key")
        now = time.time()
        self.pending = {k: v for k, v in self.pending.items() if v[1] > now and v[0] != token}
        if len(self.pending) >= 32:
            raise ValueError("Too many pending tabs")
        code = secrets.token_hex(5).upper()
        self.pending[code] = (token, now + PAIR_SECONDS, key)
        return code

    def matches(self, badge):
        return re.fullmatch(BADGE_ID, badge) and badge.replace(":", "").endswith(self.suffix)

    def approve(self, code, control, device=None):
        token, until, key = self.pending.get(code, (None, 0, None))
        if until <= time.time():
            return False
        if device is not None:
            public_key(key)
            if not self.store or not self.matches(device):
                raise ValueError("Unexpected device")
            grant = dict(key=key, control=control, badge=device)
            self.store.save(grant)
            self.grant = grant
        self.pending.clear()
        self.challenges.clear()
        self._start(token, control, device)
        return True

    def challenge(self, token, key):
        g = self.grant
        if not g or g["key"] != key or not self.matches(g["badge"]):
            return None
        now = time.monotonic()
        self.challenges = {k: v for k, v in self.challenges.items() if v[1] > now}
        if len(self.challenges) >= 32:
            return None
        nonce = secrets.token_hex(32)
        self.challenges[token] = (nonce, now + 30)
        return nonce

    def resume(self, token, signature):
        nonce, until = self.challenges.pop(token, (None, 0))
        if (
            not self.grant
            or until <= time.monotonic()
            or not isinstance(signature, str)
            or not re.fullmatch("[0-9a-f]{128}", signature)
        ):
            return False
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec, utils

        sig = utils.encode_dss_signature(int(signature[:64], 16), int(signature[64:], 16))
        try:
            public_key(self.grant["key"]).verify(
                sig, f"badge-studio/v1:{nonce}:{token}".encode(), ec.ECDSA(hashes.SHA256())
            )
        except InvalidSignature:
            return False
        self._start(token, self.grant["control"], self.grant["badge"])
        return True

    def remaining(self):
        return min(self.deadline - time.monotonic(), self.expires - time.time())

    def valid(self, token):
        if self.remaining() <= 0 or not secrets.compare_digest(self.active, token):
            return False
        if self.trusted:
            self._renew()
        return True

    def interrupted(self):
        self.frame = self.last_uptime = None
        if not self.trusted:
            self.clear()

    def observe(self, s):
        if (
            s.get("usb_security") != "mutual TLS"
            or not self.matches(s["badge"])
            or (self.device and self.device != s["badge"])
        ):
            raise PermissionError("Wrong badge")
        if self.last_uptime is not None and s["uptime_ms"] < self.last_uptime:
            raise ConnectionError("Badge restarted")
        self.device, self.last_uptime = s["badge"], s["uptime_ms"]
