"""Jarvis speaking first (server/jarvis/initiative.py) and the model's say in turn-taking ([wait], [quiet]
in server/jarvis/turn.py). Offline: a scripted model, no badge, no server.
    python -m unittest tests.test_initiative"""
import asyncio
import collections
import copy
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis import config, events, initiative, protocol as P, standing, turn   # noqa: E402
import jarvis.gateway                                                            # noqa: E402,F401  (start_turn)
from jarvis.scripts import install                                               # noqa: E402


class Turns(unittest.IsolatedAsyncioTestCase):
    """run_turn with a model that answers `said` (and calls `calls`), as the badge would see it."""

    def setUp(self):
        self.events, self.metrics, self.prompts = [], [], []
        self.sess = SimpleNamespace(history=[], caps={"script"}, state={}, script_hash="", _play_until=0,
                                    audio_left=lambda: 0, flush_audio=AsyncMock())

        async def send(kind, **data):
            self.events.append((kind, data))

        async def phase(value, listen=False):
            self.events.append(("phase", value, "listen") if listen else ("phase", value))

        async def audio(chunk):
            self.events.append(("audio", chunk))
        self.sess.send, self.sess.set_phase, self.sess.send_audio = send, phase, audio

    async def turn(self, text, said, origin="wearer", calls=(), fail=False):
        rounds = []

        async def stream(messages, schemas, on_text, stats):
            self.prompts.append((messages, schemas))
            if fail:
                raise RuntimeError("model unavailable")
            rounds.append(1)
            if calls and len(rounds) == 1:
                return "", [dict(c) for c in calls]
            on_text(said)
            return said, []

        async def synth(sentence):
            self.events.append(("synth", sentence))
            yield sentence.encode()

        ctx = {"cfg": copy.deepcopy(config.DEFAULTS), "asr": None, "llm": SimpleNamespace(stream=stream),
               "tts": SimpleNamespace(synth=synth), "log_turn": lambda s, m: self.metrics.append(m)}
        self.events.clear()
        with patch.object(turn, "live_status", return_value="status"), \
             patch.object(turn.grants, "turn_started", return_value=None), \
             patch.object(turn.scripts, "command_schemas", return_value=[]), \
             patch.object(turn.tools, "execute", AsyncMock(return_value={"ok": True})):
            await asyncio.wait_for(turn.run_turn(self.sess, ctx, text=text, origin=origin), 2)
        return self.metrics[-1]

    def phases(self):
        return [e for e in self.events if e[0] == "phase"]

    def spoken(self):
        return [e for e in self.events if e[0] in ("synth", "audio", P.REPLY)]

    async def test_unfinished_words_wait_unspoken_and_the_rest_joins_them(self):
        m = await self.turn("Remind me to", "[wait]")
        self.assertTrue(m["wait"])
        self.assertEqual(self.spoken(), [], "a [wait] is never spoken")
        self.assertEqual(self.phases()[-1], ("phase", "idle", "listen"), "the badge listens on for the rest")
        self.assertEqual(self.sess.history, [], "a [wait] is no exchange to keep")
        m = await self.turn("call mum at six.", "I will remind you at six.")
        self.assertTrue(m["joined"])
        self.assertEqual(m["transcript"], "Remind me to call mum at six.")
        self.assertEqual(self.prompts[-1][0][-1]["content"], "Remind me to call mum at six.")
        self.assertIn((P.TRANSCRIPT, {"text": "Remind me to call mum at six."}), self.events)
        self.assertIsNone(self.sess.unfinished)

    async def cut(self, text=None, pcm=None, by_speech=True, spoke=False):
        """A wearer's turn that the next words cut while the model (or the transcript) is still on its way."""
        hold = asyncio.Event()

        async def stream(messages, schemas, on_text, stats):
            if spoke:
                on_text("Sure. ")
            await hold.wait()
            return "", []

        async def transcribe(audio):
            self.heard.append(audio)
            if text is None:
                await hold.wait()
            return "Remind me to"

        async def synth(sentence):
            yield sentence.encode()
        ctx = {"cfg": copy.deepcopy(config.DEFAULTS), "asr": SimpleNamespace(transcribe=transcribe),
               "llm": SimpleNamespace(stream=stream), "tts": SimpleNamespace(synth=synth),
               "log_turn": lambda s, m: self.metrics.append(m)}
        with patch.object(turn, "live_status", return_value="status"), \
             patch.object(turn.grants, "turn_started", return_value=None), \
             patch.object(turn.scripts, "command_schemas", return_value=[]):
            self.events.clear()
            task = asyncio.create_task(turn.run_turn(self.sess, ctx, text=text, pcm=pcm))
            for _ in range(20):
                await asyncio.sleep(0)
            self.sess.cut_by_speech = by_speech
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.sess.cut_by_speech = False

    async def test_words_that_go_on_while_jarvis_decides_join_the_ones_before(self):
        self.heard = []
        await self.cut(text="Remind me to")
        self.assertEqual(self.sess.unfinished[0], "Remind me to")
        self.assertEqual(self.sess.history, [], "the cut words wait for the rest, not in the history")
        self.assertNotIn(("phase", "idle"), self.events, "no idle between the cut and the words going on")
        m = await self.turn("call mum at six.", "At six, then.")
        self.assertEqual(m["transcript"], "Remind me to call mum at six.")
        self.heard = []
        await self.cut(pcm=b"\x01\x00" * 8000)                # (cut while still transcribing: the audio waits)
        self.assertEqual(self.sess.unfinished[2], b"\x01\x00" * 8000)
        heard = []

        async def transcribe(audio):
            heard.append(audio)
            return "Remind me to call mum"

        async def stream(messages, schemas, on_text, stats):
            return "", []
        ctx = {"cfg": copy.deepcopy(config.DEFAULTS), "asr": SimpleNamespace(transcribe=transcribe),
               "llm": SimpleNamespace(stream=stream), "tts": SimpleNamespace(synth=None),
               "log_turn": lambda s, m: self.metrics.append(m)}
        with patch.object(turn, "live_status", return_value="status"), \
             patch.object(turn.grants, "turn_started", return_value=None), \
             patch.object(turn.scripts, "command_schemas", return_value=[]):
            await turn.run_turn(self.sess, ctx, pcm=b"\x02\x00" * 8000)
        self.assertEqual(heard, [b"\x01\x00" * 8000 + b"\x02\x00" * 8000], "transcribed as one")
        self.assertTrue(self.metrics[-1]["joined"])

    async def test_noise_that_went_on_leaves_the_words_answered_alone(self):
        self.heard = []
        await self.cut(text="What's on my calendar?")
        m = await self.turn("", "You have nothing today.")          # (a cough: nothing transcribed)
        self.assertTrue(m["joined"])
        self.assertEqual(m["transcript"], "What's on my calendar?", "the words are answered, never dropped")

    async def test_a_turn_already_acting_is_never_cut(self):
        hold = asyncio.Event()

        async def stream(messages, schemas, on_text, stats):
            return "", [{"id": "a", "name": "badge_program", "arguments": "{}"}]

        async def execute(*args):
            await hold.wait()                              # (writing an app: 10 to 30 s)
        ctx = {"cfg": copy.deepcopy(config.DEFAULTS), "asr": None, "llm": SimpleNamespace(stream=stream),
               "tts": SimpleNamespace(synth=None), "log_turn": lambda s, m: self.metrics.append(m)}
        with patch.object(turn, "live_status", return_value="status"), \
             patch.object(turn.grants, "turn_started", return_value=None), \
             patch.object(turn.scripts, "command_schemas", return_value=[]), \
             patch.object(turn.tools, "execute", execute):
            task = asyncio.create_task(turn.run_turn(self.sess, ctx, text="Make me a habit tracker"))
            for _ in range(20):
                await asyncio.sleep(0)
            self.sess.cut_by_speech = True
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.sess.cut_by_speech = False
        self.assertIsNone(getattr(self.sess, "unfinished", None), "its words are no one's to go on from")

    async def test_the_gateway_joins_only_a_start_right_after_the_pause(self):
        from jarvis import gateway
        self.sess.rec, self.sess.listening, self.sess.asking = bytearray(), False, None
        self.sess.script_hash = self.sess.script_note = None
        self.sess.cancel_turn = AsyncMock()
        seen = []

        async def cancel_turn():
            seen.append(self.sess.cut_by_speech)
        self.sess.cancel_turn = cancel_turn
        await gateway.handle(self.sess, {}, {"type": P.TURN, "action": "end"})      # (a short end: idle)
        await gateway.handle(self.sess, {}, {"type": P.TURN, "action": "start"})
        self.sess.turn_ended_at = time.monotonic() - turn.GO_ON_S - 1
        await gateway.handle(self.sess, {}, {"type": P.TURN, "action": "start"})
        self.assertEqual(seen, [True, False], "right after the pause: may go on; later (the key, the name): new")
        started = []

        async def start_turn(sess, ctx, **kw):
            started.append(kw)
        self.sess.unfinished = ("What's on my calendar?", time.monotonic(), None)
        with patch.object(gateway, "start_turn", start_turn):
            await gateway.handle(self.sess, {}, {"type": P.TURN, "action": "end"})  # (a 0 s recording)
        self.assertEqual(len(started), 1, "with words waiting, even a tiny recording answers them")

    async def test_a_cancel_or_a_turn_that_spoke_does_not_join(self):
        self.heard = []
        await self.cut(text="Remind me to", by_speech=False)
        self.assertIsNone(getattr(self.sess, "unfinished", None), "a cancel is not words going on")
        await self.cut(text="Remind me to", spoke=True)
        self.assertIsNone(self.sess.unfinished, "Jarvis had answered: new words are a new turn")

    async def test_a_late_rest_or_a_program_does_not_join(self):
        await self.turn("Remind me to", "[wait]")
        self.sess.unfinished = (self.sess.unfinished[0], time.monotonic() - turn.UNFINISHED_S - 1, None)
        m = await self.turn("What time is it?", "Three.")
        self.assertNotIn("joined", m)
        self.assertEqual(m["transcript"], "What time is it?")
        m = await self.turn("Tell the user hi", "[wait]", origin="program")
        self.assertNotIn("wait", m, "only the wearer's words can be unfinished")

    async def test_wait_with_words_or_a_tool_is_an_answer(self):
        m = await self.turn("Show the time", "[wait] Here it is.")
        self.assertNotIn("wait", m)
        self.assertEqual(m["reply"], "Here it is.")
        m = await self.turn("Show the time", "[wait]",
                            calls=[{"id": "a", "name": "badge_show", "arguments": "{}"}])
        self.assertNotIn("wait", m)

    async def test_a_quiet_moment_shows_nothing_and_keeps_nothing(self):
        m = await self.turn(initiative.PREFIX.format(what="x"), "[quiet]", origin="moment")
        self.assertTrue(m["quiet"])
        self.assertEqual(self.spoken(), [])
        self.assertNotIn(("phase", "thinking"), self.phases(), "no thinking face for a decision to stay quiet")
        self.assertFalse(any(e[0] == P.TRANSCRIPT for e in self.events), "the moment is no caption")
        self.assertEqual(self.sess.history, [])

    async def test_a_moment_that_only_looked_and_said_nothing_is_quiet(self):
        m = await self.turn(initiative.PREFIX.format(what="x"), "", origin="moment",
                            calls=[{"id": "a", "name": "standing_list", "arguments": "{}"},
                                   {"id": "b", "name": "badge_app", "arguments": '{"action": "get", "app_title": "Water"}'}])
        self.assertTrue(m["quiet"])
        self.assertEqual(self.sess.history, [])
        m = await self.turn(initiative.PREFIX.format(what="x"), "", origin="moment",
                            calls=[{"id": "a", "name": "badge_show", "arguments": "{}"}])
        self.assertNotIn("quiet", m, "it changed something: kept")

    def test_the_moment_says_how_long_since_they_talked(self):
        self.assertIn("last talked with them 22 hours ago", initiative.what("back", {"away_min": 540}, 22 * 3600))
        self.assertNotIn("last talked", initiative.what("back", {"away_min": 540}))

    async def test_a_moment_worth_a_word_is_spoken_and_kept(self):
        m = await self.turn(initiative.PREFIX.format(what="x"), "How did the interview go? [listen]",
                            origin="moment")
        self.assertNotIn("quiet", m)
        self.assertEqual(m["reply"], "How did the interview go?")
        self.assertEqual(self.phases()[-1], ("phase", "idle", "listen"))
        self.assertEqual(self.sess.history[-1]["role"], "assistant")
        names = {s["function"]["name"] for s in self.prompts[-1][1]}
        self.assertFalse(names & set(standing.CHANGES), "a moment cannot change the instructions")

    async def test_a_failed_moment_says_nothing(self):
        await self.turn(initiative.PREFIX.format(what="x"), "", origin="moment", fail=True)
        self.assertFalse(any(e[0] == "audio" for e in self.events), "no failure phrase when nobody asked")
        self.assertFalse(any(e[0] == P.ERROR for e in self.events), "no error caption either")


class Moments(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        cfg = copy.deepcopy(config.DEFAULTS)
        cfg["server"]["standing_file"] = str(Path(self.dir.name) / "standing.json")
        self.sess = SimpleNamespace(ws=SimpleNamespace(closed=False), connected_at=1, listening=False,
                                    turn_task=None, id=7, cancel_turn=AsyncMock())
        self.ctx = {"cfg": cfg, "app_dir": Path(self.dir.name), "sessions": {7: self.sess}}
        self.turns = []

        async def start_turn(sess, ctx, text=None, origin=None):
            self.turns.append((text, origin))
        self.patches = [patch("jarvis.gateway.start_turn", start_turn),
                        patch.object(initiative, "SETTLE", 0)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.dir.cleanup()

    async def publish(self, name, data=None):
        events.publish(self.ctx, name, data)
        for _ in range(3):
            await asyncio.sleep(0)
        await asyncio.gather(*list(self.ctx.get("moment_tasks") or ()), *list(self.ctx.get("standing_tasks") or ()),
                             return_exceptions=True)

    async def test_back_after_a_while_and_an_unclaimed_shake_reach_the_model(self):
        await self.publish("back", {"away_min": 300})
        self.assertEqual(len(self.turns), 1)
        text, origin = self.turns[0]
        self.assertEqual(origin, "moment")
        self.assertIn("picked up the badge, unused for 5 hours", text)
        self.assertNotIn("last talked", text, "no turn of theirs yet")
        self.assertIn("[quiet]", text)
        self.ctx["moment_runs"] = collections.deque()
        self.ctx["wearer_turn_at"] = time.time() - 7300
        await self.publish("shake")
        self.assertEqual(self.turns[-1][1], "moment")
        self.assertIn("last talked with them 2 hours ago", self.turns[-1][0])
        self.assertIn("shook the badge", self.turns[-1][0])

    async def test_other_events_and_short_absences_do_not(self):
        for name, data in (("back", {"away_min": 30}), ("back", None), ("tilt_left", None), ("online", None),
                           ("face_down", None), ("badge:back", {"away_min": 300})):
            await self.publish(name, data)
        self.assertEqual(self.turns, [])

    async def test_a_standing_instruction_for_the_event_is_the_users_word(self):
        st = standing.store(self.ctx)
        st.items.append({"id": 1, "text": "Say the battery.", "trigger": {"on": "shake"}, "due": None,
                         "runs": 0, "last": None})
        st.save()
        await self.publish("shake")
        self.assertEqual([o for _, o in self.turns], ["standing"], "the instruction runs, no moment")

    async def test_limits_busy_quiet_hours_and_the_switch(self):
        self.ctx["moment_runs"] = collections.deque([time.time() - initiative.GAP + 60])
        await self.publish("shake")
        self.assertEqual(self.turns, [], f"at least {initiative.GAP} s apart")
        self.ctx["moment_runs"] = collections.deque([time.time() - 3000] * initiative.PER_HOUR)
        await self.publish("shake")
        self.assertEqual(self.turns, [], f"{initiative.PER_HOUR} an hour at most")
        self.ctx["moment_runs"] = collections.deque()
        self.sess.listening = True
        await self.publish("shake")
        self.assertEqual(self.turns, [], "the wearer is talking: that is theirs")
        self.sess.listening = False
        self.ctx["cfg"]["standing"]["quiet"] = "00:00-23:59"
        await self.publish("shake")
        self.assertEqual(self.turns, [], "never in the quiet hours")
        self.ctx["cfg"]["standing"]["quiet"] = ""
        self.ctx["cfg"]["initiative"]["on"] = False
        await self.publish("shake")
        self.assertEqual(self.turns, [], "the switch")
        self.ctx["cfg"]["initiative"]["on"] = True
        self.ctx["sessions"] = {}
        await self.publish("shake")
        self.assertEqual(self.turns, [], "offline: nothing")

    def test_the_shells_back_event_is_published(self):
        self.ctx["sessions"] = {}                       # (no event loop here: no moment is started)
        got = []

        def hear(ctx, ev):
            got.append((ev["name"], ev["data"]))
        events.subscribe(hear)
        try:
            sess = SimpleNamespace(asking=None, widget=None)
            install.handle(sess, self.ctx, {"type": P.SCRIPT_EVENT, "name": "back", "data": {"away_min": 181}})
            install.handle(sess, self.ctx, {"type": P.SCRIPT_EVENT, "name": "back", "data": {"away_min": "x"}})
        finally:
            events.unsubscribe(hear)
        self.assertIn(("back", {"away_min": 181}), got)
        self.assertEqual(sum(1 for n, _ in got if n == "back"), 1)

    def test_the_status_note_names_it(self):
        self.ctx["sessions"] = {}
        events.publish(self.ctx, "back", {"away_min": 200})
        self.assertIn("picked up the badge after a while", events.status_line(self.ctx))


if __name__ == "__main__":
    unittest.main()
