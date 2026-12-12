"""The badge over USB, for every Mac tool: find it, connect through the one process that owns
its reader (the Cloud bridge or usb_broker.py, started on demand), send debug requests and
whole-file transfers. The command-line tools (badge_debug, send_app_to_inbox, update_badge_ui)
and Badge Studio are thin layers over this module.
"""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import secrets
import time

from serial.tools.list_ports import comports
if __package__:
    from .app_folders import with_folders
    from .badge_screen import SCREEN_BYTES, decode_screen, png
    from .finger import validate as validate_trace
    from .usb_bridge import Deframer, crc16, frame
    from .usb_debug_transport import DebugConnection, open_channel, start_owner
else:
    from app_folders import with_folders
    from badge_screen import SCREEN_BYTES, decode_screen, png
    from finger import validate as validate_trace
    from usb_bridge import Deframer, crc16, frame
    from usb_debug_transport import DebugConnection, open_channel, start_owner



class BadgeAbsent(ValueError):
    """No matching badge on USB right now (unplugged or re-enumerating)."""


ESPRESSIF = 0x303A


def only_badge():
    """The suffix of the one badge on USB, for tools run without --badge."""
    found = {(p.serial_number or "").replace(":", "").lower() for p in comports()
             if p.vid == ESPRESSIF and len((p.serial_number or "").replace(":", "")) == 12}
    if not found:
        raise BadgeAbsent("Connect a badge over USB")
    if len(found) != 1:
        raise ValueError("Several badges are connected. Choose one with --badge (its last four hex digits)")
    return found.pop()


def target(suffix):
    suffix = (suffix or "").replace(":", "").lower() or only_badge()
    if len(suffix) < 4 or any(c not in "0123456789abcdef" for c in suffix):
        raise ValueError("Specify at least the last four hex digits of the badge ID")
    ports = [p.device for p in comports() if
             (p.serial_number or "").replace(":", "").lower().endswith(suffix)]
    if not ports:
        raise BadgeAbsent("Connect exactly one matching badge")
    if len(ports) != 1:
        raise ValueError("Connect exactly one matching badge")
    return ports[0]


# Every tool goes through the one process that owns the badge's USB reader (the Cloud bridge,
# or usb_broker.py started on demand). Requests wait their turn there instead of failing busy.
TURN_SECONDS = 45


@contextmanager
def connection(badge, wait=15):
    device = open_channel(target(badge), wait)
    try:
        yield device
    finally:
        device.close()


@contextmanager
def relay_paused(badge):
    """Cut the Cloud bridge's Jarvis relay, as unplugging would, while debugging continues."""
    with connection(badge) as device:
        device.control(b'relay-off')
        yield device


class DebugBusy(RuntimeError):
    """Badge rejected this request before queueing it."""


class Client:
    def __init__(self, device, timeout=TURN_SECONDS):
        self.device = device
        self.timeout = timeout
        self._completed_at = 0.0
        self.logs = bytearray()
        self.cid = secrets.randbelow(255) + 1
        self.decoder = Deframer(self._frame, self._log)
        self.waiting = False

    def _log(self, data):
        self.logs.extend(data)
        del self.logs[:-65536]

    def _frame(self, raw):
        if not self.waiting or len(raw) < 4 or raw[1:2] not in (b'q', b'B') or raw[2] != self.cid:
            return
        if len(raw) < 6 or len(raw) > 1030 or crc16(raw[:-2]) != int.from_bytes(raw[-2:], 'big'):
            raise RuntimeError('Damaged USB response; command was not retried')
        kind, seq, data = raw[1:2], raw[3], raw[4:-2]
        if kind == b'q':
            if self.header is not None or seq:
                raise RuntimeError('Unexpected response header')
            header = json.loads(data)
            if header.get('ok') is False and header.get('error') == 'debug busy':
                raise DebugBusy('debug busy')
            if header.get('ok') is not True:
                raise RuntimeError(header.get('error', 'Badge rejected request'))
            n = header.get('bytes')
            if (header.get('protocol') != 1 or type(n) is not int or not 0 <= n <= SCREEN_BYTES or
                    header.get('format') not in ('json', 'rgb565be', 'rgb565be-rle') or
                    not isinstance(header.get('sha256'), str) or len(header['sha256']) != 64):
                raise RuntimeError('Invalid response metadata')
            self.header = header
        else:
            if self.header is None or seq != self.seq or self.done:
                raise RuntimeError('Missing or reordered USB response chunk')
            self.seq += 1
            self.body.extend(data)
            if len(self.body) > self.header['bytes']:
                raise RuntimeError('Oversized USB response')
            if not data:
                if len(self.body) != self.header['bytes'] or hashlib.sha256(self.body).hexdigest() != self.header['sha256']:
                    raise RuntimeError('Incomplete or damaged USB response')
                self.done = True

    def request(self, op, **fields):
        # The worker can finish sending the last chunk before releasing its
        # busy flag. A busy reply means the chunk never entered the worker.
        # Its explicit sample offset also prevents duplicate audio.
        retry_busy = op in ('status', 'screen') or (op == 'voice.test' and fields.get('action') == 'chunk')
        if not retry_busy:
            pause = self._completed_at + .05 - time.monotonic()
            if pause > 0:
                time.sleep(pause)
        try:
            return self._request(op, **fields)
        except DebugBusy:
            if not retry_busy:
                raise
            time.sleep(.075)
            return self._request(op, **fields)

    def _request(self, op, **fields):
        payload = json.dumps(dict(op=op, **fields), separators=(',', ':'), ensure_ascii=False).encode()
        if len(payload) > 1024:
            raise ValueError('USB request exceeds 1024 bytes')
        self.cid = self.cid % 255 + 1
        self.header, self.body, self.seq, self.done = None, bytearray(), 0, False
        self.waiting = True
        try:
            self.device.write(frame(b'Q', self.cid, payload))
            until = time.monotonic() + self.timeout   # including the wait for this request's turn
            while not self.done:
                if time.monotonic() >= until:
                    raise TimeoutError('No complete debug response. Firmware may need the USB debug update. Command was not retried.')
                self.decoder.feed(self.device.read(self.device.in_waiting or 1))
            self._completed_at = time.monotonic()
            return self.header['format'], bytes(self.body)
        except Exception:
            # A callback can reject a frame before Deframer clears it. A later
            # explicit command must not parse that failed frame a second time.
            self.decoder = Deframer(self._frame, self._log)
            raise
        finally:
            self.waiting = False

    def status(self):
        fmt, data = self.request('status')
        if fmt != 'json':
            raise RuntimeError('Expected JSON status')
        return with_folders(json.loads(data))

    def screen(self, path):
        fmt, data = self.request('screen')
        pixels = decode_screen(fmt, data)
        Path(path).write_bytes(png(pixels))

    def gesture(self, x0, y0, x1, y1, duration_ms=120):
        if any(type(v) is not int or not 0 <= v < 360 for v in (x0, y0, x1, y1)) or not 40 <= duration_ms <= 5000:
            raise ValueError('Coordinates must be 0..359; duration 40..5000 ms')
        fmt, data = self.request('gesture', x0=x0, y0=y0, x1=x1, y1=y1, duration_ms=duration_ms)
        self._released(fmt, data)

    KEY_PRESSES = {'click': [120], 'double': [80, 120, 80], 'hold': [800]}   # double: Home; hold: talk

    def key(self, ms):
        """Press the key: ms = down, up, down... (odd count, 40..3000 each), by the physical key's rules."""
        if not (1 <= len(ms) <= 7 and len(ms) % 2 and all(type(v) is int and 40 <= v <= 3000 for v in ms)):
            raise ValueError('Key presses: an odd number (1 to 7) of durations, 40..3000 ms')
        self._released(*self.request('key', ms=list(ms)))
        time.sleep(.5)                     # (a click counts after a 400 ms gap with no further press)

    def hit_map(self):
        fmt, data = self.request("touch.areas")
        if fmt != "json":
            raise RuntimeError("Expected touch areas")
        return json.loads(data)

    def trace(self, points):
        self._released(*self.request('touch.trace', points=validate_trace(points)))

    @staticmethod
    def _released(fmt, data):
        if fmt != 'json' or json.loads(data).get('released') is not True:
            raise RuntimeError('Gesture was not released')
        # Let the shell process release and start any transition. Callers still
        # inspect the following screen/status for the actual action result.
        time.sleep(.2)

    def listen(self, seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self.decoder.feed(self.device.read(self.device.in_waiting or 1))
        if not self.decoder.inside and self.decoder.buf:
            self._log(self.decoder.buf)
            self.decoder.buf.clear()
        return self.logs.decode(errors='replace')


def transfer(device, kind, ack, title, code, log=lambda _: None):
    digest = hashlib.sha256(code).hexdigest()
    packets = [digest.encode()+title]
    packets.extend(code[i:i+1024] for i in range(0,len(code),1024))
    packets.append(b"")
    cid = secrets.randbelow(255)+1
    replies = {}

    def accept(data):
        if (len(data)==7 and data[:3]==b"J"+ack+bytes([cid]) and
                crc16(data[:-2]) == int.from_bytes(data[-2:],"big")):
            replies[data[3]] = data[4]

    decoder = Deframer(accept,log)
    for seq,payload in enumerate(packets):
        device.write(frame(kind,cid,payload,seq))
        # The first frame may wait behind other tools' requests; the last for the badge's checks.
        until = time.monotonic() + (45 if not seq else 8 if payload else 25)
        while seq not in replies:
            if time.monotonic()>until:
                raise TimeoutError("No badge acknowledgement. Retrying the whole file is safe.")
            decoder.feed(device.read(device.in_waiting or 1))
        status = replies.pop(seq)
        if payload and status != 0:
            raise RuntimeError("Badge refused the import. Check storage or wait for pending changes.")
    return status, digest


def keep_online(badge="", every=5):
    """Keep a USB owner running for the plugged-in badge; it relays Jarvis Cloud by default.

    Badge Studio runs this while open; the login item (scripts/usb_login.py) runs it always."""
    while True:
        try:
            port = target(badge)
        except ValueError:
            port = None                       # unplugged, or several badges and no --badge
        if port:
            try:
                DebugConnection(port).close()  # the bridge or an owner already serves it
            except OSError:
                start_owner(port)
        time.sleep(every)


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Keep the badge's USB owner running (it relays Jarvis Cloud).")
    p.add_argument("command", choices=["keep-online"])
    p.add_argument("--badge", default="", help="Badge ID or suffix (default: the only badge on USB)")
    try:
        keep_online(p.parse_args().badge)
    except KeyboardInterrupt:
        pass
