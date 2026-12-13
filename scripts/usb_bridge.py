"""The USB bridge: the badge talks to Jarvis over its USB cable instead of Wi-Fi.

  python scripts/usb_bridge.py [--port /dev/cu.usbmodem101] [--jarvis 127.0.0.1:8765] [--cloud HOST]

It offers the badge both Jarvises twice a second: this Mac's own (`local`) and Jarvis Cloud
through the Mac's internet (`tls:<host>`, raw TLS bytes: the badge verifies the certificate and
Cloud identity end to end). The badge picks one by its own setting (Settings → Jarvis) when it
opens a connection. Unplugging restores direct Wi-Fi access. The USB owner (usb_broker.py) runs
this same relay; run this script only to watch the relay in a terminal.
For local screenshots, gestures and status without a server, use scripts/badge.py (status, screen, tap ...).

Frames both ways are SLIP (0xC0 ... 0xC0, 0xDB escapes). A frame, unescaped:
    'J', type, connection id, number, data..., CRC-16/CCITT-FALSE (big-endian) of all before it
  Mac -> badge: 'H' hello (the routes offered, space-separated: "local tls:<host>"), 'A' connected,
                'D' data, 'C' closed
  badge -> Mac: 'O' open a connection on a route ("local" or "tls:<host>"), 'D' data, 'C' close
Data frames are numbered 0, 1, ... 255, 0 ... each way from each connection's start; a missing one
closes the connection rather than leave a gap in Jarvis's byte stream.
Everything the badge sends between frames is its log (logs/badge_usb.log).

Close it before flashing the badge (8-badge-flash): both need the USB port.
"""
import argparse
import binascii
from contextlib import ExitStack
import glob
import os
import socket
import shlex
import sys
import threading
import time

import serial
from serial.tools.list_ports import comports
if __package__:
    from .usb_debug_transport import DebugConnection, DebugRelay, ReaderBusy, claim_reader
else:
    from usb_debug_transport import DebugConnection, DebugRelay, ReaderBusy, claim_reader

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_MAX = 1024
CLOUD_HOST = 'tiny-device-os.vercel.app'   # the badge's default Jarvis Cloud
REST_GRACE = 120          # seconds a badge rests before the relay sleeps


class RestGate:
    """The relay sleeps while the badge does. An open Cloud connection keeps the Jarvis
    instance (and its bill) running though nobody uses the badge. The shell logs
    'standby: screen off' when it rests and 'standby: screen on' when anything wakes it; after
    REST_GRACE seconds of rest the relay stops its hellos and closes the stream, as an unplugged
    cable would, and it resumes as soon as the screen wakes."""
    OFF, ON = b'standby: screen off', b'standby: screen on'

    def __init__(self, grace=REST_GRACE, clock=time.monotonic):
        self.grace, self.clock = grace, clock
        self.since = None          # when the badge started resting; None = awake
        self.line = bytearray()

    def feed(self, data):
        self.line += data
        *lines, rest = self.line.split(b'\n')
        self.line = bytearray(rest[-512:])
        for ln in lines:
            if self.OFF in ln:
                self.resting()
            elif self.ON in ln:
                self.awake()

    def resting(self, already=False):
        """The badge rests (already: found resting, so the grace is over)."""
        if already:
            self.since = self.clock() - self.grace
        elif self.since is None:
            self.since = self.clock()

    def awake(self):
        self.since = None

    def asleep(self):
        return self.since is not None and self.clock() - self.since >= self.grace


def is_bridge_command(command):
    """Recognize this script, including --cloud, before pausing a serial owner."""
    args = shlex.split(command)
    if not args or not os.path.basename(args.pop(0)).lower().startswith('python'):
        return False
    if args and args[0] == '-u':
        args.pop(0)
    return bool(args) and os.path.abspath(args[0]) == os.path.join(ROOT, 'scripts', 'usb_bridge.py')


def crc16(b):
    return binascii.crc_hqx(b, 0xFFFF)


def frame(type_, cid, data=b"", seq=0):
    raw = b"J" + type_ + bytes([cid, seq & 0xFF]) + data
    raw += crc16(raw).to_bytes(2, "big")
    return b"\xc0" + raw.replace(b"\xdb", b"\xdb\xdd").replace(b"\xc0", b"\xdb\xdc") + b"\xc0"


def unescape(b):
    return b.replace(b"\xdb\xdc", b"\xc0").replace(b"\xdb\xdd", b"\xdb")


class Deframer:
    """Splits what the badge sends into frames and log text. A frame starts with 'J' after a 0xC0;
    a 0xC0 that ends something else (log bytes, an empty frame) is taken as a new frame's start."""

    def __init__(self, on_frame, on_log):
        self.on_frame, self.on_log = on_frame, on_log
        self.inside, self.buf = False, bytearray()

    def feed(self, data):
        i = 0
        while i < len(data):
            j = data.find(b"\xc0", i)
            chunk = data[i:] if j < 0 else data[i:j]
            self.buf += chunk
            if j < 0:
                break
            if not self.inside:
                if self.buf:
                    self.on_log(bytes(self.buf))
                self.buf.clear()
                self.inside = True
            elif self.buf[:1] == b"J":
                self.on_frame(unescape(bytes(self.buf)))
                self.buf.clear()
                self.inside = False
            else:                                  # junk or an empty frame: this 0xC0 starts one
                if self.buf:
                    self.on_log(bytes(self.buf))
                self.buf.clear()
            i = j + 1
        if not self.inside and (b"\n" in self.buf or len(self.buf) > 4096):
            self.on_log(bytes(self.buf))
            self.buf.clear()
        if self.inside and len(self.buf) > 4 * DATA_MAX:       # no end in sight: it was not a frame
            self.on_log(bytes(self.buf))
            self.buf.clear()
            self.inside = False


class Bridge:
    def __init__(self, ser, log, local=None, cloud=None):
        """local: this Mac's Jarvis (host, port); cloud: Jarvis Cloud's host. Cloud bytes are carried
        encrypted only: TLS and Cloud authentication stay on the badge."""
        self.ser, self.log = ser, log
        self.routes = {**({"local": local} if local else {}), **({f"tls:{cloud}": (cloud, 443)} if cloud else {})}
        self.hello_data = " ".join(self.routes).encode("ascii")
        self.wlock = threading.Lock()
        self.sock, self.cid = None, None
        self.tx_seq = self.rx_seq = 0          # the next data frame's number, each way
        self.slock = threading.Lock()
        self.alive = True
        self.line = bytearray()
        self.debug = None
        self.paused = threading.Event()        # a test tool cut the Jarvis relay; debugging continues
        self.rest = RestGate()                 # the relay sleeps with the badge (Cloud costs per use)
        self.asleep = False                    # the relay sleeps with the badge (RestGate)

    # ---- hooks for the local tools' relay
    def relay(self, on):
        """Cut or restore the Jarvis relay as an unplugged cable would: no hellos, nothing relayed."""
        if on:
            self.paused.clear()
            self.say("Jarvis relay restored")
        else:
            self.paused.set()
            self.say("Jarvis relay paused by a local test tool")

    def relaying(self):
        """Whether hellos go out now: not paused by a tool, and the badge not long at rest."""
        asleep = bool(self.rest) and self.rest.asleep()
        if asleep != self.asleep:
            self.asleep = asleep
            if asleep:
                self.say(f"badge resting {self.rest.grace} s: the relay sleeps until it wakes")
                self.close_tcp(tell=False, reason="badge resting")
            else:
                self.say("badge awake: the relay resumes")
        return not asleep and not self.paused.is_set()

    def write(self, data):
        with self.wlock:
            self.ser.write(data)

    def say(self, msg):
        stamp = time.strftime("%H:%M:%S")
        print(f"{stamp} {msg}", flush=True)
        self.log.write(f"{stamp} [bridge] {msg}\n")
        self.log.flush()

    # ---- from the badge
    def on_log(self, data):
        if self.debug:
            self.debug.log(data)
        if self.rest:
            self.rest.feed(data)
        self.line += data
        *lines, rest = self.line.split(b"\n")
        for ln in lines:
            self.log.write(ln.decode(errors="replace").rstrip("\r") + "\n")
        self.line = bytearray(rest)
        self.log.flush()

    def on_frame(self, f):
        if f[1:2] in (b'q', b'B', b'R', b'V'):
            if self.debug:
                self.debug.response(f)
            return
        if self.paused.is_set() or self.asleep:
            return
        if len(f) < 6 or crc16(f[:-2]) != int.from_bytes(f[-2:], "big"):
            if self.sock:
                self.close_tcp(tell=True, reason="damaged USB frame")
            return
        type_, cid, seq, data = f[1:2], f[2], f[3], f[4:-2]
        if type_ == b"O":
            self.close_tcp(tell=False, reason="badge opened a new connection")
            self.open_tcp(cid, data.decode("ascii", "replace"))
        elif type_ == b"D":
            with self.slock:
                sock = self.sock if cid == self.cid else None
                missing = bool(sock) and seq != self.rx_seq
                if missing:
                    sock = None
                elif sock:
                    self.rx_seq = (self.rx_seq + 1) & 0xFF
            if missing:
                self.close_tcp(tell=True, reason="missing USB frame")
            elif sock:
                try:
                    sock.sendall(data)
                except OSError as exc:
                    self.close_tcp(tell=True, reason=f"TCP write failed ({exc})", expected=sock)
            else:
                # A restarted bridge has no TCP stream for the badge's old
                # connection. Tell it to reopen instead of silently blackholing
                # voice uploads and leaving the UI stuck in Listening.
                self.write(frame(b"C", cid))
        elif type_ == b"C":
            if cid == self.cid:
                self.close_tcp(tell=False, reason="badge requested close")

    # ---- to Jarvis
    def open_tcp(self, cid, route):
        target = self.routes.get(route)
        if not target:
            self.say(f"the badge asked for {route!r}; this relay offers {' and '.join(self.routes) or 'nothing'}")
            self.write(frame(b"C", cid))
            return
        try:
            sock = socket.create_connection(target, timeout=3)
            sock.settimeout(3)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError as e:
            hint = ": is 3-jarvis-server running?" if route == "local" else ""
            self.say(f"cannot reach Jarvis at {target[0]}:{target[1]} ({e}){hint}")
            self.write(frame(b"C", cid))
            return
        with self.slock:
            self.sock, self.cid = sock, cid
            self.tx_seq = self.rx_seq = 0
        self.write(frame(b"A", cid))
        self.say(f"badge connected to Jarvis {'Cloud' if route != 'local' else 'on this Mac'} (#{cid})")
        threading.Thread(target=self.pump_tcp, args=(sock, cid), daemon=True).start()

    def pump_tcp(self, sock, cid):
        while True:
            try:
                data = sock.recv(DATA_MAX)
            except socket.timeout:
                continue
            except OSError as exc:
                reason = f"TCP read failed ({exc})"
                break
            if not data:
                reason = "TCP peer sent EOF"
                break
            while self.paused.is_set() and self.alive:
                time.sleep(0.05)
            with self.slock:
                if self.sock is not sock:
                    return
                seq, self.tx_seq = self.tx_seq, (self.tx_seq + 1) & 0xFF
            try:
                self.write(frame(b"D", cid, data, seq))
            except (OSError, serial.SerialException) as exc:
                reason = f"USB write failed ({exc})"
                break
        self.close_tcp(tell=True, reason=reason, expected=sock)

    def close_tcp(self, tell, reason="bridge stopped", expected=None):
        with self.slock:
            if expected is not None and self.sock is not expected:
                return
            sock, cid = self.sock, self.cid
            self.sock = self.cid = None
        if sock:
            try:
                sock.close()
            except OSError:
                pass
            self.say(f"connection #{cid} closed: {reason}")
            if tell:
                try:
                    self.write(frame(b"C", cid))
                except (OSError, serial.SerialException):
                    pass

    # ---- loops
    def hello(self):
        while self.alive:
            try:
                if self.relaying():
                    self.write(frame(b"H", 0, self.hello_data))
            except (OSError, serial.SerialException):
                self.alive = False
                break
            time.sleep(0.5)

    def run(self):
        threading.Thread(target=self.hello, daemon=True).start()
        de = Deframer(self.on_frame, self.on_log)
        while self.alive:
            try:
                data = self.ser.read(self.ser.in_waiting or 1)
            except (OSError, serial.SerialException):
                break
            if data:
                de.feed(data)
        self.alive = False
        self.close_tcp(tell=False)


def yield_owner(port):
    """Ask an on-demand USB owner (usb_broker.py) to hand this port to the bridge."""
    try:
        device = DebugConnection(port)
    except OSError:
        return
    try:
        device.control(b'yield', timeout=2)
    except (OSError, RuntimeError):
        pass
    finally:
        device.close()


def find_port(given, badge=None):
    if given:
        return given if os.path.exists(given) else None
    if badge:
        ports=[p.device for p in comports() if
               (p.serial_number or '').replace(':','').lower().endswith(badge)]
        return ports[0] if len(ports)==1 else None
    ports = sorted(glob.glob("/dev/cu.usbmodem*"))
    return ports[0] if ports else None


def jarvis_addr(given):
    if given:
        host, _, port = given.rpartition(":")
        return host or "127.0.0.1", int(port)
    port = 8765
    try:
        import tomllib
        with open(os.path.join(ROOT, "config.toml"), "rb") as f:
            port = int(tomllib.load(f).get("server", {}).get("port", port))
    except (OSError, ValueError, ImportError):
        pass
    return "127.0.0.1", port


class RollingLog:
    """The badge's log: rolls over to badge_usb.log.1 past `limit` bytes, so only the newest is kept."""

    def __init__(self, path, limit):
        self.path, self.limit = path, limit
        self.f = open(path, "a", encoding="utf-8")

    def write(self, text):
        if self.f.tell() + len(text) > self.limit:
            self.f.close()
            os.replace(self.path, self.path + ".1")
            self.f = open(self.path, "a", encoding="utf-8")
        self.f.write(text)

    def flush(self):
        self.f.flush()


def main():
    if __package__:
        from .usb_secure import open_secure
    else:
        from usb_secure import open_secure
    os.umask(0o077)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    device = ap.add_mutually_exclusive_group()
    device.add_argument("--port", help="the badge's USB serial port (default: the first /dev/cu.usbmodem*)")
    device.add_argument("--badge", help="Badge MAC or suffix, e.g. A1:B2; survives port changes")
    ap.add_argument("--jarvis", help="this Mac's Jarvis, host:port (default 127.0.0.1 and config.toml's server port)")
    ap.add_argument("--cloud", default=CLOUD_HOST, metavar="HOST", help=f"Jarvis Cloud's host (default {CLOUD_HOST})")
    a = ap.parse_args()
    if a.badge:
        a.badge=a.badge.replace(':','').lower()
        if len(a.badge)<4 or len(a.badge)>12 or any(c not in '0123456789abcdef' for c in a.badge):
            ap.error('--badge needs 4 to 12 hex digits from the badge MAC')
    if a.cloud and (len(a.cloud)>63 or not all(c.isascii() and (c.isalnum() or c in '.-') for c in a.cloud)):
        ap.error('--cloud must be a host name, without a URL or port')
    local = jarvis_addr(a.jarvis)
    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    log = RollingLog(os.path.join(ROOT, "logs", "badge_usb.log"), 4 * 1024 * 1024)   # (and one older copy)
    print(f"USB bridge to Jarvis on this Mac ({local[0]}:{local[1]}) and Jarvis Cloud ({a.cloud}); "
          "the badge's log: logs/badge_usb.log. Ctrl-C stops it.")
    with ExitStack() as reader:
        serve(a, local, log, reader, open_secure)


def serve(a, local, log, reader, open_secure):
    waiting = False
    reserved = None
    while True:
        port = find_port(a.port,a.badge)
        if port != reserved:
            reader.close()
            reserved = None
            if port:
                try:
                    reader.enter_context(claim_reader(port))
                except ReaderBusy:
                    yield_owner(port)
                    if not waiting:
                        print('Waiting for the other USB reader to finish.', flush=True)
                    waiting = True
                    time.sleep(1)
                    continue
            reserved = port
        if not port:
            if not waiting:
                print("Waiting for the badge on USB (plug it in with a data cable)...", flush=True)
                waiting = True
            time.sleep(1)
            continue
        waiting = False
        try:
            ser = serial.Serial(port, 115200, timeout=0.05, write_timeout=2)
        except (OSError, serial.SerialException) as e:
            print(f"cannot open {port}: {e} (is 8-badge-flash or another bridge using it?)", flush=True)
            time.sleep(2)
            continue
        try:
            secure = open_secure(ser)
        except (OSError,ValueError) as err:
            ser.close()
            print(f"USB locked: {err}",flush=True)
            time.sleep(3)
            continue
        b = Bridge(secure, log, local=local, cloud=a.cloud)
        b.say(f"authenticated badge on {port}")
        try:
            b.debug = DebugRelay(port, b.write, Deframer, frame, crc16, b)
            b.run()
        finally:
            b.alive = False
            if b.debug:
                b.debug.close()
            b.close_tcp(tell=True)
            secure.finish()
            try:
                ser.close()
            except OSError:
                pass
        b.say("badge gone (unplugged or restarted); waiting for it")
        time.sleep(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
