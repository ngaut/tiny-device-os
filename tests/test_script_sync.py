"""Reconnect behavior shared by local and cloud Jarvis."""
import asyncio
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis import scripts


class Sync(unittest.IsolatedAsyncioTestCase):
    """On connect Jarvis learns what the badge runs and syncs the libraries; it never sends an app."""
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.ctx = {"cfg": {"server": {"scripts_dir": directory.name}}}
        self.badge = SimpleNamespace(script_hash=scripts.sha("old"), files={}, programs={})
        self.libs = self.enterContext(patch.object(scripts.install, "sync_files", return_value=None))
        self.send_app = scripts.push
        self.push = self.enterContext(patch.object(scripts.install, "push"))

    async def sync(self):
        await scripts.sync(self.badge, self.ctx)

    async def test_never_sends_an_app(self):
        for note in (None, "generated", "local app", "parked"):
            self.badge.script_note = note
            await self.sync()
        self.assertEqual(self.libs.await_count, 4)
        self.push.assert_not_awaited()

    async def test_learns_a_kept_revision(self):
        app = "-- jarvis-app " + "a" * 32 + " Song\nshow('Song')\n"
        scripts.remember_revision(self.ctx, app)
        self.badge.script_hash, self.badge.script_note = scripts.sha(app), "generated"
        await self.sync()
        self.assertEqual(self.badge.programs, {scripts.sha(app): app})

    async def test_explicit_stop(self):
        self.badge.node = self.badge.device = "badge"
        self.badge.nonces = ("client", "server")
        self.badge.send = AsyncMock()
        self.ctx["devices"] = SimpleNamespace(key_for=lambda _: "test")
        self.assertTrue(await self.send_app(self.badge, self.ctx, "", command="reset"))
        self.badge.send.assert_awaited_once()
        self.assertEqual(self.badge.send.await_args.kwargs["code"], "")
        self.assertEqual(self.badge.send.await_args.kwargs["name"], "reset")

    async def test_cancel_only_current_question(self):
        self.badge.send = AsyncMock()
        with patch.object(scripts.widgets, "_home_node", return_value=self.badge), \
             patch.object(scripts.widgets, "_shell_ready", new_callable=AsyncMock):
            waiting = asyncio.create_task(scripts.ask(None, {"questions": [
                {"question": "Continue?", "options": ["Yes", "No"]}],
                "words": {"cancel": "Cancel", "sent": "Sent", "failed": "Not sent, tap again"}}))
            await asyncio.sleep(0)
            q = self.badge.asking
            for wid in (q.widget_id - 1, q.widget_id):
                scripts.handle(self.badge, self.ctx, {"type": "script_event", "name": "widget_closed",
                               "data": {"id": wid, "why": "cancel"}})
                if wid != q.widget_id:
                    self.assertTrue(q.came.empty())
            result = await asyncio.wait_for(waiting, 1)
        self.assertTrue(result["cancelled"])
        self.assertIsNone(self.badge.asking)
        self.assertIsNone(self.badge.widget)


class ProgramOwnership(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from jarvis.badge import Badge
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.llm = SimpleNamespace(stream=AsyncMock(return_value=("```lua\nshow('Ready')\n```", [])))
        self.ctx = {"cfg": {"server": {"scripts_dir": directory.name}}, "llm": self.llm}
        self.on_screen = "show('Keep me')"     # an app the badge runs that Jarvis did not write
        self.sess = SimpleNamespace(script_hash="", script_note=None, files={})
        self.badge = Badge(self.ctx, self.sess)
        self.install = self.enterContext(patch.object(scripts.install, "try_on", new=AsyncMock(return_value=None)))
        self.enterContext(patch.object(scripts.writer, "program_libraries", return_value={}))
        self.enterContext(patch.object(scripts.install, "check", return_value=None))
        self.enterContext(patch.object(scripts.writer, "lint", return_value=None))
        self.enterContext(patch.object(scripts.grants, "set_program"))
        self.enterContext(patch.object(scripts.grants, "recorded", return_value=set()))

    async def test_local_app_blocks_reset_and_edit_without_model_or_write(self):
        self.sess.script_note = "local app"
        for kw in (dict(reset=True), dict(action="edit")):
            result = await scripts.write(self.badge, "make chess", **kw)
            self.assertEqual(result["error"], scripts.LOCAL_APP_ACTIVE)
            self.assertFalse(result["retryable"])
        self.llm.stream.assert_not_awaited()
        self.install.assert_not_awaited()

    async def test_new_app_replaces_a_local_app_naming_it(self):
        # The badge stops the local app (it stays in Kept) only for a request naming the app it runs.
        self.sess.script_note, self.sess.script_hash = "local app", "a" * 64
        result = await scripts.write(self.badge, "make chess")
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.install.await_args.kwargs["command"], "new@" + "a" * 64)
        self.assertEqual(self.install.await_args.kwargs["target"], ("a" * 64, "local app"))

    async def test_local_launch_during_generation_never_installs(self):
        async def generate(*args, **kwargs):
            self.sess.script_note = "local app"
            return "```lua\nshow('Ready')\n```", []
        self.llm.stream.side_effect = generate
        result = await scripts.write(self.badge, "make chess")
        self.assertFalse(result["ok"])
        self.assertEqual(self.llm.stream.await_count, 1)
        self.install.assert_not_awaited()

    async def test_native_rejection_stops_retries_and_rollback(self):
        self.install.return_value = scripts.LOCAL_APP_ACTIVE
        result = await scripts.write(self.badge, "make chess")
        self.assertFalse(result["retryable"])
        self.assertEqual(self.llm.stream.await_count, 1)
        self.assertEqual(self.install.await_count, 1)

    async def test_program_error_still_retries_and_saves_success(self):
        self.install.side_effect = ["bad script: unknown function", None]
        result = await scripts.write(self.badge, "make chess")
        self.assertTrue(result["ok"])
        self.assertEqual(self.llm.stream.await_count, 2)
        self.assertEqual(self.install.await_count, 2)
        self.assertIn("Ready", self.install.await_args.args[2])

    async def test_a_late_answer_for_the_same_app_is_success_not_a_changed_app(self):
        # The badge answered after Jarvis stopped waiting (6.1 s to commit an animation): its hello
        # names the app Jarvis just sent, so that is the app, not the wearer switching.
        async def late(sess, ctx, code, **kw):
            self.sess.script_hash = scripts.sha(code)
            return "the badge did not answer"
        self.install.side_effect = late
        result = await scripts.write(self.badge, "an animation")
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.llm.stream.await_count, 1)               # no second, needless try

    async def test_the_badge_shows_what_the_writer_says_it_is_doing(self):
        self.sess.send = AsyncMock()
        self.install.side_effect = ['load: ux-layout: the texts "a" and "b" overlap; give each its own line. After: start',
                                    "on touch: attempt to index a nil value", None]
        answers = iter(["```lua\nshow('Ready')\n```", "让文字放得下\n```lua\nshow('Ready')\n```",
                        "```lua\nshow('Ready')\n```"])
        async def writes(messages, tools, on_text, *a, **kw):           # (a writer takes a while; its words stream)
            text = next(answers)
            for piece in text.splitlines(True):
                on_text(piece)
                await asyncio.sleep(0.01)
            return text, []
        self.llm.stream.side_effect = writes
        result = await scripts.write(self.badge, "做一个测验", language="简体中文", caption="正在写测验")
        await asyncio.sleep(0.02)
        self.assertTrue(result["ok"])
        captions = [c.kwargs["data"]["caption"] for c in self.sess.send.await_args_list]
        self.assertEqual(captions[0], "正在写测验")                           # (the caption the model gave)
        self.assertLess(captions.index("正在写测验 (2)"), captions.index("让文字放得下 (2)"))   # (the writer's own line for its fix)
        self.assertEqual(captions[-2], "正在写测验 (3)")                      # (it gave none: the caption, and which try)
        self.assertEqual(captions[-1], "")                                    # (nothing left on the badge after)
        system = self.llm.stream.await_args.args[0][0]["content"]
        self.assertIn("in 简体中文", system)
        told = [m["content"] for m in self.llm.stream.await_args.args[0] if m["role"] == "user"]
        self.assertTrue(any("ux-layout" in t and "answers left" in t for t in told), told)   # (what the badge said of its try)

    async def test_the_writers_answer_ends_with_its_app(self):
        # (a model went on with blank lines after its code, to its token limit: 4096 tokens for a 1.8 KB app)
        returned = []
        async def writes(messages, tools, on_text, stats, **kw):
            for piece in ("Making it\n", "```lua\nshow('Ready')\n", "```", "\n \n", "\n \n"):
                returned.append(on_text(piece))
                if returned[-1] is True:
                    stats["stopped"] = True
                    break
            return "Making it\n```lua\nshow('Ready')\n```", []
        self.llm.stream.side_effect = writes
        job = scripts.making.Job()
        result = await scripts.write(self.badge, "a ball", job=job)
        self.assertTrue(result["ok"], result)
        self.assertEqual(returned, [None, None, True])
        self.assertGreater(job.tokens, 0)                     # (counted about, with no count from the service)

    async def test_the_writer_may_stop_and_say_why(self):
        self.llm.stream.side_effect = [("这个徽章没有摄像头，做不了拍照应用。", [])]
        result = await scripts.write(self.badge, "a camera app")
        self.assertEqual((result["ok"], result["stopped"]), (False, "这个徽章没有摄像头，做不了拍照应用。"))
        self.install.assert_not_awaited()

    async def test_the_writer_reads_a_library_and_it_counts_as_an_answer(self):
        lib = Path(self.ctx["cfg"]["server"]["scripts_dir"]) / "lib"
        lib.mkdir()
        (lib / "rows.lua").write_text("-- rows\nlocal R = {}\nfunction R.ring(t) end\nreturn R\n")
        look = [{"id": "r1", "name": "read_library", "arguments": '{"name": "rows", "find": "R.ring"}'}]
        self.llm.stream.side_effect = [("", look), ("```lua\nshow('Ready')\n```", [])]
        job = scripts.making.Job()
        self.install.side_effect = None
        result = await scripts.write(self.badge, "a ring", job=job)
        self.assertTrue(result["ok"], result)
        seen = self.llm.stream.await_args.args[0]
        self.assertEqual(seen[-2]["tool_calls"][0]["function"]["name"], "read_library")
        self.assertTrue(seen[-1]["content"].startswith("function R.ring(t) end"), seen[-1])
        self.assertEqual((job.answers, result["answers"]), (2, 2))
        self.assertIn("the libraries: rows", scripts.writer.read_library(self.ctx, {"name": "nope"}))

    async def test_the_budget_is_the_configured_one_and_counts_every_answer(self):
        self.ctx["cfg"]["jarvis"] = {"app_answers": 2}
        self.install.return_value = "first frame failed"
        result = await scripts.write(self.badge, "make a game")
        self.assertFalse(result["ok"])
        self.assertEqual((self.llm.stream.await_count, result["answers"]), (2, 2))
        self.assertIn("you have 2 in all", self.llm.stream.await_args.args[0][0]["content"])

    async def test_unclosed_code_block_is_retried_before_install(self):
        self.llm.stream.side_effect = [("```lua\nshow('partial')", []), ("```lua\nshow('Complete')\n```", [])]
        result = await scripts.write(self.badge, "make a game")
        self.assertTrue(result["ok"])
        self.install.assert_awaited_once()
        self.assertIn("Complete", self.install.await_args.args[2])

    async def test_an_app_the_check_refuses_is_never_installed(self):
        self.install.side_effect = ['load: ux-layout: the texts "a" and "b" overlap. After: start'] * scripts.ANSWERS
        result = await scripts.write(self.badge, "make a quiz")
        self.assertFalse(result["ok"])
        self.assertEqual(self.install.await_count, scripts.ANSWERS)
        # Nothing more happens by itself: the model is told not to promise another try.
        self.assertIs(result["retryable"], False)
        self.assertIn("do not say you will try again", result["note"])

    async def test_the_vault_keeps_only_what_the_badge_accepted(self):
        # The vault lists apps to restore: a refused attempt is not one (refused tries were listed, 2026-12-13).
        self.install.side_effect = ['load: ux-layout: the texts "a" and "b" overlap. After: start', None]
        with patch.object(scripts.writer.vault, "keep") as keep:
            result = await scripts.write(self.badge, "make a quiz")
        self.assertTrue(result["ok"], result)
        keep.assert_called_once()
        self.assertEqual(scripts.sha(keep.call_args.args[1]), scripts.sha(self.install.await_args.args[2]))

    async def test_failed_generation_sends_only_its_own_tries(self):
        self.sess.script_hash = scripts.sha("show('On badge')")
        self.install.return_value = "first frame failed"
        result = await scripts.write(self.badge, "make a game")
        self.assertFalse(result["ok"])
        self.assertEqual(self.install.await_count, scripts.ANSWERS)
        for call in self.install.await_args_list:
            self.assertIn("Ready", call.args[2])
            self.assertTrue(call.kwargs["command"].startswith("new@"))

    async def test_writer_receives_referenced_game_and_answers(self):
        self.sess.history = [{"role": "user", "content": "Let's play Chinese chess."},
                             {"role": "assistant", "content": "Which pieces?"}]
        self.badge.turn_messages = [
            {"role": "user", "content": "Make those pieces selectable"},
            {"role": "assistant", "tool_calls": [{"id": "q", "function": {"name": "badge_ask"}}]},
            {"role": "tool", "tool_call_id": "q", "content": '{"answers":["Both sides"]}'},
            {"role": "tool", "tool_call_id": "other", "content": "private response"}]
        result = await scripts.write(self.badge, "Make a selectable board", language="English")
        self.assertTrue(result["ok"])
        messages = self.llm.stream.await_args.args[0]
        self.assertIn(self.sess.history[0], messages)
        self.assertIn(self.badge.turn_messages[0], messages)
        self.assertIn("Both sides", str(messages[1:]))
        self.assertNotIn("private response", str(messages))
        request, note = messages[-1]["content"].split("\n\n")
        self.assertEqual(request, "Make a selectable board")
        self.assertEqual(note, "Write every word on the app's screen in English.")   # (the language the model named)

    async def test_switch_during_conversational_model_keeps_new_app(self):
        self.badge.app_at_request = (scripts.sha("original"), None)
        self.sess.script_hash = scripts.sha(self.on_screen)
        result = await scripts.write(self.badge, "make these pieces larger", action="edit")
        self.assertEqual(result["error"], scripts.APP_CHANGED)
        self.llm.stream.assert_not_awaited()
        self.install.assert_not_awaited()

    async def test_only_explicit_reset_stops_an_app(self):
        result = await scripts.write(self.badge, "Default")
        self.assertTrue(result["ok"])
        self.assertTrue(self.install.await_args.args[2])
        self.sess.script_hash = scripts.sha(self.install.await_args.args[2])
        self.badge.app_at_request = (self.sess.script_hash, self.sess.script_note)
        result = await scripts.write(self.badge, "volver al inicio", reset=True)
        self.assertTrue(result["ok"])
        self.assertEqual(self.install.await_args.kwargs["command"], "reset@" + self.sess.script_hash)

    async def test_edit_requires_exact_source_and_rechecks_after_model(self):
        self.sess.script_hash = scripts.sha("other")
        result = await scripts.write(self.badge, "change the color", action="edit")
        self.assertFalse(result["ok"])
        self.llm.stream.assert_not_awaited()
        self.sess.script_hash = scripts.sha(self.on_screen)
        self.sess.programs = {self.sess.script_hash: self.on_screen}     # Jarvis knows its source
        async def switch(*args, **kwargs):
            self.sess.script_hash = scripts.sha("switched")
            return "show('Ready')", []
        self.llm.stream.side_effect = switch
        result = await scripts.write(self.badge, "change the color", action="edit")
        self.assertEqual(result["error"], scripts.APP_CHANGED)
        self.install.assert_not_awaited()

    def generated_app_on_screen(self):
        """A Kept-capable badge running a generated app whose source only the badge has."""
        code = "-- jarvis-app " + "a" * 32 + " Song\nshow('Song')\n"
        self.sess.script_hash, self.sess.script_note = scripts.sha(code), "generated"
        async def badge(sess, ctx, operation, digest="", code_=""):
            if operation == "source":
                return {"ok": True, "source": code}
            return {"ok": True, "staged": scripts.sha(code_)}
        requests = self.enterContext(patch.object(scripts.install, "revision_request", new=AsyncMock(side_effect=badge)))
        self.llm.stream.return_value = ("```lua\nshow('A longer song')\n```", [])
        return code, requests

    async def test_each_success_joins_the_apps_intent(self):
        with patch.object(scripts.writer.vault, "remember_ask") as remember:
            result = await scripts.write(self.badge, "a song player", interaction="animated", allow=["speak"])
        self.assertTrue(result["ok"], result)
        code, action, words, interaction, _ = remember.call_args.args[1:]
        self.assertEqual((action, words, interaction), ("create", "a song player", "animated"))
        self.assertTrue(code.startswith("-- jarvis-app "))

    async def test_rebuild_writes_the_app_again_from_its_asks_not_its_code(self):
        code, _ = self.generated_app_on_screen()
        spec = {"app": "a" * 32, "title": "Song", "interaction": "animated", "allow": [],
                "asks": [{"action": "create", "words": "a song player"}, {"action": "edit", "words": "make it longer"}]}
        with patch.object(scripts.writer.vault, "intent", return_value=spec), \
             patch.object(scripts.writer.vault, "remember_ask") as remember:
            result = await scripts.write(self.badge, "rebuild the song app", action="rebuild")
        self.assertTrue(result["ok"], result)
        messages = self.llm.stream.await_args.args[0]
        self.assertEqual(len(messages), 2)                                  # the system prompt and the asks
        self.assertIn("1. (create) a song player\n2. (edit) make it longer", messages[1]["content"])
        self.assertNotIn("show('Song')", str(messages))                     # not its old code
        self.assertEqual(self.install.await_args.kwargs["command"], "edit@" + scripts.sha(code))   # the same app
        self.assertTrue(self.install.await_args.args[2].startswith("-- jarvis-app " + "a" * 32 + " Song"))
        self.assertEqual(remember.call_args.args[2:4], ("rebuild", ""))

    async def test_rebuild_without_a_record_asks_for_the_change_instead(self):
        self.generated_app_on_screen()
        with patch.object(scripts.writer.vault, "intent", return_value=None):
            result = await scripts.write(self.badge, "rebuild it", action="rebuild")
        self.assertFalse(result["ok"])
        self.assertIn("no record", result["error"])
        self.llm.stream.assert_not_awaited()
        self.install.assert_not_awaited()

    async def test_editing_the_app_on_screen_replaces_it_in_place(self):
        code, requests = self.generated_app_on_screen()
        result = await scripts.write(self.badge, "make the song longer", action="edit")
        self.assertTrue(result["ok"], result)
        self.assertNotIn("Kept", result["done"])
        self.assertEqual(self.install.await_args.kwargs["command"], "edit@" + scripts.sha(code))
        self.assertTrue(self.install.await_args.args[2].startswith("-- jarvis-app " + "a" * 32))  # same app
        self.assertNotIn("stage", [c.args[2] for c in requests.await_args_list])

    async def test_an_edit_that_asks_for_a_different_app_creates_one_and_keeps_the_open_app(self):
        # An edit request for a different app: the writer answers NEW APP and it is created on its own.
        code, _ = self.generated_app_on_screen()
        self.llm.stream.side_effect = [("NEW APP", []), ("```lua\n-- Medicine log\nshow('Pills')\n```", [])]
        result = await scripts.write(self.badge, "make me a medicine log", action="edit")
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.llm.stream.await_count, 2)
        self.assertIn(scripts.writer.NEW_APP, self.llm.stream.await_args_list[0].args[0][0]["content"])
        self.assertEqual(self.install.await_args.kwargs["command"], "new@" + scripts.sha(code))
        installed = self.install.await_args.args[2]
        self.assertFalse(installed.startswith("-- jarvis-app " + "a" * 32))     # an identity of its own
        self.assertIn(" Medicine log\n", installed.splitlines(True)[0])        # and its own name
        self.assertEqual(result["done"], "Medicine log")

    async def test_an_edit_that_comes_back_unchanged_is_tried_again_not_reported_done(self):
        # "It doesn't show": the writer returned the installed code as it was. The request asked for a
        # change, so it hears that and tries again (no install of the same bytes, no "done").
        code, _ = self.generated_app_on_screen()
        self.llm.stream.side_effect = [("```lua\nshow('Song')\n```", []), ("```lua\nshow('Song', 'big')\n```", [])]
        result = await scripts.write(self.badge, "the title does not show", action="edit")
        self.assertTrue(result["ok"], result)
        self.assertNotIn("identical", result["done"])
        self.assertEqual(self.llm.stream.await_count, 2)
        self.assertIn(scripts.writer.UNCHANGED, self.llm.stream.await_args.args[0][-1]["content"])
        self.install.assert_awaited_once()
        self.assertIn("'big'", self.install.await_args.args[2])

    async def test_fix_it_edits_hear_the_error_the_badge_reported(self):
        # The wearer says only "it doesn't work": for the app on screen the writer hears the error it hit.
        code, _ = self.generated_app_on_screen()
        self.sess.script_error = "on tap: [string \"edit\"]:4: attempt to index a nil value"
        self.sess.script_failed = (0.0, self.sess.script_error)
        await scripts.write(self.badge, "it doesn't show", action="edit")
        told = self.llm.stream.await_args_list[0].args[0]
        note = next(m["content"] for m in told if m["content"].startswith("What the badge reported"))
        self.assertIn("attempt to index a nil value", note)
        self.assertLess([m["content"] for m in told].index(note), len(told) - 1)   # before the request

    async def test_an_edit_hears_no_error_that_is_not_this_apps(self):
        code, _ = self.generated_app_on_screen()
        self.sess.script_error = scripts.APP_CHANGED                    # Jarvis's own note, not the app's
        self.sess.script_failed = None
        await scripts.write(self.badge, "make it blue", action="edit")
        told = self.llm.stream.await_args_list[0].args[0]
        self.assertFalse(any(m["content"].startswith("What the badge reported") for m in told))

    def test_jarvis_hears_which_app_is_on_screen_and_that_it_hides_the_face(self):
        # "Make the logo more colourful" with a logo app open once restyled the face behind it.
        from jarvis.turn import on_screen
        hv = SimpleNamespace(sess=self.sess, ctx=self.ctx)
        self.assertIn("Home", on_screen(hv))
        code, _ = self.generated_app_on_screen()
        scripts.install.remember_revision(self.ctx, code)
        note = on_screen(hv)
        self.assertIn("\u201cSong\u201d", note)
        self.assertIn("badge_program edit", note)
        self.sess.script_note = "parked"
        self.assertIn("Home", on_screen(hv))

    async def test_an_edit_is_reported_by_the_apps_own_name(self):
        # An English request came back named "Logo TIDB de Jerry": Jarvis says the app's title, not that.
        self.generated_app_on_screen()
        self.llm.stream.return_value = ("```lua\n-- Canción larga\nshow('A longer song')\n```", [])
        result = await scripts.write(self.badge, "make the song longer", action="edit")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["done"], "Song")

    async def test_undo_puts_back_the_app_before_its_last_edit_and_again_redoes(self):
        code, _ = self.generated_app_on_screen()
        self.assertIn("no earlier version", (await scripts.write(self.badge, "undo", action="undo"))["error"])
        await scripts.write(self.badge, "make the song longer", action="edit")
        edited = self.install.await_args.args[2]
        self.sess.script_hash = scripts.sha(edited)                   # the edit is on screen
        result = await scripts.write(self.badge, "undo that", action="undo")
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.install.await_args.args[2], code)
        self.assertEqual(self.install.await_args.kwargs["command"], "edit@" + scripts.sha(edited))
        self.sess.script_hash = scripts.sha(code)
        await scripts.write(self.badge, "undo that", action="undo")
        self.assertEqual(self.install.await_args.args[2], edited)       # undo again: the edit is back

    async def test_an_edit_waits_in_kept_when_the_wearer_switched_apps(self):
        code, requests = self.generated_app_on_screen()
        async def switch(*args, **kwargs):
            self.sess.script_hash = scripts.sha("another app")
            return "```lua\nshow('A longer song')\n```", []
        self.llm.stream.side_effect = switch
        result = await scripts.write(self.badge, "make the song longer", action="edit")
        self.assertTrue(result["ok"], result)
        self.assertIn("Apply & open", result["done"])
        self.install.assert_not_awaited()
        self.assertIn("stage", [c.args[2] for c in requests.await_args_list])

    async def test_editing_a_kept_app_that_is_not_open_waits_in_kept(self):
        code, requests = self.generated_app_on_screen()
        kept = code.replace("show('Song')", "show('Kept')")
        self.badge.app_at_request = (scripts.sha(kept), "generated")    # its Kept preview, not the running app
        async def badge(sess, ctx, operation, digest="", code_=""):
            if operation == "source":
                return {"ok": True, "source": kept}
            return {"ok": True, "staged": scripts.sha(code_)}
        requests.side_effect = badge
        result = await scripts.write(self.badge, "make it blue", action="edit")
        self.assertTrue(result["ok"], result)
        self.assertIn("Apply & open", result["done"])
        self.install.assert_not_awaited()

    async def test_all_lint_failures_leave_device_untouched(self):
        with patch.object(scripts.writer, "lint", return_value="unknown API"):
            result = await scripts.write(self.badge, "make a game")
        self.assertFalse(result["ok"])
        self.install.assert_not_awaited()

    async def test_stale_app_call_cannot_borrow_active_permissions(self):
        self.sess.script_hash = "new"
        self.sess.send = AsyncMock()
        with patch.object(scripts.runtime, "_do", new=AsyncMock()) as service:
            await scripts.answer_call(self.sess, self.ctx, {"id": 1, "hash": "old", "op": "say"})
            service.assert_not_awaited()
        self.assertFalse(self.sess.send.await_args.kwargs["ok"])

    async def test_local_launch_during_failed_install_blocks_rollback(self):
        async def rejected(*args, **kwargs):
            self.sess.script_note = "local app"
            return "script runtime error"
        self.install.side_effect = rejected
        self.ctx["cfg"]["jarvis"] = {"app_answers": 1}
        result = await scripts.write(self.badge, "make chess")
        self.assertEqual(result["error"], scripts.APP_CHANGED)
        self.assertEqual(self.install.await_count, 1)


class LibrarySync(unittest.IsolatedAsyncioTestCase):
    async def test_missing_or_blank_library_is_not_a_delete(self):
        # An unreadable or blank file, or no library folder at all, may be transient: the badge keeps its copy.
        sess = SimpleNamespace(files_lock=asyncio.Lock(), files={"motion": "old"})
        with tempfile.TemporaryDirectory() as tmp:
            ctx = {"cfg": {"server": {"scripts_dir": tmp}}}
            with patch.object(scripts.install, "libs", return_value={}):
                self.assertIsNone(await scripts.sync_files(sess, ctx))            # no lib folder
                (Path(tmp) / "lib").mkdir()
                (Path(tmp) / "lib" / "motion.lua").write_text("")
                self.assertIsNone(await scripts.sync_files(sess, ctx))            # a blank file
        self.assertEqual(sess.files, {"motion": "old"})

    async def test_a_library_jarvis_no_longer_has_is_removed(self):
        sess = SimpleNamespace(files_lock=asyncio.Lock(), files={"motion": scripts.sha("same"), "core": "old", "ui": "x"},
                               file_waiters={}, nonces=("c", "s"), signing_key="key")
        sent = []
        async def send(kind, **body):
            sent.append((body["name"], body["data"]))
            scripts.handle(sess, {}, {"type": "file_status", "name": body["name"], "ok": True, "hash": ""})
        sess.send = send
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "lib").mkdir()
            (Path(tmp) / "lib" / "motion.lua").write_text("same")
            with patch.object(scripts.install, "libs", return_value={"motion": b"same"}):
                self.assertIsNone(await scripts.sync_files(sess, {"cfg": {"server": {"scripts_dir": tmp}}}))
        self.assertEqual(sent, [("core", "")])                 # the system UI's own is never touched
        self.assertEqual(set(sess.files), {"motion", "ui"})

    async def test_only_app_libraries_are_synced(self):
        """The system UI is one release over USB: Jarvis syncs the app libraries and the face."""
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "lib"
            lib.mkdir()
            for name in ("shell", "ui", "halo", "motion", "games"):
                (lib / f"{name}.lua").write_text("-- " + name + "\nreturn {}\n")
            libs = scripts.libs({"cfg": {"server": {"scripts_dir": tmp}}})
        self.assertEqual(set(libs), {"motion", "games"})
        self.assertEqual(libs["motion"], b"\nreturn {}\n")             # compacted, line for line

    async def test_changed_app_library_is_sent_and_signed(self):
        sess = SimpleNamespace(files_lock=asyncio.Lock(), files={"motion": scripts.sha("same")}, file_waiters={},
                               nonces=("c", "s"), signing_key="key")
        sent = []
        async def send(kind, **body):
            sent.append(body["name"])
            scripts.handle(sess, {}, {"type": "file_status", "name": body["name"], "ok": True, "hash": "saved"})
        sess.send = send
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(scripts.install, "libs", return_value={"motion": b"same", "games": b"new"}):
            self.assertIsNone(await scripts.sync_files(sess, {"cfg": {"server": {"scripts_dir": tmp}}}))
        self.assertEqual(sent, ["games"])
        self.assertEqual(sess.files["games"], "saved")

    async def test_live_manifest(self):
        from jarvis import gateway
        sess = SimpleNamespace(files={}, state={})
        await gateway.handle(sess, {}, {"type": "state", "files": {"display": "new", "shell": "new"}, "battery": 52})
        self.assertEqual(sess.files["display"], "new")
        self.assertEqual(sess.state, {"battery": 52})


APP = "local ui = use 'ui'\nui.app{init = {n = 0}, view = function(s) return ui.page{ui.big(tostring(s.n))} end,\n%s}\n"


class Prompt(unittest.TestCase):
    LIBS = {"ui": b"", "sfx": b"", "motion": b""}

    def test_apps_get_the_ui_libraries_and_the_synced_ones_not_the_shells(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "lib"
            lib.mkdir()
            (lib / "motion.lua").write_text("return {}\n")
            libraries = scripts.program_libraries({"cfg": {"server": {"scripts_dir": tmp}}})
        self.assertEqual(set(libraries), set(scripts.APP_UI) | {"motion"})
        for code, why in ((APP % "" + "use 'shell'", "use 'shell' is not allowed"),
                          (APP % "" + "use 'halo'", "use 'halo' is not allowed"),
                          (APP % "" + "use 'chess'", "no library 'chess'")):
            self.assertIn(why, scripts.lint(code, [], libraries))

    def test_an_app_is_written_in_the_model(self):
        self.assertIsNone(scripts.lint(APP % "", [], self.LIBS))
        self.assertIn("ui.app{", scripts.lint("gfx.canvas(360) print('hi')", [], self.LIBS))
        # The runtime is not a global: each call says what to write instead.
        for call, instead in (("on('touch', print)", "update(s, e, fx)"), ("every(100, print)", "tick(s)"),
                              ("after(9, print)", "fx.after"), ("clock(print)", "fx.clock"),
                              ("draw({{'fill', 'red'}})", "view"), ("ask('q', print)", "fx.ask")):
            self.assertIn(instead, scripts.lint(APP % "" + call, [], self.LIBS), call)
        self.assertIsNone(scripts.lint(APP % "update = function(s, e, fx) fx.clock('t') fx.ask('q', 'a') end,", [], self.LIBS))
        self.assertIn("gfx.star does not exist", scripts.lint(APP % "" + "gfx.star(1, 2)", [], self.LIBS))

    def test_a_drag_needs_a_target_that_takes_it(self):
        drag = "update = function(s, e) if e.type == 'drag' then s.n = e.x end end,"
        self.assertIn("drag = true", scripts.lint(APP % drag, [], self.LIBS))
        self.assertIsNone(scripts.lint(APP.replace("ui.big(tostring(s.n))", "ui.canvas{h = 100, id = 'c', drag = true, "
                                                   "draw = function() end}") % drag, [], self.LIBS))

    def test_the_motion_guide_is_the_librarys_own(self):
        guide = scripts.prompts.LIBRARY_GUIDES["motion"]
        self.assertIn("degrees", guide)                    # a level read every tilt as 90 without it
        for api in ("motion.pose()", "motion.center()", "motion.steer(", "motion.available()"):
            self.assertIn(api, guide)
        self.assertIn(guide, scripts.gen_system(set()))

    def test_budget_and_limits(self):
        prompt = scripts.gen_system(set())
        self.assertIn(f"Source limit: {scripts.MAX_CODE} UTF-8 bytes", prompt)
        self.assertIn(f"per event: {scripts.P.LIMITS['app_event_steps']}; per frame: {scripts.P.LIMITS['frame_steps']}", prompt)
        self.assertIsNone(scripts.check("\x01" * scripts.MAX_FILE))
        self.assertIsNotNone(scripts.check("x" * (scripts.MAX_FILE + 1), library=True))
        self.assertIsNotNone(scripts.check("return 1\0return 2"))
        self.assertIsNone(scripts.check("x" * scripts.MAX_CODE))
        self.assertIsNotNone(scripts.check("x" * (scripts.MAX_CODE + 1)))
        self.assertLess(6 * scripts.MAX_CODE + 512, scripts.P.LIMITS["rx_frame"])

    def test_each_design_gets_its_example_and_the_dial_and_permissions_bound(self):
        for interaction, example in scripts.EXAMPLES.items():
            prompt = scripts.gen_system(set(), interaction=interaction)
            self.assertEqual(prompt.count("```lua"), 3)            # the shape, its example, the dial
            self.assertIn(example, prompt)
            self.assertIn(scripts.GROUP_EXAMPLE, prompt)
            self.assertNotIn(scripts.PERMISSION_API["speak"], prompt)
            code = scripts._code_of(example)
            self.assertIsNone(scripts.check(code))
            self.assertIsNone(scripts.lint(code, [], self.LIBS))
            said = code + "\nlocal function speak(fx) fx.say('hi') end\n"
            self.assertIn("no permission for fx.say()", scripts.lint(said, [], self.LIBS))
        self.assertIn(scripts.PERMISSION_API["speak"], scripts.gen_system({"speak"}))
        self.assertIsNone(scripts.lint(APP % "update = function(s, e, fx) fx.say('hi') end,", {"speak"}, self.LIBS))

    def test_the_guide_names_every_row_shape_and_request_ui_lua_has(self):
        ui = (Path(__file__).resolve().parents[1] / "badge_scripts/lib/ui.lua").read_text()
        built = set(re.findall(r"^function ui\.(\w+)\(", ui, re.M)) - {"show", "hit", "box", "forget", "icon", "target"}
        prompt = scripts.gen_system(set())
        self.assertFalse([b for b in built if f"ui.{b}" not in prompt])
        for part in (scripts.STORE_GUIDE, "use 'motion'", "fx.sound"):
            self.assertIn(part, prompt)


class FontLint(unittest.TestCase):
    def test_lint_refuses_text_the_badge_font_cannot_draw(self):
        # Characters the font lacks draw as empty boxes; comments may say anything.
        lint = lambda code: scripts.writer.lint(code, set(), {"ui": b""})
        self.assertIn("💧", lint(APP % "" + "local t = '💧 该喝水啦'") or "")
        self.assertIn("🍎", lint(APP % "" + "local t = [[🍎 好]]") or "")
        self.assertIsNone(lint("-- 💧 a drop\n" + APP % "" + "local t = '该喝水啦 (8/8) ¥ é ★'"))


if __name__ == "__main__":
    unittest.main()
