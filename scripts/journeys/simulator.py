"""Private, process-local adapter to the native host build. No USB fallback."""

import hashlib
import json
import os
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

from ..finger import validate as validate_trace
from ..update_badge_ui import package, LIB, compact
from ..app_folders import with_folders
from .driver import Runner, digest, require, unchanged
from .pixels import ROOT

from ..checkout_tmp import SIM  # this checkout's build (firmware/ear-voice/tests/host/build.sh)
FIXTURE = ROOT / "tests/fixtures/journey.lua"
PEER = (
    b"local ui=use 'ui' ui.app{view=function() return ui.page{ui.title('Peer app')} end}\n"
)


class JarvisApp:
    """A Jarvis app in Kept slot `slot` that starts at boot, as the badge stores one (app_catalog.c):
    its record (.jarvis-NN, with its -- jarvis-app line) and the startup selection (.launch, its
    identity). Read and written as the app's own code."""
    ID = "a" * 32

    def __init__(self, files, slot=1):
        self.slot = slot
        self.record, self.launch = Path(files) / f".jarvis-{slot:02d}", Path(files) / ".launch"

    def write_bytes(self, code):
        self.record.write_bytes(f"-- jarvis-app {self.ID} Test app\n".encode() + code)
        self.launch.write_text(hashlib.sha256(f"generated:{self.ID}".encode()).hexdigest())

    def write_text(self, code):
        self.write_bytes(code.encode())

    def read_bytes(self):
        return self.record.read_bytes().partition(b"\n")[2]

    def read_text(self):
        return self.read_bytes().decode()

    def exists(self):
        return self.record.exists()


class Simulator:
    def __init__(self, stream, firmware):
        self.stream = stream
        self.firmware = firmware

    def send(self, cmd):
        self.stream.write(cmd.encode() + b"\n")
        self.stream.flush()

    def command(self, cmd):
        self.send(cmd)
        require(self.stream.readline() == b"ok\n", "Simulator command failed")

    def install(self, expected):
        self.send("reload")
        result = int(self.stream.readline())
        require(result == expected, f"UI installer returned {result}, expected {expected}")

    def status(self):
        self.send("status")
        s = with_folders(json.loads(self.stream.readline()))
        s.update(
            badge="simulator",
            firmware_elf_sha256=self.firmware,
            usb_security="host-only",
            voice_phase=0,
            wifi={"networks": []},
        )
        return s

    def hit_map(self):
        self.send("areas")
        return json.loads(self.stream.readline())

    def replay_contact(self, samples):
        """Replay a recorder contact, including its lift or cancellation, on the native simulator."""
        if not isinstance(samples, list) or len(samples) < 2:
            raise ValueError("A complete recorded contact is required")
        previous = -1
        for index, row in enumerate(samples):
            if not isinstance(row, list) or len(row) != 4 or any(type(v) is not int for v in row):
                raise ValueError("Expected [milliseconds, phase, x, y] samples")
            ms, phase, x, y = row
            if index == 0:
                phases = (1,)
            elif index == len(samples) - 1:
                phases = (0, 3)
            else:
                phases = (2,)
            if ms < 0 or ms < previous or phase not in phases or not (0 <= x < 360 and 0 <= y < 360):
                raise ValueError("Invalid recorded contact")
            previous = ms
        if previous - samples[0][0] > 300000:
            raise ValueError("Contact exceeds the recording duration")
        start = time.monotonic()
        for ms, phase, x, y in samples:
            deadline = start + (ms - samples[0][0]) / 1000
            time.sleep(max(0, deadline - time.monotonic()))
            self.command(f"pointer {phase} {x} {y}")

    def request(self, op, **kwargs):
        if op == "screen":
            self.send("screen")
            return "rgb565be", self.stream.read(360 * 360 * 2)
        require(op == "motion.tilt", "Unsupported simulator operation")
        self.command("tilt {pitch} {roll} {ms}".format(**kwargs))

    def trace(self, points):
        self.command("trace " + json.dumps(validate_trace(points), separators=(",", ":")))
        time.sleep(0.20)

    def gesture(self, *g):
        self.command("gesture " + " ".join(map(str, g)))
        time.sleep(0.20)


class Disposable(Runner):
    permit = None

    def connect(self):
        raise RuntimeError("A disposable journey cannot open USB")

    def seed(self, peers=1):
        require(1 <= peers <= 63, "Invalid fixture count")
        self.saved = JarvisApp(self.tmp, peers + 1)          # the Jarvis app follows the USB peers
        self.saved.write_bytes(FIXTURE.read_bytes())
        self.peers = {}
        for n in range(1, peers + 1):
            path = self.tmp / f".peer{n}"
            code = PEER + f"-- peer {n}\n".encode()
            path.write_bytes(code)
            self.peers[path] = code
        (self.tmp / ".system-ui").write_bytes(package())
        shell = compact((LIB / "shell.lua").read_bytes())          # as the release carries it
        self.revision = shell + b"\n-- journey revision\n"
        (self.tmp / ".update").write_bytes(package().replace(shell, self.revision, 1))

    def reload(self):
        start = self.status()
        target = dict(start, ui_hashes=dict(start["ui_hashes"], shell=digest(self.revision)))
        require(target["ui_hashes"] != start["ui_hashes"], "Expected a new UI revision")
        self.c.install(1)
        observed = self.c.status()
        unchanged(target, observed)
        self.before = observed
        self.steps.append("verified new shell revision")

    @contextmanager
    def boot(self, discovery_port=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("JV_")}
        env.update(
            JV_FILES_DIR=str(self.tmp),
            JV_KEY_FILE=str(self.tmp / "key"),
            JV_JOURNEY_IO="network" if discovery_port else "1",
            ASAN_OPTIONS="detect_leaks=0",
            UBSAN_OPTIONS="halt_on_error=1",
        )
        a, b = socket.socketpair()
        a.settimeout(10)
        log = self.out / "simulator.log"
        with a, b, log.open("ab") as f, a.makefile("rwb") as stream:
            proc = subprocess.Popen(
                [str(SIM), "127.0.0.1", str(discovery_port or 1), "-", "0"],
                env=env,
                stdin=b,
                stdout=f,
                stderr=subprocess.STDOUT,
            )
            b.close()
            try:
                self.c = Simulator(stream, digest(SIM.read_bytes()))
                self.queued = None
                time.sleep(0.45)
                self.before = self.c.status()
                self.metrics["simulator_sha256"] = self.c.firmware
                self.metrics.setdefault("boot_ui_sha256", []).append(
                    digest((self.tmp / ".system-ui").read_bytes())
                )
                yield
            finally:
                try:
                    a.shutdown(socket.SHUT_WR)
                    proc.wait(timeout=5)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
            require(proc.returncode == 0, "Native simulator failed. See simulator.log.")

    def allowed(self, action):
        return super().allowed(action) or (
            isinstance(self.c, Simulator) and (action == self.permit or action == "View Trash")
        )

    def commit(self, change, *style, tile=False):
        require(isinstance(self.c, Simulator) and self.permit is None, "Isolated fixture required")
        start = self.status()
        target = change.expected(start)
        self.permit = change.action
        try:
            if tile:
                kept = [a["slot"] for a in start["apps"] if a["folder"] == 1]
                require(change.action == "Run" and len(kept) == 2, "Expected two kept fixtures")
                col = kept.index(change.active)
                self.gesture(100 + 80 * col, 130)
            elif change.action == "home":
                self.c.command("home")
            else:
                self.tap(change.action, *style)
        finally:
            self.permit = None
        # The worker may publish a batch one entry at a time. Only each
        # declared old/new value is legal while waiting for completion.
        end = time.monotonic() + 5
        while True:
            s = self.c.status()
            require(
                all(entry in start["apps"] or entry in target["apps"] for entry in s["apps"])
                and {a["slot"] for a in target["apps"]} <= {a["slot"] for a in s["apps"]}
                and s["active_slot"] in (start["active_slot"], target["active_slot"]),
                "Undeclared catalog transition",
            )
            unchanged(
                dict(
                    start,
                    apps=s["apps"],
                    active_slot=s["active_slot"],
                    app_running=s["app_running"],
                ),
                s,
            )
            if (
                all(s[k] == target[k] for k in ("apps", "active_slot", "app_running"))
                and "storage" not in s["ui_update_busy"]
            ):
                unchanged(target, s)
                self.before = s
                self.steps.append("verified " + change.action)
                break
            require(time.monotonic() < end, "Incomplete " + change.action)
            time.sleep(0.08)
        require(
            all(path.read_bytes() == source for path, source in self.peers.items()),
            "Peer source changed",
        )
        require(
            not self.saved.exists()
            if change.delete
            else self.saved.read_bytes() == FIXTURE.read_bytes(),
            "Unexpected saved source",
        )
