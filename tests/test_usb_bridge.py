"""scripts/usb_bridge.py against a simulated badge on a pseudo-terminal and a stand-in Jarvis (TCP echo):
hello frames, open / data both ways / close, the badge's log lines kept apart, a damaged frame.
Run: .venv-usb/bin/python tests/test_usb_bridge.py"""
import os
import pty
import socket
import sys
import threading
import time
import tty
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))
import serial  # noqa: E402

import usb_bridge as ub  # noqa: E402

fails = 0


def check(what, ok, got=None):
    global fails
    print(("  ✓ " if ok else "  ✗ ") + what + ("" if ok else f"   got {got!r}"))
    fails += not ok


class Badge:
    """The badge's side on the pty master: SLIP frames in, log text and frames out."""

    def __init__(self, fd):
        self.fd, self.frames, self.buf = fd, [], b""
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        de = ub.Deframer(lambda f: self.frames.append(f), lambda _: None)
        while True:
            try:
                data = os.read(self.fd, 4096)
            except OSError:
                return
            de.feed(data)

    def send(self, raw):
        os.write(self.fd, raw)

    def wait(self, type_, cid=None, timeout=3):
        end = time.time() + timeout
        while time.time() < end:
            for f in list(self.frames):
                if f[1:2] == type_ and (cid is None or f[2] == cid) and ub.crc16(f[:-2]) == int.from_bytes(f[-2:], "big"):
                    self.frames.remove(f)
                    return f
            time.sleep(0.01)
        return None


def main():
    with patch.object(ub,'comports',return_value=[SimpleNamespace(device='/dev/badge',serial_number='02:00:00:00:a1:b2')]):
        check('badge selection matches hardware identity',ub.find_port(None,'a1b2')=='/dev/badge' and ub.find_port(None,'c3d4') is None)
    # a stand-in Jarvis: echoes what it gets, upper-cased, and sends a big block on "big"
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    jport = srv.getsockname()[1]

    def serve():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:                  # the test closed it
                return
            def one(c=c):
                while True:
                    d = c.recv(4096)
                    if not d or d == b"eof":
                        break
                    c.sendall(bytes(range(256)) * 40 if d == b"big" else d.upper())
                c.close()
            threading.Thread(target=one, daemon=True).start()
    threading.Thread(target=serve, daemon=True).start()

    master, slave = pty.openpty()
    tty.setraw(master)
    tty.setraw(slave)
    ser = serial.Serial(os.ttyname(slave), 115200, timeout=0.05, write_timeout=2)
    logs = []

    class Log:
        def write(self, s): logs.append(s)
        def flush(self): pass

    bridge = ub.Bridge(ser, Log(), local=("127.0.0.1", jport), cloud="tiny-device-os.vercel.app")
    threading.Thread(target=bridge.run, daemon=True).start()
    badge = Badge(master)

    hello = badge.wait(b"H")
    check("the bridge offers both Jarvises: this Mac's and Cloud's exact TLS host",
          hello and hello[4:-2] == b"local tls:tiny-device-os.vercel.app", hello)
    check("debug tools recognize the bridge command",
          ub.is_bridge_command('.venv-usb/bin/python -u scripts/usb_bridge.py --cloud example.com') and
          not ub.is_bridge_command('python -c scripts/usb_bridge.py') and
          not ub.is_bridge_command('sleep scripts/usb_bridge.py'))
    badge.send(ub.frame(b"D", 6, b"stream from before bridge restart", 47))
    check("restart closes the badge's orphaned stream so it can reconnect", badge.wait(b"C", 6) is not None)
    badge.send(b"I (123) main: hello from the log\n")
    badge.send(ub.frame(b"O", 6, b"tls:elsewhere.example"))
    check("a route the bridge does not offer is closed at once", badge.wait(b"C", 6) is not None)
    badge.send(ub.frame(b"O", 7, b"local"))
    check("open: the bridge reaches this Mac's Jarvis and answers 'A'", badge.wait(b"A", 7) is not None)
    badge.send(b"W (124) half a log li")
    badge.send(ub.frame(b"D", 7, b"hello \xc0\xdb jarvis", 0))
    badge.send(b"ne\n")
    got = badge.wait(b"D", 7)
    check("data both ways, escapes intact, numbered from 0", got is not None and got[3] == 0
          and got[4:-2] == b"HELLO \xc0\xdb JARVIS", got)
    badge.send(ub.frame(b"D", 7, b"big", 1))
    data, seqs, end = b"", [], time.time() + 3
    while len(data) < 256 * 40 and time.time() < end:
        f = badge.wait(b"D", 7, timeout=0.5)
        if f:
            data += f[4:-2]
            seqs.append(f[3])
    check("a 10 KB answer arrives whole, in frames of at most 1 KB numbered on from 1",
          data == bytes(range(256)) * 40 and seqs == list(range(1, len(seqs) + 1)), (len(data), seqs))
    time.sleep(0.2)
    text = "".join(logs)
    check("the badge's log lines go to the log, whole, frames left out",
          "I (123) main: hello from the log\n" in text and "W (124) half a log line\n" in text and "JD" not in text, text)
    badge.send(ub.frame(b"D", 6, b"old connection", 2))
    check("old connection is closed without disturbing the current stream", badge.wait(b"C", 6) is not None and badge.wait(b"D", timeout=0.5) is None)
    badge.send(ub.frame(b"D", 7, b"after", 2))
    check("... without counting it: the next frame (2) still goes through",
          (badge.wait(b"D", 7) or b"")[4:-2] == b"AFTER")
    bad = bytearray(ub.frame(b"D", 7, b"damaged", 3))
    bad[6] ^= 0x01
    badge.send(bytes(bad))
    check("a damaged frame closes the connection ('C' to the badge)", badge.wait(b"C", 7) is not None)
    badge.send(ub.frame(b"O", 8, b"local"))
    check("the next connection opens again", badge.wait(b"A", 8) is not None)
    badge.send(ub.frame(b"D", 8, b"one", 0))
    check("its numbers start again at 0", (badge.wait(b"D", 8) or b"")[4:-2] == b"ONE")
    badge.send(ub.frame(b"D", 8, b"three", 2))
    check("a missing frame (1 skipped) closes the connection", badge.wait(b"C", 8) is not None)
    badge.send(ub.frame(b"O", 9, b"local"))
    badge.wait(b"A", 9)
    badge.send(ub.frame(b"C", 9))
    time.sleep(0.2)
    check("the badge closes it: the bridge drops its Jarvis connection", bridge.sock is None)
    badge.send(ub.frame(b"O", 10, b"local"))
    badge.wait(b"A", 10)
    bridge.close_tcp(tell=True, reason="stale reader", expected=object())
    badge.send(ub.frame(b"D", 10, b"eof", 0))
    check("an upstream EOF closes only its own stream", badge.wait(b"C", 10) is not None)
    history = "".join(logs)
    check("each closure records its observed cause", all(cause in history for cause in (
        "#7 closed: damaged USB frame", "#8 closed: missing USB frame",
        "#9 closed: badge requested close", "#10 closed: TCP peer sent EOF")))
    srv.close()
    print("all passed" if not fails else f"{fails} failed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
