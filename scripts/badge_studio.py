"""Local USB mirror for the badge. Opens with this Mac account's owner link; no per-tab approval."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import threading
import time

from scripts.finger import validate as validate_trace
from scripts.badge_screen import decode_screen
from scripts.badge_usb import BadgeAbsent, Client, DebugBusy, connection, keep_online
from scripts.usb_debug_transport import BridgeClosed, ReaderBusy

from scripts.studio_access import Access, OwnerKey

HOST = "127.0.0.1:8766"
HERE = Path(__file__).resolve().parent
SIM = HERE.parent / "output/simulator"
RECORDINGS = SIM / "recordings"
# A busy, paused or reconnecting link: drop this tab's pending gesture and retry. Access never
# depends on the link; the badge's identity is checked again on every frame.
TRANSIENT = (TimeoutError, ReaderBusy, DebugBusy, BridgeClosed, BadgeAbsent,
             BrokenPipeError, ConnectionResetError, ConnectionAbortedError)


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
    elif link == 4 and detail in ("cloud_timeout", "tls_failed", "no_wifi"):
        route = {"cloud_timeout": "Cloud timed out", "tls_failed": "TLS connection failed", "no_wifi": "No Wi-Fi"}[detail]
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
        physical_capture=s.get("physical_touch_capture") is True,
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


class Simulator:
    process = None

    areas = None
    stream = None
    sock = None
    journal = None
    started = 0.0

    def record(self, events):
        """Keep simulated input locally, timestamped, so a session can be replayed exactly."""
        if not events:
            return
        if self.journal is None:
            RECORDINGS.mkdir(parents=True, exist_ok=True)
            self.started = time.monotonic()
            self.journal = open(RECORDINGS / time.strftime("touches-%Y%m%d-%H%M%S.jsonl"), "a", buffering=1)
        ms = round((time.monotonic() - self.started) * 1000)
        for event in events:
            self.journal.write(json.dumps([ms, *event]) + "\n")

    def log(self):
        RECORDINGS.mkdir(parents=True, exist_ok=True)
        return open(RECORDINGS / time.strftime("simulator-%Y%m%d-%H%M%S.log"), "ab")

    def native_frame(self, events, inspect):
        if self.process is None or self.process.poll() is not None:
            if self.stream:
                self.stream.close()
                self.sock.close()
            self.sock, child = socket.socketpair()
            self.sock.settimeout(8)
            self.stream = self.sock.makefile("rwb")
            with child, self.log() as log:
                self.process = subprocess.Popen(
                    [SIM / "StudioSimulator", "127.0.0.1", "1", "-", "0"], stdin=child,
                    stdout=log, stderr=log,
                    env=dict(os.environ, JV_JOURNEY_IO="1", JV_FILES_DIR=str(SIM / "browser-files"),
                             JV_KEY_FILE=str(SIM / "browser-key"), ASAN_OPTIONS="detect_leaks=0"))
        commands = {"p": "pointer", "h": "home", "t": "studio_tilt"}
        try:
            lines = [" ".join(map(str, [commands[cmd], *args])) for cmd,*args in events]
            self.stream.write(("\n".join(lines + (["areas"] if inspect else []) + ["screen"]) + "\n").encode())
            self.stream.flush()
            for _ in lines:
                if self.stream.readline() != b"ok\n":
                    raise RuntimeError("Simulator input failed")
            self.areas = json.loads(self.stream.readline()) if inspect else None
            frame = self.stream.read(259200)
            if len(frame)!=259200:
                raise RuntimeError("Incomplete simulator frame")
            return frame
        except (OSError, ValueError, RuntimeError):
            self.process.kill()
            self.process.wait()
            raise

    def frame(self, events, inspect=False):
        lines = []
        for cmd, *args in events:
            if cmd not in ("t", "p", "h") or len(args) != {"t": 2, "p": 3, "h": 0}[cmd]:
                raise ValueError()
            if any(type(x) is not int or abs(x) > 359 for x in args):
                raise ValueError()
            lines.append(" ".join(map(str, [cmd, *args])))
        self.record(events)
        if (SIM / "StudioSimulator").is_file():
            return self.native_frame(events,inspect)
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

    def send(self, data=b"", status=200, kind="application/octet-stream", info=None, frame=None):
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
            if frame:
                self.send_header("X-Frame", frame)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        assets = {
            "/touch-review.js": ("touch-review.js", "text/javascript"),
            "/": ("index.html", "text/html"),
            "/studio.js": ("studio.js", "text/javascript"),
            "/style.css": ("style.css", "text/css"),
        }
        if self.headers.get("Host") != HOST or self.path not in assets:
            return self.send(status=404)
        name, mime = assets[self.path]
        self.send((HERE / "studio" / name).read_bytes(), kind=mime + "; charset=utf-8")

    def do_POST(self):
        a = self.server.access
        tab = self.headers.get("X-Tab", "")
        if (
            self.headers.get("Host") != HOST
            or self.headers.get("Origin") != "http://" + HOST
            or not re.fullmatch("[a-f0-9]{32}", tab)
        ):
            return self.send(status=403)
        if not a.valid(self.headers.get("X-Session", "")):
            return self.send(status=401)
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
        with a.lock:
            if self.path == "/session":
                return self.send(json.dumps(dict(badge=self.server.badge or "the connected badge")).encode())
            if self.path == "/lock":
                try:
                    self.server.key.lock()
                except OSError:
                    return self.send(status=500)
                print("Locked. Every browser lost access. Run Badge Studio again for a new link.", flush=True)
                return self.send()
            if self.path == "/sim":
                try:
                    inspect = self.headers.get("X-Hit-Areas") == "on"
                    pixels = self.server.sim.frame(events, inspect)
                except Exception:
                    return self.send(status=503)
                return self.send(pixels, info=dict(simulated=True, areas=self.server.sim.areas if inspect else None))
            if self.path != "/usb":
                return self.send(status=404)
            if events and self.headers.get("X-Control") != "on":
                return self.send(status=403)
            recording = self.headers.get("X-Touch-Recording", "")
            capture = None
            if recording:
                if events:
                    return self.send(status=403)
                match = re.fullmatch(r"(start|read|stop)/([1-9][0-9]{0,9})/([0-9]{1,10})", recording)
                if not match or max(int(match[2]), int(match[3])) > 2147483647:
                    return self.send(status=400)
                capture = dict(action=match[1], session=int(match[2]), after=int(match[3]))
            trace = bool(events and isinstance(events[0], list))
            if trace:
                try:
                    validate_trace(events)
                except ValueError:
                    return self.send(status=400)
            elif events and (
                len(events) != 5 or any(type(x) is not int for x in events)
                or not all(0 <= x < 360 for x in events[:4]) or not 40 <= events[4] <= 5000
            ):
                return self.send(status=400)
            if events and not a.fresh(tab, self.headers.get("X-Frame")):
                a.frames.pop(tab, None)
                return self.send(status=412)
            try:
                # Requests queue at the USB owner; the page retries after a long wait.
                with connection(self.server.badge, wait=2) as device:
                    client = Client(device, timeout=10)   # behind an install, show "busy" rather than hang
                    s = client.status()
                    a.observe(s)
                    if events:
                        # After observe(): a restart or another badge has discarded the frame.
                        if not a.take(tab, self.headers.get("X-Frame")):
                            return self.send(status=412)
                        if trace:
                            client.trace(events)
                        else:
                            client.gesture(*events)
                        s = client.status()
                        a.observe(s)
                    info = diagnostics(s)
                    if self.headers.get("X-Hit-Areas") == "on" and info["physical_capture"]:
                        info["areas"] = client.hit_map()
                    if capture:
                        if not info["physical_capture"]:
                            info["capture_error"] = "Recorder firmware required"
                        else:
                            try:
                                fmt, data = client.request("touch.capture", **capture)
                                if fmt != "json":
                                    raise ValueError("Unexpected touch capture response")
                                info["capture"] = json.loads(data)
                                info["capture"]["slot"] = s.get("active_slot", 0)
                                info["capture"]["app_taps"] = s.get("app_taps_queued", 0)
                            except RuntimeError as exc:
                                if str(exc) not in ("recorder busy","recording ended","debug busy"):
                                    raise
                                info["capture_error"] = str(exc)
                    # A resting screen does not change: its last frame stands, and the badge (which
                    # encrypts every byte of a 259 KB frame over USB) is asked for its status alone.
                    resting = s.get("backlight") == 0 and not events and not capture
                    pixels = getattr(self.server, "resting_frame", None) if resting else None
                    if pixels is None:
                        pixels = decode_screen(*client.request("screen"))
                    self.server.resting_frame = pixels if resting else None   # (fresh on waking)
            except PermissionError:
                return self.send(status=409)
            except TRANSIENT:
                a.frames.pop(tab, None)
                return self.send(status=503)
            except Exception:
                a.interrupted()
                return self.send(status=503)
            self.send(pixels, info=info, frame=a.offer(tab))


def link(key):
    return f"http://{HOST}/#key={key}"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--badge", default="", help="Badge ID or suffix (default: any badge this Mac is enrolled on)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--lock", action="store_true", help="Revoke every browser now (works while Studio runs or not)")
    g.add_argument("--link", action="store_true", help="Print the owner link and exit")
    p.add_argument("--no-open", action="store_true", help="Do not open the link in the default browser")
    args = p.parse_args()
    if args.badge and not re.fullmatch(r"(?:[0-9a-fA-F]{2}:?){2,6}", args.badge):
        p.error("Expected a badge ID or suffix")
    key = OwnerKey()
    if args.lock:
        key.lock()
        print("Locked. Every browser lost access. Run Badge Studio again for a new link.")
        return
    url = link(key.get())
    if args.link:
        print(url)
        return

    def show():
        print(f"Badge Studio: {url}", flush=True)
        if not args.no_open:
            subprocess.run(["open", url], check=False)

    try:
        http = ThreadingHTTPServer(("127.0.0.1", 8766), Handler)
    except OSError:
        print("Badge Studio is already running.")
        show()
        return
    with http:
        http.badge = args.badge
        http.key = key
        http.access = Access(key, args.badge)
        http.sim = Simulator()
        threading.Thread(target=keep_online, args=(args.badge,), daemon=True).start()
        show()
        http.serve_forever()


if __name__ == "__main__":
    main()
