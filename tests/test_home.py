"""badge_home (server/jarvis/home.py): lines Jarvis puts above the face, plain or filled from a data app
the wearer let it read, on the Mac and with no model turn; and a data app's saved values read as a new
day starts them (screens.state_of), which Home and the reminders watching an app both rely on."""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis import home, protocol as P, tools  # noqa: E402
from jarvis.scripts import screens  # noqa: E402

WATER = {"state": {"glasses": 0, "goal": 8}, "daily": ["glasses"], "history": {"glasses": 7},
         "rows": [{"checks": ["Vitamins", "Stretch"], "key": "morning"}]}


class FakeSess:
    def __init__(self):
        self.sent, self.ws = [], SimpleNamespace(closed=False)

    async def send(self, t, **kw):
        self.sent.append((t, kw))


class Home(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.ctx = {"cfg": {"server": {"home_file": str(Path(self.dir.name) / "home.json")}}}
        self.sess = FakeSess()
        self.hv = SimpleNamespace(ctx=self.ctx, sess=self.sess)
        self.state = AsyncMock(return_value=({"glasses": 3, "goal": 8}, "Water"))

    def tearDown(self):
        self.dir.cleanup()

    async def set(self, args):
        with patch("jarvis.scripts.opening.state_by_title", new=self.state):
            return await home.tool(self.hv, args)

    async def test_lines_filled_and_sent(self):
        r = await self.set({"lines": [{"text": "{glasses}/{goal} glasses", "app": "water", "color": "cyan"},
                                      {"text": "Pills at 9 pm"}]})
        self.assertEqual(r, {"ok": True, "done": "Home shows: 3/8 glasses / Pills at 9 pm"})
        self.assertEqual(self.sess.sent[-1], (P.SHELL_MSG, {"data": {"home": [
            {"text": "3/8 glasses", "rgb": 0x64d2ff}, {"text": "Pills at 9 pm", "rgb": 0xffffff}]}}))
        kept = home.Home(self.ctx["cfg"]["server"]["home_file"]).lines           # (kept across restarts)
        self.assertEqual(kept[0], {"text": "{glasses}/{goal} glasses", "rgb": 0x64d2ff, "app": "Water"})
        self.assertIn("Home shows (badge_home): {glasses}/{goal} glasses (from Water) / Pills at 9 pm",
                      home.status_line(self.hv))
        r = await self.set({"clear": True})
        self.assertEqual(self.sess.sent[-1][1], {"data": {"home": []}})
        self.assertEqual(home.status_line(self.hv), "")

    async def test_what_is_refused(self):
        for args, why in (({"lines": []}, "1 to 2 lines"),
                          ({"lines": [{"text": "a"}, {"text": "b"}, {"text": "c"}]}, "1 to 2 lines"),
                          ({"lines": [{"text": "{cups} cups", "app": "Water"}]}, "cups is not one of Water's names"),
                          ({"lines": [{"text": "{glasses}"}]}, "reads an app's names: give app"),
                          ({"lines": [{"text": "x" * 30}]}, "too long"),
                          ({"lines": [{"text": "a", "color": "plaid"}]}, "a colour is")):
            with self.subTest(why=why):
                r = await self.set(args)
                self.assertFalse(r["ok"])
                self.assertIn(why, r["error"])
        self.assertEqual(self.sess.sent, [])
        unread = AsyncMock(return_value=(None, {"ok": False, "needs_consent": True, "say": "Ask the user"}))
        with patch("jarvis.scripts.opening.state_by_title", new=unread):
            r = await home.tool(self.hv, {"lines": [{"text": "{glasses}", "app": "Water"}]})
        self.assertTrue(r["needs_consent"])

    async def test_filled_again_when_it_may_have_changed(self):
        await self.set({"lines": [{"text": "Pills at 9 pm"}]})
        n = len(self.sess.sent)
        home.later(self.ctx, self.sess, "home")                  # (no app line: nothing to fill again)
        self.assertFalse(self.ctx.get("home_tasks"))
        await self.set({"lines": [{"text": "{glasses} glasses", "app": "Water"}]})
        self.state.return_value = ({"glasses": 5, "goal": 8}, "Water")
        with patch("jarvis.scripts.opening.state_by_title", new=self.state):
            home.later(self.ctx, self.sess, "home")
            await asyncio.gather(*self.ctx["home_tasks"])
            self.assertEqual(self.sess.sent[-1][1]["data"]["home"][0]["text"], "5 glasses")
            sent = len(self.sess.sent)
            await home.tick(self.ctx, self.sess)                 # (the same day: nothing)
            self.assertEqual(len(self.sess.sent), sent)
            home.store(self.ctx).day = "2026-01-01"
            await home.tick(self.ctx, self.sess)                 # (a new day: filled again)
            self.assertEqual(len(self.sess.sent), sent + 1)
        self.assertGreater(sent, n)
        self.state.return_value = (None, {"ok": False, "error": "No app in Kept has that name"})
        with patch("jarvis.scripts.opening.state_by_title", new=self.state):
            self.assertEqual(await home.refresh(self.ctx, self.sess), [])        # (unreadable: left out)
        self.sess.ws.closed = True
        self.assertIsNone(await home.refresh(self.ctx, self.sess))               # (offline: kept for later)

    def test_a_wearer_tool(self):
        self.assertIn("badge_home", tools.WEARER)


class NewDay(unittest.TestCase):
    """Saved yesterday and not opened since: read as screen.lua will read it on opening."""

    def test_daily_names_start_again(self):
        saved = {".day": "2026-12-14", "glasses": "6", "goal": "8", "morning": "Stretch", ".h": "2026-12-13 4"}
        today = screens.state_of(WATER, saved, today="2026-12-14")
        self.assertEqual((today["glasses"], today["morning_done"], today["glasses_yesterday"]), (6, 1, 4))
        tomorrow = screens.state_of(WATER, saved, today="2026-12-15")
        self.assertEqual((tomorrow["glasses"], tomorrow["goal"], tomorrow["glasses_yesterday"]), (0, 8, 6))
        self.assertEqual(tomorrow["morning_done"], 1, "a checklist not in daily keeps its items")
        both = dict(WATER, daily=["glasses", "morning"])
        self.assertEqual(screens.state_of(both, saved, today="2026-12-15")["morning_done"], 0)
        self.assertEqual(screens.state_of(WATER, {"glasses": "2"}, today="2026-12-15")["glasses"], 2,
                         "no day saved: as saved")


if __name__ == "__main__":
    unittest.main()
