"""notice.py and screens.runs: how the wearer's habits went, worked out on the Mac from the apps the
wearer let it read, with no model call, for the model to judge and bring up when it fits.

    .venv/bin/python -m unittest tests.test_notice
"""
import asyncio
import copy
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis import config, notice, turn  # noqa: E402
from jarvis.scripts import opening, screens as S  # noqa: E402

MEDITATE = {"title": "Meditate", "state": {"minutes": 0, "goal": 10}, "daily": ["minutes"], "history": {"minutes": 7},
            "rows": [{"dots": "minutes >= goal"}, {"chart": "minutes"}]}


class Runs(unittest.TestCase):
    def test_missed_days_count_and_today_so_far(self):
        data = {".day": "2026-12-15", ".h": "2026-12-10 10\n2026-12-11 15\n2026-12-12 5\n2026-12-14 0", "minutes": "5"}
        self.assertEqual(S.runs(MEDITATE, data, "2026-12-15"),            # (the 13th: not opened, so 0 minutes)
                         [{"when": "minutes >= goal", "days": [True, True, False, False, False], "today": False}])

    def test_a_day_saved_and_not_opened_since_is_a_day_kept(self):
        data = {".day": "2026-12-14", ".h": "2026-12-12 12\n2026-12-13 10", "minutes": "11"}
        self.assertEqual(S.runs(MEDITATE, data, "2026-12-15"),
                         [{"when": "minutes >= goal", "days": [True, True, True], "today": None}])

    def test_only_days_back_to_the_first_kept_and_as_many_as_history_keeps(self):
        short = dict(MEDITATE, history={"minutes": 2})
        data = {".day": "2026-12-15", ".h": "2026-12-01 10\n2026-12-14 10", "minutes": "0"}
        self.assertEqual(len(S.runs(short, data, "2026-12-15")[0]["days"]), 2)
        self.assertEqual(S.runs(MEDITATE, {".day": "2026-12-15", "minutes": "3"}, "2026-12-15"), [])   # (no day yet)
        self.assertEqual(S.runs(dict(MEDITATE, rows=[{"chart": "minutes"}]), {".h": "2026-12-14 10"}, "2026-12-15"), [])


class Facts(unittest.TestCase):
    def test_every_habit_with_its_days_for_the_model_to_judge(self):
        runs = [{"when": "minutes >= goal", "days": [True, True, False, False, False], "today": False},
                {"when": "steps >= 8000", "days": [True], "today": None},
                {"when": "pages >= 10", "days": [True] * 20, "today": True}]
        self.assertEqual(notice.facts_of("Habits", runs), [
            "Habits: “minutes >= goal” the last 5 days up to yesterday, oldest first: ✓✓✗✗✗; today so far ✗",
            "Habits: “steps >= 8000” the last 1 days up to yesterday, oldest first: ✓",
            "Habits: “pages >= 10” the last 14 days up to yesterday, oldest first: " + "✓" * 14 + "; today so far ✓"])

    def test_read_once_a_day_and_shown_only_in_the_wearers_turns(self):
        ctx = {"cfg": {}}
        sess = SimpleNamespace(script_hash="abc")
        day = lambda back: time.strftime("%Y-%m-%d", time.localtime(time.time() - back * 86400))   # noqa: E731
        data = {".day": day(0), ".h": f"{day(2)} 0\n{day(1)} 0", "minutes": "0"}
        reads = []

        async def apps(hv):
            reads.append(hv)
            return [("Meditate", MEDITATE, data)]

        async def run():
            with patch.object(opening, "readable_data_apps", apps):
                await notice.tick(ctx, None)                       # (offline: nothing)
                await notice.tick(ctx, sess)
                await notice.store(ctx).task
                await notice.tick(ctx, sess)                       # (read today already)
                return notice.status_line(SimpleNamespace(ctx=ctx))
        line = asyncio.run(run())
        self.assertEqual(len(reads), 1)
        self.assertIn("you may bring one up unasked", line)
        self.assertIn("Meditate: “minutes >= goal” the last 2 days up to yesterday, oldest first: ✗✗; today so far ✗", line)
        with tempfile.TemporaryDirectory() as folder:
            self.only_in_the_wearers_turns(folder)

    def only_in_the_wearers_turns(self, folder):
        cfg = copy.deepcopy(config.DEFAULTS)
        for name in ("standing", "home", "memory", "grants"):
            cfg["server"][f"{name}_file"] = str(Path(folder) / f"{name}.json")
        hv = SimpleNamespace(ctx={"cfg": cfg, "app_dir": Path(folder), "sessions": {}}, state={},
                             sess=SimpleNamespace(caps=set(), state={}))
        for origin, shown in (("wearer", True), ("standing", False), ("program", False)):
            token = turn.grants.origin.set((origin, None))
            try:
                with self.subTest(origin=origin), patch.object(notice, "status_line", return_value="NOTICED"):
                    self.assertEqual("NOTICED" in turn.live_status(hv, set()), shown)
            finally:
                turn.grants.origin.reset(token)

    def test_a_failed_read_waits_before_trying_again(self):
        ctx = {"cfg": {}}

        async def broken(hv):
            raise RuntimeError("badge went away")

        async def run():
            with patch.object(opening, "readable_data_apps", broken), self.assertLogs("jarvis.notice", "ERROR"):
                await notice.tick(ctx, SimpleNamespace(script_hash="abc"))
                await notice.store(ctx).task
            return notice.store(ctx)
        n = asyncio.run(run())
        self.assertIsNone(n.day)
        self.assertGreater(n.retry_at, time.monotonic())


if __name__ == "__main__":
    unittest.main()
