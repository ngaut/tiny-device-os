"""Run after tests/host/build.sh. No hardware or external services."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from scripts.badge_journeys import CASES, run_one
from scripts.journeys.simulator import Disposable


class NativeJourneys(unittest.TestCase):
    def test_disposable_cases(self):
        for name, (group, _) in CASES.items():
            if group != "isolated":
                continue
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                r = Disposable(SimpleNamespace(screens=False, settings=False), Path(tmp), tmp)
                result = run_one(r, name)
                self.assertEqual(result["result"], "PASS", result)

    def test_generated_apps_survive_edit_failure_switch_and_boot(self):
        from scripts.journeys.driver import digest
        from scripts.journeys.fixture import fixture_preview
        from scripts.journeys.pixels import ROOT
        from scripts.update_badge_ui import package
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            r = Disposable(SimpleNamespace(screens=False, settings=False), root, tmp)
            r.name = "fixture-preview"
            (root / ".system-ui").write_bytes(package())
            swatch = (ROOT / "tests/fixtures/preview_swatch.lua").read_text()
            a = "-- jarvis-app " + "a" * 32 + " First\n" + swatch
            b = "-- jarvis-app " + "b" * 32 + " Second\nshow('Second')\n"
            def install(op, previous, code):
                (root / ".candidate").write_text(code)
                r.c.send("candidate " + op + "@" + (digest(previous.encode()) if previous else ""))
                result = r.c.stream.readline().decode().strip()
                r.before = r.c.status()
                return result
            with r.boot():
                self.assertEqual(install("new", "", a), "ok")
                fixture_preview(r)
                self.assertEqual(install("new", a, b), "ok")
                self.assertEqual(install("edit", a, a), "App changed. Open the intended app and try again.")
                self.assertEqual(install("reset", a, ""), "App changed. Open the intended app and try again.")
                self.assertEqual(r.before["active_slot"], 2)
                broken = b + "error('nope')"
                self.assertNotEqual(install("edit", b, broken), "ok")
                edited = b.replace("show('Second')", "show('Updated')")
                self.assertEqual(install("edit", b, edited), "ok")
                self.assertEqual((root / ".jarvis-01").read_text(), a)
                self.assertEqual((root / ".jarvis-02").read_text(), edited)
            with r.boot():
                self.assertEqual(r.before["active_slot"], 2)
                r.grid()
                r.c.gesture(100, 130, 100, 130, 90)
                r.before = r.c.status()
                self.assertEqual(r.before["active_slot"], 1)
                fixture_preview(r)
            with r.boot():
                self.assertEqual(r.before["active_slot"], 1)
                self.assertEqual(install("reset", a, ""), "ok")
                self.assertEqual(r.before["active_slot"], 0)
                self.assertEqual((root / ".jarvis-01").read_text(), a)
                self.assertEqual((root / ".jarvis-02").read_text(), edited)
