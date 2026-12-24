"""Reminders the badge rings by itself: reminders.lua's schedule in plain Lua, what Jarvis sends it and
does with what it rang (standing.py), and the real shell in the simulator, resting, Jarvis gone."""
import asyncio
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "server")]
from jarvis import events, standing  # noqa: E402
from tests.test_link_rest import LinkRest  # noqa: E402
from tests.test_shell_policy import lua_host  # noqa: E402

NOON = time.mktime((2026, 11, 30, 12, 0, 0, 0, 0, -1))


def item(iid, due, **kw):
    return {"id": iid, "text": "Call Mum", "say": True, "trigger": {"at": due}, "due": due, "runs": 0, "last": None, **kw}


class Schedule(unittest.TestCase):
    def test_the_badges_schedule(self):
        run = subprocess.run([str(lua_host()), str(ROOT / "tests/reminders_lib.lua"), str(ROOT)],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertRegex(run.stdout, r"^ok \d{2,}")

    def test_the_limits_agree(self):
        src = (ROOT / "badge_scripts/lib/reminders.lua").read_text()
        for text in (f"MOST = {standing.ON_BADGE}", f"WORDS = {standing.WORDS_BYTES}", f"OLD = {standing.GRACE * 1000}"):
            self.assertIn(text, src)

    def test_what_the_badge_gets(self):
        d = NOON + 600
        got = standing.for_badge([
            item(1, d), item(2, d + 1, app="Water"), item(3, d + 2, own=True, say=False),
            item(4, d + 3, say=False), item(5, d + 4, say=False, words="Stretch"),
            {"id": 6, "text": "x", "say": True, "trigger": {"on": "shake"}, "due": None}], {}, NOON)
        self.assertEqual([(e["id"], e["words"]) for e in got], [(1, "Call Mum"), (5, "Stretch")])
        self.assertEqual((got[0]["ms"], got[0]["at"], got[0]["time"]), (600000, int(d), "12:10"))

    def test_a_frequent_one_leaves_room_for_the_others(self):
        got = standing.for_badge([item(1, NOON + 300, trigger={"every": 5}),
                                  item(2, NOON + 5 * 86400)], {}, NOON)
        self.assertEqual(len(got), standing.ON_BADGE)
        self.assertEqual(got[-1]["id"], 2)

    def test_quiet_hours_hold_a_reminder_but_not_an_alarm(self):
        night = time.mktime((2026, 12, 1, 5, 0, 0, 0, 0, -1))
        got = standing.for_badge([item(1, night), item(2, night, alarm=True)], {"quiet": "23:00-07:00"}, NOON)
        self.assertEqual([(e["id"], e.get("alarm")) for e in got], [(2, True)])

    def test_long_words_are_cut_between_characters(self):
        words = standing.shown_words(item(1, NOON, text="妈" * 100))
        self.assertLessEqual(len(words.encode()), standing.WORDS_BYTES)
        self.assertTrue(words.endswith("妈…"))


class Running(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sess = SimpleNamespace(id=1, ws=SimpleNamespace(closed=False), connected_at=time.time() - 60, send=AsyncMock(),
                                    shell_up=asyncio.Event(), listening=False, turn_task=None, cancel_turn=AsyncMock())
        self.sess.shell_up.set()
        self.ctx = {"cfg": {"server": {"standing_file": str(Path(tmp.name) / "s.json")}, "standing": {}},
                    "sessions": {1: self.sess}}
        self.st = standing.store(self.ctx)
        self.said = []
        for p in (patch("jarvis.scripts.speak", self.speak), patch.object(events, "publish")):
            p.start()
            self.addCleanup(p.stop)

    async def speak(self, sess, ctx, text):
        self.said.append(text)

    def sent(self):
        return [c.kwargs["data"] for c in self.sess.send.call_args_list]

    async def test_sent_once_until_something_changes(self):
        self.st.items = [item(1, time.time() + 900)]
        await standing.tick(self.ctx)
        await standing.tick(self.ctx)
        self.assertEqual([[e["id"] for e in d["reminders"]] for d in self.sent()], [[1]])
        self.st.items.append(item(2, time.time() + 950))
        await standing.tick(self.ctx)
        standing.on_shell(self.sess)
        await standing.tick(self.ctx)
        self.assertEqual([[e["id"] for e in d["reminders"]] for d in self.sent()], [[1], [1, 2], [1, 2]])

    async def test_what_rang_is_done_and_the_badge_may_forget_it(self):
        due = time.time() - 60.5
        self.st.items = [item(1, due), item(2, due, trigger={"every": 30})]
        at = int(due)
        await standing.on_rang(self.ctx, self.sess, [{"id": 1, "at": at}, {"id": 2, "at": at}, {"id": 9, "at": 5}, "x", {"id": True, "at": 1}])
        self.assertEqual([(it["id"], it["due"]) for it in self.st.items], [(2, due + 1800)])
        self.assertEqual(self.sent()[-1]["took"], [f"1@{at}", f"2@{at}", "9@5"])
        await standing.tick(self.ctx)
        self.assertEqual(self.said, [])

    async def test_it_waits_to_hear_what_rang_before_saying_an_overdue_one(self):
        self.st.items = [item(1, time.time() - 5)]
        self.sess.connected_at = time.time() - 1
        await standing.tick(self.ctx)
        self.assertEqual(self.said, [])
        await standing.on_rang(self.ctx, self.sess, {})          # (an empty Lua table: nothing rang)
        await standing.tick(self.ctx)
        await asyncio.sleep(0)
        self.assertEqual(self.said, ["Call Mum"])

    async def test_an_alarm_is_the_badges_unless_it_never_rings(self):
        self.st.items = [item(1, time.time() - 5, alarm=True)]
        await standing.tick(self.ctx)
        self.assertEqual(self.said, [])
        self.st.items[0]["due"] = time.time() - standing.ALARM_WAIT - 1
        await standing.tick(self.ctx)
        await asyncio.sleep(0)
        self.assertEqual(self.said, ["Call Mum"])

    async def test_a_reminder_that_could_not_be_said_rings(self):
        async def broken(sess, ctx, text):
            raise ConnectionError("no voice")
        with patch("jarvis.scripts.speak", broken):
            self.st.items = [item(1, time.time() - 1)]
            await standing.tick(self.ctx)
            await asyncio.sleep(0.05)
        self.assertEqual([d["ring"]["words"] for d in self.sent() if "ring" in d], ["Call Mum"])

    async def test_a_turn_that_failed_unheard_rings_and_one_heard_does_not(self):
        for m, rings in (({"error": "x"}, 1), ({"error": "x", "first_audio_ms": 9}, 0), ({"first_audio_ms": 9}, 0), (None, 0)):
            self.sess.send.reset_mock()

            async def turn(m=m):
                return m
            self.sess.turn_task = asyncio.create_task(turn())
            standing._ring_if_unsaid(self.ctx, self.sess, item(1, NOON, say=False, words="Stretch"), NOON)
            await asyncio.sleep(0.02)
            self.assertEqual(len([d for d in self.sent() if "ring" in d]), rings, m)

    async def test_the_tool_keeps_words_and_alarms(self):
        add = lambda **a: standing._add(self.st, a)
        self.assertTrue(add(instruction="Tell them to stretch", words="Stretch", in_minutes=5)["added"]["words"])
        self.assertTrue(add(say="Wake up", alarm=True, at="05:00")["added"]["alarm"])
        self.assertFalse(add(instruction="Wake them", alarm=True, at="05:00")["ok"])
        self.assertFalse(add(say="Wake up", alarm=True, on="shake")["ok"])


class OnTheBadge(LinkRest):
    """The real shell and client (test_link_rest's badge), its Jarvis closed after sending the times."""
    async def ring(self, seconds, entry, env=None, stay=False):
        opened = []

        async def send(ws):
            opened.append(ws)
            if len(opened) > 1:                              # (back again: it says nothing new)
                await ws.close()
                return
            await asyncio.sleep(0.6)
            await ws.send_json({"type": "shell_msg", "data": {"reminders": [entry]}})
            if not stay:
                await asyncio.sleep(0.2)
                await ws.close()
        return await self.run_badge(seconds, {"JV_IDLE_CLOSE_MS": "600000", **(env or {})}, on_open=send)

    async def test_it_wakes_a_resting_screen_and_rings_without_jarvis(self):
        entry = {"id": 4, "at": 1797000000, "ms": 4000, "words": "Call Mum", "time": "17:00", "alarm": True}
        _, lines, _ = await self.ring(8, entry, {"JV_STANDBY_AT": "2500"})
        log = "\n".join(lines)
        self.assertIn("reminder: #4 rings on the badge", log)
        dark, woken = log.split("standby: screen off", 1)[1].split("reminder: #4 rings", 1)
        self.assertNotRegex(dark, r"BRIGHTNESS [1-9]")
        self.assertRegex(woken, r"BRIGHTNESS [1-9]")
        self.assertIn("standby: screen on", woken)
        self.assertIn("SOUND ", woken)
        self.assertNotIn("shell error", log)


for name in [n for n in dir(LinkRest) if n.startswith("test_")]:      # (its own tests run in link_rest)
    setattr(OnTheBadge, name, None)
del LinkRest

if __name__ == "__main__":
    unittest.main()
