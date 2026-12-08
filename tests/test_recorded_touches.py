"""Real finger contacts recorded on the badge, replayed through the native simulator's shell and app.

Each tests/fixtures/touches/*.json (made by scripts/touch_fixture.py from badge_debug.py
record-touches) boots its app fresh and replays the contacts in order with their timing; a contact
with "expect" must leave that text on screen. Add a fixture whenever a real finger finds a miss.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest

from scripts.journeys.simulator import Disposable
from scripts.touch_fixture import convert, expectation, validate

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = sorted((ROOT / "tests/fixtures/touches").glob("*.json"))


def replay(r, samples):
    """Send the samples as the kernel would: down, moves and up, with their gaps (capped at 1 s)."""
    last = samples[0][0]
    for ms, phase, x, y in samples:
        time.sleep(min(1.0, (ms - last) / 1000))
        last = ms
        r.c.command(f"pointer {phase} {x} {y}")


class RecordedTouches(unittest.TestCase):
    def test_fixtures_exist_and_are_valid(self):
        self.assertTrue(FIXTURES, "no recorded touch fixtures")
        for path in FIXTURES:
            with self.subTest(fixture=path.name):
                validate(json.loads(path.read_text()))

    def test_a_recording_converts_with_relative_times_and_chosen_checks(self):
        with TemporaryDirectory() as tmp:
            contacts = [dict(contact=1, samples=[[5000, 1, 10, 300], [5100, 0, 10, 301]]),
                        dict(contact=2, samples=[[9000, 1, 70, 330], [9050, 2, 71, 331], [9200, 0, 71, 331]])]
            (Path(tmp) / "contacts.json").write_text(json.dumps(dict(contacts=contacts, lost=0, incomplete=False)))
            n, want = expectation("2=Chariot A1@20,accent")
            fixture = convert(tmp, "tests/fixtures/xiangqi_full.lua", {n: want})
            self.assertEqual(fixture["contacts"][0], dict(samples=[[0, 1, 10, 300], [100, 0, 10, 301]]))
            self.assertEqual(fixture["contacts"][1]["expect"], dict(text="Chariot A1", size=20, fg="accent"))
            with self.assertRaisesRegex(ValueError, "No contact numbered"):
                convert(tmp, "app.lua", {3: want})
            (Path(tmp) / "contacts.json").write_text(json.dumps(dict(contacts=contacts, lost=2)))
            with self.assertRaisesRegex(ValueError, "lost samples"):
                convert(tmp, "app.lua", {})
        with self.assertRaisesRegex(ValueError, "starts down"):
            validate(dict(app="a", contacts=[dict(samples=[[0, 2, 1, 1], [5, 0, 1, 1]])]))

    def test_replays_leave_the_expected_screen(self):
        for path in FIXTURES:
            fixture = validate(json.loads(path.read_text()))
            with self.subTest(fixture=path.name), TemporaryDirectory() as tmp:
                r = Disposable(SimpleNamespace(screens=False, settings=False), Path(tmp), tmp)
                r.seed()
                r.saved.write_text((ROOT / fixture["app"]).read_text())
                with r.boot():
                    time.sleep(1)
                    for i, contact in enumerate(fixture["contacts"], 1):
                        replay(r, contact["samples"])
                        want = contact.get("expect")
                        if want:
                            r.expect(want["text"], want.get("size", 20), want.get("fg", "ink"))


if __name__ == "__main__":
    unittest.main()
