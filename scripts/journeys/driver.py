"""Shared guards, device operations and journey registry."""

from contextlib import contextmanager
import hashlib
from pathlib import Path
import time

from ..finger import validate as validate_trace
from ..badge_screen import decode_screen, png
from ..update_badge_ui import NAMES, LIB, compact
from .pixels import Labels
from .guards import FOOTER_DIALOGS, QUICK, TABS, READ_ACTIONS, PREFERENCES, require, checked_input

CASES = {}


class Skip(Exception):
    pass


def case(name, group="usb"):
    def register(fn):
        CASES[name] = (group, fn)
        return fn

    return register


def digest(source):
    return hashlib.sha256(source).hexdigest()


def cloud_route(s):
    host = s["wifi"].get("jarvis")
    if s["cloud_link"] == 3 and host:
        if s["link_detail"] == host:
            return "wifi"
        if s["link_detail"] == "usb:" + host:
            return "usb"
    return None


def validate(s):
    require(s["usb_security"] == "mutual TLS" and s["shell_running"], "Trusted shell required")
    require(
        not any(
            s[k] for k in ("panel", "finger_down", "key_down", "voice_phase", "ui_update_busy")
        ),
        "Start at Home or in an idle app with panels closed and inputs released",
    )
    for name in NAMES:
        require(
            s["ui_hashes"].get(name) == digest(compact((LIB / (name + ".lua")).read_bytes())),
            "UI mismatch: " + name + ". No gestures sent.",
        )


def unchanged(before, s, *, app_input=False):
    for k in (
        "badge",
        "firmware_elf_sha256",
        "ui_hashes",
        "apps",
        "active_slot",
        "app_running",
        "shell_input_losses",
        "app_taps_rejected",
        "usb_security",
    ):
        require(before[k] == s[k], "Unexpected change: " + k)
    if not app_input:
        require(
            before["app_taps_queued"] == s["app_taps_queued"], "Unexpected tap delivered to app"
        )
    require(
        s["uptime_ms"] >= before["uptime_ms"] and s["shell_running"],
        "Shell stopped or badge rebooted",
    )
    require(before["wifi"]["networks"] == s["wifi"]["networks"], "Saved networks changed")


class Runner:
    def __init__(self, args, out, tmp):
        self.args, self.out, self.tmp = args, out, Path(tmp)
        self.labels = Labels(tmp)
        self.attempt = 1
        self.before = None
        self.last_action = None
        self.last_point = None
        self.input_uncertain = False
        self.queued = None
        self.frame = None
        self.steps = []
        self.metrics = {}

    @contextmanager
    def connect(self):
        from ..badge_usb import Client, connection
        with connection(self.args.badge) as dev:
            self.c = Client(dev)
            yield self.c

    def status(self):
        s = self.c.status()
        unchanged(self.before, s, app_input=self.queued is not None)
        if self.queued is not None:
            require(s["app_taps_queued"] == self.queued, "Unexpected extra app tap")
        require(not s["finger_down"] and not s["key_down"], "Physical input in progress")
        return s

    def until(self, predicate, message, timeout=4):
        end = time.monotonic() + timeout
        while True:
            s = self.status()
            if predicate(s):
                return s
            require(time.monotonic() < end, message)
            time.sleep(0.18)

    def capture(self):
        self.frame = decode_screen(*self.c.request("screen"))
        return self.frame

    def save(self, tag):
        if self.args.screens and self.frame:
            (
                self.out
                / (
                    self.name
                    + (f"-attempt{self.attempt}" if self.attempt > 1 else "")
                    + "-"
                    + tag
                    + ".png"
                )
            ).write_bytes(png(self.frame))

    def expect(self, *pattern, band=(0, 360), timeout=4):
        patterns = [pattern]
        if len(pattern) > 1 and isinstance(pattern[1], tuple):
            patterns = [(pattern[0], size, *pattern[2:]) for size in pattern[1]]
        end = time.monotonic() + timeout
        while True:
            self.capture()
            p = next(
                (
                    point
                    for spec in patterns
                    if (point := self.labels.find(self.frame, *spec, band=band))
                ),
                None,
            )
            if p:
                self.steps.append("saw " + pattern[0])
                self.save(str(len(self.steps)))
                return p
            require(time.monotonic() < end, "Missing rendered label: " + pattern[0])
            time.sleep(0.15)

    def allowed(self, action):
        return action in READ_ACTIONS or (
            self.args.settings and action in PREFERENCES.get(self.name, ())
        )

    def _send(self, g, panel, *, label=None, band=(0, 360), dx=0, drift=0, region=None, trace=None):
        require(not self.input_uncertain, "Previous input result unknown. No further input.")
        g, s = checked_input(self, g, panel, label, band, dx, drift, region)
        self.steps.append(f"gesture {g[0]},{g[1]} to {g[2]},{g[3]} {g[4]}ms")
        self.input_uncertain = True
        if trace is None:
            self.c.gesture(*g)
        else:
            self.metrics.setdefault("finger_traces", []).append(trace)
            self.c.trace(trace)
        if region is not None:
            after = self.c.status()
            unchanged(s, after, app_input=True)
            self.queued = after["app_taps_queued"]
            require(0 <= self.queued - s["app_taps_queued"] <= 1, "Duplicate or reset tap counter")
        self.last_action = label[0] if label else None
        self.last_point = g[:2] if label and g[:2] == g[2:4] else None
        self.input_uncertain = False

    def gesture(self, x, y, ex=None, ey=None, ms=85, *, panel=True):
        self._send((x, y, x if ex is None else ex, y if ey is None else ey, ms), panel)

    def app_gesture(self, g, rect, expected):
        self._send(g, False, region=(rect, expected))

    def app_trace(self, points, rect, expected):
        validate_trace(points, low=60, high=299, max_ms=2500)
        self._send((*points[0][1:], *points[-1][1:], points[-1][0]), False,
                   region=(rect, expected), trace=points)

    def tap(self, *pattern, band=(0, 360), dx=0, drift=0, ms=85):
        self._send((ms,), True, label=pattern, band=band, dx=dx, drift=drift)

    def repeat_footer(self):
        require(
            (self.name, self.last_action) in FOOTER_DIALOGS
            and self.last_point is not None
            and 270 <= self.last_point[1] <= 300,
            "Missing original footer tap",
        )
        self.gesture(*self.last_point)

    def footer(self, word, **kw):
        self.tap(word, 18, "ink", "surface", band=(255, 320), **kw)

    def wake(self):
        if not self.status()["backlight"]:
            self.gesture(180, 10, panel=False)
            self.until(
                lambda s: s["backlight"] > 0 and not s["panel"],
                "Wake tap opened a panel or stayed dark",
            )

    def quick(self):
        self.wake()
        self.gesture(180, 10, 180, 255, 400, panel=False)
        self.expect(*QUICK)

    def grid(self, tab=1):
        self.wake()
        self.gesture(180, 350, 180, 95, 400, panel=False)
        self.expect("Kept", 20, "accent", band=(55, 95))
        if tab != 1:
            self.tap(TABS[tab], 20, band=(55, 95))
            self.expect(TABS[tab], 20, "accent", band=(55, 95))

    def leave(self):
        self.until(lambda s: not s["panel"], "Panel did not close")

    def close(self, grid=False, **kw):
        if grid and self.before["active_slot"]:
            self.tap("Resume", 18, "warn", "surface", band=(255, 320), **kw)
        else:
            self.footer("Close", **kw)
        self.leave()

    def settings(self, network=False):
        self.quick()
        self.footer("Settings")
        self.expect("Settings", 16, "dim", band=(20, 55))
        if network:
            self.tap("Wi-Fi & Jarvis", 22)
            self.expect("Saved networks", 22)

    def return_quick(self, levels=1):
        for _ in range(levels):
            self.footer("Back")
        self.expect(*QUICK)
        self.close()

    def count(self, tab, minimum=1):
        n = sum(app["folder"] == tab for app in self.before["apps"])
        if n < minimum:
            raise Skip(f"Needs {minimum} {TABS[tab]} entries")
        return n

    def details(self):
        self.count(1)
        self.grid()
        self.gesture(100, 130, ms=750)
        self.expect("Remove", 22, "danger")
        self.expect("More", 22)

    def back_to_grid(self):
        self.tap("Kept", 20, "accent", band=(45, 90))
        self.expect("Inbox", 20, band=(55, 95))
        self.close(grid=True)
