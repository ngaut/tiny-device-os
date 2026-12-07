"""Local USB mirror. Approve the visible tab ID from the account running the server."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import socket
import socketserver
import stat
import subprocess
import threading
import time

from scripts.badge_debug import Client, connection, decode_screen

from scripts.studio_access import Access, TrustStore

HOST = "127.0.0.1:8766"
HERE = Path(__file__).resolve().parent
SIM = HERE.parent / "output/simulator"


def diagnostics(s):
    """Allowlist fields. Never send SSIDs, endpoints, app inventory or pairing details."""
    w, m = s.get("wifi", {}), s.get("motion", {})
    detail = s.get("link_detail", "")
    link = s.get("cloud_link")
    route = ""
    if link in (2, 3):
        if detail.startswith("usb:"):
            route = "Cloud via USB"
        elif detail == "usb":
            route = "Local via USB"
        elif detail and detail == w.get("jarvis"):
            route = "Cloud via Wi-Fi"
        elif detail:
            route = "Local network"
    elif link == 4 and detail in ("Cloud timed out", "TLS connection failed", "no Wi-Fi"):
        route = detail
    wifi = {
        "off": "Off",
        "connected": "Connected",
        "joining": "Joining",
        "not here": "Saved network absent",
        "searching": "Searching",
    }.get(w.get("status"), "Unknown")
    motion = {
        k: m[k] for k in ("running", "calibrated", "read_errors", "override_active") if k in m
    }
    sensor = m.get("sensor", {})
    if m.get("running") and 0 <= sensor.get("age_ms", 999) <= 250:
        motion.update(
            {
                k: sensor[k]
                for k in ("pitch", "roll", "yaw", "accel_g", "gyro_dps", "age_ms", "still")
            }
        )
        motion["hz"] = m.get("hz")
    return dict(
        secure=s.get("usb_security") == "mutual TLS",
        battery=s.get("battery_percent"),
        motion=motion,
        wifi=wifi,
        rssi=w.get("rssi") if wifi == "Connected" else None,
        route=route,
        link=link,
        voice=s.get("voice_phase"),
        light=s.get("backlight"),
        heap=s.get("internal_heap_free"),
        psram=s.get("psram_free"),
        uptime=s.get("uptime_ms"),
    )


def owner_socket():
    directory = Path("/tmp") / f"badge-studio-{os.getuid()}"
    directory.mkdir(mode=0o700, exist_ok=True)
    s = directory.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077:
        raise PermissionError("Unsafe authorization socket directory")
    return str(directory / "owner.sock")


class Owner(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        cmd = self.rfile.readline(64).decode("ascii").strip().split()
        with self.server.access.lock:
            try:
                msg = self.command(cmd)
            except Exception:
                msg = "Could not change access. Check Studio permissions and the trusted USB connection."
        self.wfile.write(msg.encode())

    def command(self, cmd):
        a = self.server.access
        if cmd == ["lock"]:
            a.revoke()
            return "Locked. Browser trust revoked."
        if len(cmd) != 2 or cmd[0] not in ("view", "control", "trust-view", "trust-control"):
            return "Invalid command"
        scope, code = cmd
        device = None
        if scope.startswith("trust-"):
            entry = a.pending.get(code)
            if not entry or entry[1] <= time.time():
                return "Unknown or expired tab ID"
            if not entry[2]:
                return "This tab cannot save a browser key. Use a regular profile or temporary approval."
            with connection(self.server.badge) as usb:
                s = Client(usb).status()
                if s.get("usb_security") != "mutual TLS" or not a.matches(s["badge"]):
                    return "Connect the trusted USB badge first."
                device = s["badge"]
        if not a.approve(code, scope.endswith("control"), device):
            return "Unknown or expired tab ID"
        return (
            f"Authorized browser for {self.server.badge} until revoked."
            if device
            else "Authorized tab for 30 minutes."
        )


class Simulator:
    process = None

    def frame(self, events):
        lines = []
        for cmd, *args in events:
            if cmd not in ("t", "p", "h") or len(args) != {"t": 2, "p": 3, "h": 0}[cmd]:
                raise ValueError()
            if any(type(x) is not int or abs(x) > 359 for x in args):
                raise ValueError()
            lines.append(" ".join(map(str, [cmd, *args])))
        if self.process is None or self.process.poll() is not None:
            self.process = subprocess.Popen(
                [SIM / "BrowserSimulator", "127.0.0.1", "1", "-", "0"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=dict(
                    os.environ,
                    JV_FILES_DIR=str(SIM / "browser-files"),
                    JV_KEY_FILE=str(SIM / "browser-key"),
                    ASAN_OPTIONS="detect_leaks=0",
                ),
            )
        self.process.stdin.write(("\n".join(lines + ["f"]) + "\n").encode())
        self.process.stdin.flush()
        pixels = self.process.stdout.read(259200)
        if len(pixels) != 259200:
            raise RuntimeError()
        return pixels


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data=b"", status=200, kind="application/octet-stream", info=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; connect-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.send_header("Referrer-Policy", "no-referrer")
        if info is not None:
            self.send_header("X-Badge", json.dumps(info, allow_nan=False, separators=(",", ":")))
            if self.server.access.frame:
                self.send_header("X-Frame", self.server.access.frame[0])
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        assets = {
            "/identity.js": ("identity.js", "text/javascript"),
            "/": ("index.html", "text/html"),
            "/studio.js": ("studio.js", "text/javascript"),
            "/style.css": ("style.css", "text/css"),
        }
        if self.headers.get("Host") != HOST or self.path not in assets:
            return self.send(status=404)
        name, mime = assets[self.path]
        self.send((HERE / "studio" / name).read_bytes(), kind=mime + "; charset=utf-8")

    def do_POST(self):
        token = self.headers.get("X-Session", "")
        if (
            self.headers.get("Host") != HOST
            or self.headers.get("Origin") != "http://" + HOST
            or not re.fullmatch("[a-f0-9]{64}", token)
        ):
            return self.send(status=403)
        self.connection.settimeout(5)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 16384:
                raise ValueError()
            events = json.loads(self.rfile.read(length))
            if not isinstance(events, list):
                raise ValueError()
        except ValueError:
            return self.send(status=400)
        a = self.server.access
        with a.lock:
            if self.path == "/pair":
                try:
                    return self.send(a.pair(token, events[0] if events else None).encode())
                except ValueError:
                    return self.send(status=429)
            if self.path == "/challenge":
                nonce = a.challenge(token, events[0]) if len(events) == 1 else None
                return self.send(nonce.encode()) if nonce else self.send(status=403)
            if self.path == "/resume":
                if len(events) != 1 or not a.resume(token, events[0]):
                    return self.send(status=403)
            if not a.valid(token):
                can_resume = a.grant and (not a.active or a.remaining() <= 0)
                return self.send(status=401 if can_resume else 403)
            if self.path in ("/session", "/resume"):
                return self.send(
                    json.dumps(
                        dict(
                            control=a.control,
                            badge=self.server.badge,
                            trusted=a.trusted,
                            seconds=None if a.trusted else int(a.remaining()),
                        )
                    ).encode()
                )
            if self.path == "/lock":
                if a.trusted:
                    try:
                        a.revoke()
                    except OSError:
                        return self.send(status=500)
                else:
                    a.clear()
                return self.send()
            if self.path == "/sim":
                try:
                    pixels = self.server.sim.frame(events)
                except Exception:
                    return self.send(status=503)
                return self.send(pixels)
            if self.path != "/usb":
                return self.send(status=404)
            if events and (not a.control or self.headers.get("X-Control") != "on"):
                return self.send(status=403)
            if events and (
                len(events) != 5
                or any(type(x) is not int for x in events)
                or not all(0 <= x < 360 for x in events[:4])
                or not 40 <= events[4] <= 5000
            ):
                return self.send(status=400)
            if events and (
                not a.frame
                or self.headers.get("X-Frame") != a.frame[0]
                or a.frame[1] <= time.time()
            ):
                a.frame = None
                return self.send(status=412)
            try:
                with connection(self.server.badge) as device:
                    client = Client(device)
                    s = client.status()
                    a.observe(s)
                    if events:
                        if not a.valid(token) or a.frame[1] <= time.time():
                            return self.send(status=412)
                        a.frame = None
                        client.gesture(*events)
                        s = client.status()
                        a.observe(s)
                    pixels = decode_screen(*client.request("screen"))
                    info = diagnostics(s)
            except PermissionError:
                a.interrupted()
                return self.send(status=409)
            except Exception:
                a.interrupted()
                return self.send(status=503)
            if not a.valid(token):
                return self.send(status=401 if a.trusted else 403)
            if a.control:
                a.frame = (secrets.token_hex(16), time.time() + 15)
            self.send(pixels, info=info)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--badge")
    g.add_argument("--approve", metavar="TAB_ID")
    g.add_argument("--lock", action="store_true")
    p.add_argument(
        "--control", action="store_true", help="Also allow gesture control in the approved tab"
    )
    p.add_argument(
        "--trust",
        action="store_true",
        help="Remember this browser for the connected badge until revoked. Replaces previous trust.",
    )
    args = p.parse_args()
    if args.trust and not args.approve:
        p.error("--trust requires --approve")
    if args.approve is not None and not re.fullmatch("[a-fA-F0-9]{10}", args.approve):
        p.error("Enter the ID shown in your own Studio tab")
    if args.control and not args.approve:
        p.error("--control requires --approve")
    path = owner_socket()
    if args.lock or args.approve:
        with socket.socket(socket.AF_UNIX) as sock:
            try:
                sock.connect(path)
            except (ConnectionRefusedError, FileNotFoundError):
                if not args.lock:
                    p.error("Start Badge Studio first")
                # Take the listening port to exclude a concurrent startup.
                with ThreadingHTTPServer(("127.0.0.1", 8766), Handler):
                    TrustStore().revoke()
                print("Locked. Browser trust revoked.")
                return
            cmd = (
                "lock"
                if args.lock
                else ("trust-" if args.trust else "")
                + ("control " if args.control else "view ")
                + args.approve.upper()
            )
            sock.sendall((cmd + "\n").encode())
            reply = sock.recv(128).decode()
            print(reply)
            if not reply.startswith(("Locked", "Authorized")):
                raise SystemExit(1)
        return
    if not re.fullmatch(r"(?:[0-9a-fA-F]{2}:?){2,6}", args.badge):
        p.error("Expected a badge ID or suffix")
    with ThreadingHTTPServer(("127.0.0.1", 8766), Handler) as http:
        http.badge = args.badge
        http.access = Access(TrustStore(), args.badge)
        http.sim = Simulator()
        Path(path).unlink(missing_ok=True)
        with socketserver.UnixStreamServer(path, Owner) as admin:
            os.chmod(path, 0o600)
            admin.access = http.access
            admin.badge = http.badge
            threading.Thread(target=admin.serve_forever, daemon=True).start()
            print(f"Open http://{HOST} and approve the tab ID from this Mac account.", flush=True)
            http.serve_forever()


if __name__ == "__main__":
    main()
