"""scripts/log_check.py: what went wrong since the last check, from made-up logs in a temporary
folder. Each log is read from its mark on: the same problem is not told twice, a rotated log is read
from its start, and --peek leaves the mark.

    .venv/bin/python -m unittest tests.test_log_check
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import log_check  # noqa: E402

BADGE = """I (5000) wake_word: ready=1 detections=0 dropped_samples=0 mean_us=0
I (35000) wake_word: ready=1 detections=0 dropped_samples=1600 mean_us=0
E (36000) task_wdt: Task watchdog got triggered.
[before this session] E (36000) task_wdt: Task watchdog got triggered.
I (3000) jarvis: system UI: writable abc
"""
BROKER = """18:56:43 USB session dropped: OSError: Corrupt USB packet (699 bytes)
21:18:21 cannot reach Jarvis at 127.0.0.1:8765 ([Errno 61] Connection refused)
"""
JARVIS = """23:32:12 jarvis.scripts WARNING badge: script refused: load: ux-cut: the text "x" needs more than 2 lines
23:40:00 jarvis.scripts WARNING badge: script error: on touch: [string "kept"]:28: boom
Traceback (most recent call last):
  File "x.py", line 1, in <module>
NameError: name 'Badge' is not defined
"""
TURN = {"time": "2026-12-14 23:32:55", "transcript": "make me a TiDB game", "audio_s": 3,
        "reply": "Sorry, the game couldn't be made.", "tools": [{"name": "badge_program", "ok": False}],
        "total_ms": 71941, "first_audio_ms": 63615}


def kinds(found):
    return {f["kind"]: f["count"] for f in found}


class LogCheck(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.logs = Path(folder.name)
        (self.logs / "badge_usb.log").write_text(BADGE)
        (self.logs / "usb_broker.log").write_text(BROKER)
        (self.logs / "jarvis.log").write_text(JARVIS)
        (self.logs / "turns.jsonl").write_text(json.dumps(TURN) + "\n")
        (self.logs / "usb_corrupt").mkdir()
        wdt = b"E (52530960) task_wdt: Task watchdog got triggered.\r\nE (52530960) task_wdt: CPU 0: script\r\n"
        (self.logs / "usb_corrupt" / "20261214-185643.txt").write_text(
            f"packet -1: {len(wdt)} raw bytes\n{wdt.hex()}\npacket -0: 4 raw bytes\n4a45c3a8\n")

    def test_each_kind_of_trouble_is_named(self):
        found = kinds(log_check.check(self.logs, tape=self.logs / "none.jsonl"))
        # (the log's line, not its replay; and the dump's print on the link)
        self.assertEqual(found["Badge watchdog fired: a core was starved for 5 s (taps and audio stall)"], 2)
        self.assertIn("Wake word lost audio (a \"Jarvis\" can be missed)", found)
        self.assertIn("Badge restarted (a flash, a crash or the power key)", found)
        self.assertIn("USB link corrupted: bytes outside a packet (a raw print on the link?)", found)
        self.assertIn("Jarvis was not running (the badge could not reach it)", found)
        self.assertIn("App refused by the check (ux-cut; the writer retries)", found)
        self.assertIn("An app crashed on the badge", found)
        self.assertIn("Jarvis raised an exception", found)
        self.assertIn("Jarvis told the wearer something failed", found)
        self.assertIn("A tool failed in a turn (badge_program)", found)
        self.assertIn("New corrupt-packet dump (what was on the link)", found)
        self.assertNotIn("Slow turn (over 15 s)", found)                 # (writing an app takes long)

    def test_only_what_is_new_since_the_last_check(self):
        self.assertTrue(log_check.check(self.logs, peek=True, tape=self.logs / "none.jsonl"))
        self.assertTrue(log_check.check(self.logs, tape=self.logs / "none.jsonl"))                       # (peek left the mark)
        self.assertEqual(log_check.check(self.logs, tape=self.logs / "none.jsonl"), [])                  # told once
        with open(self.logs / "jarvis.log", "a") as f:
            f.write("23:50:00 jarvis.scripts WARNING badge: shell error: timer: lib:facekit: too long\n")
        self.assertEqual(list(kinds(log_check.check(self.logs, tape=self.logs / "none.jsonl"))), ["The badge's system shell hit an error"])
        (self.logs / "usb_broker.log").write_text("09:00:00 USB session dropped: TimeoutError: ended\n")   # rotated
        self.assertIn("USB session dropped: TimeoutError: ended", kinds(log_check.check(self.logs, tape=self.logs / "none.jsonl")))

    def test_new_writer_attempts_replay_and_a_regression_is_serious(self):
        tape = self.logs / "writer.jsonl"
        tape.write_text(json.dumps({"request": "a habits app", "outcome": "ok"}) + "\n")
        report = {"counts": {"REGRESSED": 1}, "results": [{"n": 1, "verdict": "REGRESSED", "request": "a habits app",
                                                            "now": "ux-layout: too tall"}]}
        saved = log_check.subprocess.run
        log_check.subprocess.run = lambda *a, **k: type("R", (), {"stdout": json.dumps(report)})()
        self.addCleanup(setattr, log_check.subprocess, "run", saved)
        found = log_check.check(self.logs, tape=tape)
        serious = [f["kind"] for f in found if f["level"] == log_check.HIGH]
        self.assertIn("A recorded app the model got right now fails: the platform broke it (writer_replay)", serious)
        self.assertFalse([f for f in log_check.check(self.logs, tape=tape) if "Writer tape" in f["kind"]])  # (no new: no replay)

    def test_the_models_use_is_counted(self):
        turn = {"time": "2026-12-15 09:00:00", "transcript": "hi", "reply": "Hello.", "total_ms": 900,
                "rounds": [{"ms": 800, "prompt": 3000, "cached": 2400, "out": 20},
                           {"ms": 400, "prompt": 3100, "cached": 3000, "out": 12}]}
        with open(self.logs / "turns.jsonl", "a") as f:
            f.write(json.dumps(turn) + "\n" + json.dumps({"time": "x", "transcript": "old", "rounds": [{"ms": 9}]}) + "\n")
        found = log_check.check(self.logs, tape=self.logs / "none.jsonl")
        self.assertEqual(found.use, {"turns": 2, "calls": 3, "prompt": 6100, "cached": 5400, "out": 32})
        self.assertIn("Model: 2 turns, 3 calls, 6,100 prompt tokens (89% from the provider's cache), 32 out.",
                      log_check.show(found))
        again = log_check.check(self.logs, tape=self.logs / "none.jsonl")
        self.assertEqual(log_check.show(again), "Nothing went wrong in the logs since the last check.")

    def test_a_failed_turn_becomes_a_draft_check_case(self):
        drafts = self.logs / "turn_eval" / "drafts.jsonl"
        log_check.check(self.logs, tape=self.logs / "none.jsonl")
        self.assertFalse(drafts.exists())                                # (an old turn: no status note to replay)
        turn = dict(TURN, time="2026-12-15 20:00:00", transcript="把喝水目标改成十杯", status="Live status: on screen: Water",
                    before=[{"role": "user", "content": "hi"}], reply="抱歉，没能改好。",
                    tools=[{"name": "badge_app", "args": {"action": "change"}, "ok": False}])
        with open(self.logs / "turns.jsonl", "a") as f:
            f.write(json.dumps(turn, ensure_ascii=False) + "\n")
        found = log_check.check(self.logs, peek=True, tape=self.logs / "none.jsonl")
        self.assertIn("draft check case", " ".join(kinds(found)))
        self.assertFalse(drafts.exists())                                # (--peek writes nothing)
        log_check.check(self.logs, tape=self.logs / "none.jsonl")
        log_check.keep_drafts(drafts, [log_check.draft(turn, ["again"])], log_check.Findings(), False)   # (once each)
        kept = [json.loads(line) for line in drafts.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(kept), 1)
        self.assertEqual({k: kept[0][k] for k in ("say", "status", "history", "why")},
                         {"say": "把喝水目标改成十杯", "status": "Live status: on screen: Water",
                          "history": [{"role": "user", "content": "hi"}],
                          "why": ["badge_app failed", "the reply says something failed"]})
        self.assertEqual(kept[0]["did"], [{"name": "badge_app", "args": '{"action": "change"}', "ok": False}])

    def test_what_the_wearer_did_with_apps_is_told(self):
        import sqlite3
        vault = self.logs / "vault.sqlite3"
        db = sqlite3.connect(vault)
        db.execute("CREATE TABLE jarvis_vault (device, digest, app, title, code, allow, first_seen, last_seen_on_badge, gone_at)")
        db.execute("CREATE TABLE jarvis_usage (device, app, opens, last_opened, seconds)")
        db.executemany("INSERT INTO jarvis_vault VALUES ('d', ?, ?, ?, '', '', ?, NULL, NULL)",
                       [("h1", "a1", "Star", 100.0), ("h2", "a1", "Tiny Star", 200.0), ("h3", "a2", "Counter", 300.0)])
        db.executemany("INSERT INTO jarvis_usage VALUES ('d', ?, ?, 0, ?)", [("a1", 1, 296.4), ("a2", 4, 20.0)])
        db.commit()
        check = lambda: log_check.check(self.logs, tape=self.logs / "none.jsonl", vault=vault)
        first = check()
        self.assertEqual(first.apps, {"written": 3, "used": [{"title": "Tiny Star", "opens": 1, "seconds": 296},
                                                             {"title": "Counter", "opens": 4, "seconds": 20}]})
        self.assertIn("Apps: 3 versions written; opened 5 times, 316 s on screen: Tiny Star 296 s, Counter 20 s.",
                      log_check.show(first))
        self.assertEqual(log_check.show(check()), "Nothing went wrong in the logs since the last check.")
        db.execute("UPDATE jarvis_usage SET opens = 5, seconds = 80 WHERE app = 'a2'")
        db.execute("INSERT INTO jarvis_vault VALUES ('d', 'h4', 'a2', 'Counter', '', '', 400.0, NULL, NULL)")
        db.commit()
        self.assertEqual(log_check.show(check()), "Nothing went wrong in the logs since the last check.\n"
                         "Apps: 1 version written; opened 1 time, 60 s on screen: Counter 60 s.")

    def test_nothing_says_so(self):
        log_check.check(self.logs, tape=self.logs / "none.jsonl")
        self.assertIn("Nothing went wrong", log_check.show(log_check.check(self.logs, tape=self.logs / "none.jsonl")))


if __name__ == "__main__":
    unittest.main()
