"""Inspect and operate a badge over USB, without Wi-Fi or replacing its Lua UI.

Coordinates are full-screen pixels (0..359). Gestures enter the normal kernel
input path. A successful gesture reply means released, not that a control acted;
verify the following screen/status. No command is retried automatically.
"""
import argparse
import hashlib
import json
from pathlib import Path
import secrets
import struct
import sys
import time
import zlib
from contextlib import contextmanager

if __package__:
    from .send_app_to_inbox import connection as exclusive_connection, target
    from .usb_bridge import Deframer, crc16, frame
    from .usb_debug_transport import DebugConnection, claim_reader
else:
    from send_app_to_inbox import connection as exclusive_connection, target
    from usb_bridge import Deframer, crc16, frame
    from usb_debug_transport import DebugConnection, claim_reader

SCREEN_BYTES = 360 * 360 * 2


@contextmanager
def connection(badge):
    port = target(badge)
    try:
        device = DebugConnection(port)
    except (FileNotFoundError, ConnectionRefusedError):
        with claim_reader(port), exclusive_connection(badge, pause_bridge=False) as device:
            yield device
    else:
        try:
            yield device
        finally:
            device.close()


class DebugBusy(RuntimeError):
    """Badge rejected this request before queueing it."""


class Client:
    def __init__(self, device):
        self.device = device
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
        # busy flag. Only retry explicitly refused, read-only snapshots.
        if op not in ('status', 'screen'):
            pause = self._completed_at + .05 - time.monotonic()
            if pause > 0:
                time.sleep(pause)
        try:
            return self._request(op, **fields)
        except DebugBusy:
            if op not in ('status', 'screen'):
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
            until = time.monotonic() + 15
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
        return json.loads(data)

    def screen(self, path):
        fmt, data = self.request('screen')
        pixels = decode_screen(fmt, data)
        Path(path).write_bytes(png(pixels))

    def gesture(self, x0, y0, x1, y1, duration_ms=120):
        if any(type(v) is not int or not 0 <= v < 360 for v in (x0, y0, x1, y1)) or not 40 <= duration_ms <= 5000:
            raise ValueError('Coordinates must be 0..359; duration 40..5000 ms')
        fmt, data = self.request('gesture', x0=x0, y0=y0, x1=x1, y1=y1, duration_ms=duration_ms)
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


def decode_screen(fmt, data):
    if fmt == 'rgb565be-rle':
        if len(data) % 4:
            raise ValueError('Truncated pixel run')
        pixels = bytearray()
        for offset in range(0, len(data), 4):
            n = int.from_bytes(data[offset:offset+2], 'big')
            if not n or len(pixels) + 2*n > SCREEN_BYTES:
                raise ValueError('Invalid pixel run')
            pixels.extend(data[offset+2:offset+4] * n)
        data = bytes(pixels)
    elif fmt != 'rgb565be':
        raise ValueError('Unexpected screen format')
    if len(data) != SCREEN_BYTES:
        raise ValueError('Incomplete screen')
    return data


def png(pixels):
    """Lossless RGB565 conversion, alpha outside the physical round screen."""
    if len(pixels) != SCREEN_BYTES:
        raise ValueError('Expected a 360x360 RGB565 frame')
    rows = bytearray()
    for y in range(360):
        rows.append(0)
        for x in range(360):
            i = (y*360+x)*2
            v = (pixels[i] << 8) | pixels[i+1]
            r, g, b = v >> 11, (v >> 5) & 63, v & 31
            alpha = 255 if (x-179.5)**2 + (y-179.5)**2 <= 180**2 else 0
            rows.extend(((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2), alpha))
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind+data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB',360,360,8,6,0,0,0)) +
            chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--badge', required=True, help='Badge MAC or suffix, e.g. A1:B2')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('status')
    sub.add_parser('motion', help='Compare the live sensor and the last reading delivered to Lua')
    p = sub.add_parser('tilt', help='Temporarily feed an absolute pose to the running motion app')
    p.add_argument('pitch', type=int)
    p.add_argument('roll', type=int)
    p.add_argument('--ms', type=int, default=1000, help='0 to cancel, maximum 5000')
    p=sub.add_parser('network', help='Check Internet access/captive portal from the badge')
    p.add_argument('--url', help='Explicit URL to inspect; redirects are never followed automatically')
    p.add_argument('--data-stdin', action='store_true', help='Explicitly submit a form body from stdin')
    p = sub.add_parser('screen'); p.add_argument('output', type=Path)
    for name in ('tap', 'hold', 'swipe'):
        p = sub.add_parser(name)
        p.add_argument('x', type=int); p.add_argument('y', type=int)
        if name == 'swipe':
            p.add_argument('end_x', type=int); p.add_argument('end_y', type=int)
        p.add_argument('--ms', type=int, default={'tap':120,'hold':800,'swipe':500}[name])
        p.add_argument('--screen', type=Path, help='Save the following screen')
    p = sub.add_parser('logs'); p.add_argument('--seconds', type=float, default=10)
    p = sub.add_parser('capture'); p.add_argument('directory', type=Path)
    p = sub.add_parser('wifi')
    w = p.add_subparsers(dest='wifi_command', required=True)
    w.add_parser('scan')
    p = w.add_parser('join'); p.add_argument('ssid'); p.add_argument('--password-stdin', action='store_true')
    args = parser.parse_args()
    with connection(args.badge) as device:
        client = Client(device)
        if args.command == 'status':
            print(json.dumps(client.status(), indent=2))
        elif args.command in ('motion', 'tilt'):
            if args.command == 'tilt':
                client.request('motion.tilt', pitch=args.pitch, roll=args.roll, ms=args.ms)
                time.sleep(.1)
            motion = client.status().get('motion')
            if motion is None:
                raise RuntimeError('Motion diagnostics require updated badge firmware')
            print(json.dumps(motion, indent=2))
        elif args.command == 'network':
            fields={}
            if args.url: fields['url']=args.url
            if args.data_stdin: fields['body']=sys.stdin.read()
            _, data = client.request('network.probe',**fields)
            print(json.dumps(json.loads(data),indent=2))
        elif args.command == 'screen':
            client.screen(args.output); print(args.output.resolve())
        elif args.command in ('tap','hold','swipe'):
            client.gesture(args.x, args.y, getattr(args,'end_x',args.x), getattr(args,'end_y',args.y), args.ms)
            print('Gesture released. Verify the resulting screen or status.')
            if args.screen:
                client.screen(args.screen); print(args.screen.resolve())
        elif args.command == 'logs':
            if not 0 < args.seconds <= 60:
                parser.error('--seconds must be 0..60')
            print(client.listen(args.seconds))
        elif args.command == 'capture':
            args.directory.mkdir(parents=True, exist_ok=False)
            (args.directory/'status.json').write_text(json.dumps(client.status(),indent=2)+'\n')
            client.screen(args.directory/'screen.png')
            (args.directory/'usb.log').write_text(client.listen(2))
            print(args.directory.resolve())
        elif args.command == 'wifi':
            fields = {}
            if args.wifi_command == 'join':
                fields['ssid'] = args.ssid
                if args.password_stdin:
                    fields['password'] = sys.stdin.readline().rstrip('\r\n')
            _, data = client.request('wifi.'+args.wifi_command, **fields)
            print(data.decode())


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, TimeoutError) as error:
        raise SystemExit(str(error))
