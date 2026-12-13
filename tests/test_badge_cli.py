"""scripts/badge.py, the one badge command: every subcommand parses and shows --help in any Python,
results are JSON on stdout, and each runs the existing tools' code. No device: a fake Client stands
in for the badge, and nothing opens a serial port.

    .venv-usb/bin/python -m unittest tests.test_badge_cli
"""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scripts import badge, badge_debug, send_app_to_inbox, update_badge_ui

ROOT = Path(__file__).resolve().parents[1]
MODULE = badge._module                     # the real loader, for every module but badge_usb
CLI = [sys.executable, str(ROOT / "scripts/badge.py")]
EXPECTED = {"inspect", "flash", "status", "screen", "tap", "hold", "swipe", "key", "logs", "areas", "finger",
            "trace", "capture", "source", "motion", "tilt", "network", "wifi", "jarvis-host", "quiet-voice",
            "record-touches", "ui-install", "app-send", "keep-online"}


def commands():
    ap = badge.parser()
    return ap, ap._subparsers._group_actions[0].choices


class FakeClient:
    KEY_PRESSES = {"click": [120], "double": [80, 120, 80], "hold": [800]}

    def __init__(self):
        self.calls = []

    def status(self):
        return {"apps": [], "panel": False}

    def gesture(self, *args):
        self.calls.append(("gesture", args))

    def key(self, ms):
        self.calls.append(("key", ms))

    def trace(self, points):
        self.calls.append(("trace", points))

    def screen(self, path):
        Path(path).write_bytes(b"png")

    def hit_map(self):
        return {"surface": "home", "boxes": []}

    def listen(self, seconds):
        return "log line\n"

    def request(self, op, **fields):
        self.calls.append((op, fields))
        return "json", json.dumps({"ok": True, "op": op}).encode()


class Commands(unittest.TestCase):
    def test_every_tool_has_a_subcommand(self):
        _, choices = commands()
        self.assertLessEqual(EXPECTED, set(choices))

    def test_help_works_without_pyserial_or_esptool(self):
        # The system Python has neither: --help must not import them (nor re-run under a venv).
        env = dict(os.environ, BADGE_VENV="none")
        self.assertEqual(subprocess.run([*CLI, "--help"], capture_output=True, env=env).returncode, 0)
        _, choices = commands()
        for name in choices:
            with self.subTest(command=name):
                done = subprocess.run(["python3", str(ROOT / "scripts/badge.py"), name, "--help"],
                                      capture_output=True, text=True, env=env, cwd="/")
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn("usage: badge.py " + name, done.stdout)
        done = subprocess.run(["python3", str(ROOT / "scripts/badge.py"), "wifi", "join", "--help"],
                              capture_output=True, text=True, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_old_tools_still_parse(self):
        for script in ("badge_debug.py", "update_badge_ui.py", "send_app_to_inbox.py"):
            with self.subTest(script=script):
                done = subprocess.run([sys.executable, str(ROOT / "scripts" / script), "--help"],
                                      capture_output=True, text=True)
                self.assertEqual(done.returncode, 0, done.stderr)

    def test_options_before_or_after_the_command(self):
        ap, _ = commands()
        self.assertEqual(ap.parse_args(["--badge", "a1b2", "status"]).badge, "a1b2")
        self.assertEqual(ap.parse_args(["status", "--badge", "a1b2"]).badge, "a1b2")
        self.assertEqual(ap.parse_args(["status"]).badge, "")
        self.assertEqual(ap.parse_args(["--port", "/dev/x", "inspect"]).port, "/dev/x")
        self.assertEqual(ap.parse_args(["inspect", "--port", "/dev/x"]).port, "/dev/x")
        self.assertTrue(ap.parse_args(["flash", "--skip-backup"]).skip_backup)
        self.assertFalse(ap.parse_args(["flash"]).skip_backup)


class Rerun(Exception):
    pass


class Venvs(unittest.TestCase):
    def test_a_missing_module_reruns_under_its_venv_once(self):
        with mock.patch.object(badge.importlib.util, "find_spec", return_value=None), \
             mock.patch.object(badge.os.path, "exists", return_value=True), \
             mock.patch.object(badge.os, "execv", side_effect=Rerun) as execv, \
             mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BADGE_VENV", None)
            with self.assertRaises(Rerun):                 # (execv never returns)
                badge.need("esptool", "inspect")
            python = execv.call_args[0][0]
            self.assertTrue(python.endswith(".venv-flash/bin/python"))
            self.assertEqual(os.environ["BADGE_VENV"], ".venv-flash")
            with self.assertRaisesRegex(SystemExit, "7-badge-inspect.command"):
                badge.need("esptool", "inspect")          # already re-run: explain, never loop

    def test_usb_commands_prefer_the_usb_venv(self):
        self.assertEqual(badge.VENVS["serial"][0], ".venv-usb")


class Results(unittest.TestCase):
    """Each command through badge.main with a fake connection: JSON on stdout, progress elsewhere."""

    def run_cli(self, *argv, client=None):
        client = client or FakeClient()
        usb = mock.Mock()
        usb.connection.return_value = contextlib.nullcontext(object())
        usb.Client.return_value = client
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(badge, "need"), \
             mock.patch.object(badge, "_module", side_effect=lambda n: usb if n == "badge_usb" else MODULE(n)), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            badge.main(list(argv))
        return out.getvalue(), err.getvalue(), client

    def test_status_is_json(self):
        out, _, _ = self.run_cli("status")
        self.assertEqual(json.loads(out), {"apps": [], "panel": False})

    def test_tap_reports_release_and_screen(self):
        with tempfile.TemporaryDirectory() as d:
            shot = Path(d) / "after.png"
            out, _, client = self.run_cli("tap", "180", "200", "--screen", str(shot))
            self.assertEqual(json.loads(out), {"released": True, "screen": str(shot.resolve())})
            self.assertEqual(client.calls, [("gesture", (180, 200, 180, 200, 120))])

    def test_key_double_is_home(self):
        out, _, client = self.run_cli("key", "double")
        self.assertEqual(json.loads(out)["ms"], [80, 120, 80])
        self.assertEqual(client.calls, [("key", [80, 120, 80])])

    def test_finger_keeps_its_seed_and_path(self):
        out, err, client = self.run_cli("finger", "180", "180", "--seed", "5")
        result = json.loads(out)
        self.assertEqual(result["seed"], 5)
        self.assertIn("Seed 5", err)
        self.assertEqual(client.calls, [("trace", result["points"])])

    def test_logs_are_text(self):
        out, _, _ = self.run_cli("logs", "--seconds", "1")
        self.assertEqual(out, "log line\n\n")

    def test_logs_bounds_before_connecting(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.run_cli("logs", "--seconds", "61")

    def test_wifi_reply_is_json(self):
        out, _, client = self.run_cli("wifi", "scan")
        self.assertEqual(json.loads(out), {"ok": True, "op": "wifi.scan"})
        self.assertEqual(client.calls, [("wifi.scan", {})])

    def test_app_send_reuses_the_inbox_tool(self):
        with tempfile.TemporaryDirectory() as d:
            app = Path(d) / "Clock.lua"
            app.write_text("return {}\n")
            with mock.patch.object(send_app_to_inbox, "install", return_value=(3, "ab" * 32)) as install:
                out, _, _ = self.run_cli("app-send", str(app))
            self.assertEqual(json.loads(out), [dict(file=str(app), slot=3, sha256="ab" * 32, replaced=False)])
            self.assertEqual(install.call_args[0][1:], ("Clock", b"return {}\n"))
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.run_cli("app-send", "--slot", "2", "x.lua")              # --slot needs --replace

    def test_ui_install_reuses_the_installer(self):
        with mock.patch.object(update_badge_ui, "update", return_value="cd" * 32) as update:
            out, _, _ = self.run_cli("ui-install", "--badge", "a1b2")
        self.assertEqual(json.loads(out), {"installed": True, "sha256": "cd" * 32})
        update.assert_called_once_with("a1b2", False)

    def test_the_old_tool_prints_as_before(self):
        ap = __import__("argparse").ArgumentParser()
        badge_debug.add_commands(ap.add_subparsers(dest="command", required=True))
        lines = []
        badge_debug.run(ap.parse_args(["tap", "10", "20"]), FakeClient(), say=lines.append)
        self.assertEqual(lines, ["Gesture released. Verify the resulting screen or status."])


if __name__ == "__main__":
    unittest.main()
