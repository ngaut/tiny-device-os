"""Jarvis's own notes and the kept conversation (server/jarvis/memory.py, turn._remember): what leaves
the conversation is read by the model once more, which writes its notes anew; they stand at the head of
the conversation; the conversation outlives a restart of Jarvis; the user can have it all forgotten."""
import asyncio
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
from jarvis import config, grants, memory, turn  # noqa: E402


def exchange(n, day="Thursday 24 December 2026"):
    return [{"role": "system", "content": f"Live status (mention it only when asked): local time 09:{n:02d} (9:{n:02d} am) CST, {day}; battery 80%."},
            {"role": "user", "content": f"I plan to run the Xiamen marathon, part {n}. " + "word " * 60},
            {"role": "assistant", "content": f"Good plan, part {n}."}]


class Notes(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        cfg = copy.deepcopy(config.DEFAULTS)
        cfg["server"]["memory_file"] = str(self.dir / "memory.json")
        cfg["llm"]["history_tokens"] = 600
        self.asked = []

        async def stream(messages, tools, on_text, stats=None, overrides=None):
            self.asked.append(messages)
            return self.answer, []
        self.answer = "2026-12-24 用户打算跑厦门马拉松，在备赛。"
        self.sess = SimpleNamespace(history=[])
        self.ctx = {"cfg": cfg, "llm": SimpleNamespace(stream=stream), "sessions": {1: self.sess}, "keeps_talk": True}

    async def settle(self):
        for task in list(self.ctx.get("memory_tasks") or ()):
            await task

    async def test_what_leaves_becomes_the_models_notes_at_the_head(self):
        memory.user_set(self.ctx, "name", "Sam")
        for n in range(12):
            turn._remember(self.sess, self.ctx, exchange(n))
        await self.settle()
        self.assertTrue(self.asked, "nothing left the conversation")
        system, user = self.asked[0][0]["content"], self.asked[0][1]["content"]
        self.assertTrue(system.startswith(memory.NOTES_MARK))
        self.assertIn("[09:00 (9:00 am) CST, Thursday 24 December 2026] user: I plan to run", user)   # (with its time)
        self.assertIn("Facts you keep already: name: Sam", user)
        self.assertNotIn("battery", user)                                  # (the status notes themselves stay out)
        head = self.sess.history[0]
        self.assertTrue(memory.is_notes(head))
        self.assertEqual(set(head), {"role", "content"})                   # (nothing the model's service would refuse)
        self.assertIn("厦门马拉松", head["content"])
        self.assertEqual(sum(1 for m in self.sess.history if memory.is_notes(m)), 1)
        self.assertEqual(self.ctx["history"][0], head)
        self.assertLess(sum(turn._tokens(m) for m in self.sess.history), 700)
        # the next cut gives the model its notes so far, and its answer replaces them whole
        self.answer = "2026-12-24 用户备赛厦门马拉松。\n2026-12-25 约了周六长跑。"
        for n in range(12, 24):
            turn._remember(self.sess, self.ctx, exchange(n, "Friday 25 December 2026"))
        await self.settle()
        self.assertTrue(any("Your notes so far:\n2026-12-24 用户打算跑厦门马拉松" in a[1]["content"] for a in self.asked))
        self.assertEqual(memory.notes(self.ctx), self.answer)
        self.assertEqual(sum(1 for m in self.sess.history if memory.is_notes(m)), 1)

    async def test_nothing_worth_a_note_or_a_failure_keeps_the_old_notes(self):
        memory.notes_set(self.ctx, "2026-12-01 old note")
        for answer in ("NOTHING", "", RuntimeError("model unavailable")):
            async def stream(*a, answer=answer, **kw):
                if isinstance(answer, Exception):
                    raise answer
                return answer, []
            self.ctx["llm"] = SimpleNamespace(stream=stream)
            self.assertFalse(await memory.condense(self.ctx, exchange(1)))
            self.assertEqual(memory.notes(self.ctx), "2026-12-01 old note")
        self.assertFalse(await memory.condense(self.ctx, [{"role": "system", "content": "only a status note"}]))

    async def test_the_code_only_guards_their_size(self):
        memory.notes_set(self.ctx, "\n".join(f"2026-12-{d:02d} " + "x" * 300 for d in range(1, 21)))
        kept = memory.notes(self.ctx)
        self.assertLessEqual(len(kept), memory.NOTES_CHARS)
        self.assertTrue(kept.splitlines()[-1].startswith("2026-12-20"))     # (the newest lines stay)
        self.assertTrue(kept.splitlines()[0].startswith("2026-12-1"))

    async def test_turned_off_nothing_is_asked(self):
        self.ctx["cfg"]["llm"]["notes"] = False
        for n in range(12):
            turn._remember(self.sess, self.ctx, exchange(n))
        await self.settle()
        self.assertEqual(self.asked, [])
        self.assertLess(len(self.sess.history), 36)

    async def test_the_conversation_outlives_a_restart(self):
        for n in range(12):
            turn._remember(self.sess, self.ctx, exchange(n))
        await self.settle()
        later = {"cfg": self.ctx["cfg"]}                                   # Jarvis started again
        talk = memory.talk(later)
        self.assertEqual([m["content"] for m in talk], [m["content"] for m in self.sess.history])
        self.assertTrue(memory.is_notes(talk[0]))
        (self.dir / "history.json").write_text("not json")
        self.assertEqual([memory.is_notes(m) for m in memory.talk(later)], [True])   # (its notes are still there)

    async def test_a_test_or_tool_context_never_touches_the_owners_files(self):
        del self.ctx["keeps_talk"]
        for n in range(12):
            turn._remember(self.sess, self.ctx, exchange(n))
        await self.settle()
        self.assertEqual((self.asked, list(self.dir.iterdir())), ([], []))

    async def test_forget_everything_forgets_the_notes_too(self):
        memory.notes_set(self.ctx, "2026-12-01 a note")
        memory.user_set(self.ctx, "name", "Sam")
        self.sess.history = memory.with_notes(self.ctx, exchange(1))
        token = grants.origin.set(("wearer", frozenset()))
        try:
            result = memory.tool(SimpleNamespace(ctx=self.ctx), "memory_forget", {"all": True})
        finally:
            grants.origin.reset(token)
        self.assertEqual(result["forgot"], ["name", "your notes of earlier conversations"])
        self.assertEqual(memory.notes(self.ctx), "")
        self.assertFalse(any(memory.is_notes(m) for m in self.sess.history))
        self.assertNotIn("notes", json.loads((self.dir / "memory.json").read_text()))


if __name__ == "__main__":
    unittest.main()
