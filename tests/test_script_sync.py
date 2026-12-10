"""Reconnect behavior shared by local and cloud Jarvis."""
import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis import scripts


class Sync(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.ctx = {"cfg": {"server": {"scripts_dir": directory.name}}}
        self.file = scripts.path_for(self.ctx)
        self.badge = SimpleNamespace(script_hash=scripts.sha("old"), files={}, programs={})
        self.libs = self.enterContext(patch.object(scripts.install, "sync_files", return_value=None))
        self.send_app = scripts.push
        self.push = self.enterContext(patch.object(scripts.install, "push"))

    async def sync(self):
        await scripts.sync(self.badge, self.ctx)

    async def test_unavailable(self):
        await self.sync()
        for data in (b"", b" \n", b"\xff"):
            self.file.write_bytes(data)
            await self.sync()
        with patch.object(Path, "read_text", side_effect=PermissionError):
            await self.sync()
        self.assertEqual(self.libs.await_count, 5)
        self.push.assert_not_awaited()
        self.assertEqual(self.badge.programs, {})

    async def test_disappears_during_sync(self):
        self.file.write_text("new")
        self.libs.side_effect = lambda *_: self.file.unlink()
        await self.sync()
        self.push.assert_not_awaited()

    async def test_readable(self):
        self.file.write_text("old")
        await self.sync()
        self.push.assert_not_awaited()
        self.file.write_text("new")
        await self.sync()
        self.push.assert_awaited_once_with(self.badge, self.ctx, "new")

    async def test_explicit_stop(self):
        self.badge.node = self.badge.device = "badge"
        self.badge.nonces = ("client", "server")
        self.badge.send = AsyncMock()
        self.ctx["devices"] = SimpleNamespace(key_for=lambda _: "test")
        self.assertTrue(await self.send_app(self.badge, self.ctx, ""))
        self.badge.send.assert_awaited_once()
        self.assertEqual(self.badge.send.await_args.kwargs["code"], "")

    async def test_cancel_only_current_question(self):
        self.badge.send = AsyncMock()
        with patch.object(scripts.widgets, "_home_node", return_value=self.badge), \
             patch.object(scripts.widgets, "_shell_ready", new_callable=AsyncMock):
            waiting = asyncio.create_task(scripts.ask(None, {"questions": [
                {"question": "Continue?", "options": ["Yes", "No"]}]}))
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

    async def test_local_launch(self):
        self.file.write_text("new")
        self.badge.script_note = "local app"
        await self.sync()
        self.libs.assert_not_awaited()
        self.push.assert_not_awaited()

    async def test_home(self):
        # Home on the badge parks the app: Jarvis keeps the server copy and sends nothing.
        self.file.write_text("old")
        scripts.activity(self.badge, self.ctx, {"hash": "", "note": "parked"})
        self.assertEqual(self.badge.script_hash, "")
        await self.sync()
        self.assertEqual(self.file.read_text(), "old")
        self.push.assert_not_awaited()

    async def test_home_during_reconnect(self):
        self.file.write_text("new")
        self.libs.side_effect = lambda *_: scripts.activity(self.badge, self.ctx, {"hash": "", "note": "parked"})
        await self.sync()
        self.assertEqual(self.file.read_text(), "new")
        self.push.assert_not_awaited()


class ProgramOwnership(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from jarvis.badge import Badge
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.llm = SimpleNamespace(stream=AsyncMock(return_value=("```lua\nshow('Ready')\n```", [])))
        self.ctx = {"cfg": {"server": {"scripts_dir": directory.name}}, "llm": self.llm}
        self.file = scripts.path_for(self.ctx)
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text("show('Keep me')")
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
            result = await scripts.program(self.badge, "make chess", **kw)
            self.assertEqual(result["error"], scripts.LOCAL_APP_ACTIVE)
            self.assertFalse(result["retryable"])
        self.llm.stream.assert_not_awaited()
        self.install.assert_not_awaited()
        self.assertEqual(self.file.read_text(), "show('Keep me')")

    async def test_new_app_replaces_a_local_app_naming_it(self):
        # The badge stops the local app (it stays in Kept) only for a request naming the app it runs.
        self.sess.script_note, self.sess.script_hash = "local app", "a" * 64
        result = await scripts.program(self.badge, "make chess")
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.install.await_args.kwargs["command"], "new@" + "a" * 64)
        self.assertEqual(self.install.await_args.kwargs["target"], ("a" * 64, "local app"))

    async def test_local_launch_during_generation_never_installs(self):
        async def generate(*args, **kwargs):
            self.sess.script_note = "local app"
            return "```lua\nshow('Ready')\n```", []
        self.llm.stream.side_effect = generate
        result = await scripts.program(self.badge, "make chess")
        self.assertFalse(result["ok"])
        self.assertEqual(self.llm.stream.await_count, 1)
        self.install.assert_not_awaited()
        self.assertEqual(self.file.read_text(), "show('Keep me')")

    async def test_native_rejection_stops_retries_and_rollback(self):
        self.install.return_value = scripts.LOCAL_APP_ACTIVE
        result = await scripts.program(self.badge, "make chess")
        self.assertFalse(result["retryable"])
        self.assertEqual(self.llm.stream.await_count, 1)
        self.assertEqual(self.install.await_count, 1)
        self.assertEqual(self.file.read_text(), "show('Keep me')")

    async def test_program_error_still_retries_and_saves_success(self):
        self.install.side_effect = ["bad script: unknown function", None]
        result = await scripts.program(self.badge, "make chess")
        self.assertTrue(result["ok"])
        self.assertEqual(self.llm.stream.await_count, 2)
        self.assertEqual(self.install.await_count, 2)
        self.assertIn("Ready", self.file.read_text())

    async def test_a_late_answer_for_the_same_app_is_success_not_a_changed_app(self):
        # The badge answered after Jarvis stopped waiting (6.1 s to commit an animation): its hello
        # names the app Jarvis just sent, so that is the app, not the wearer switching.
        async def late(sess, ctx, code, settle=0.0, **kw):
            self.sess.script_hash = scripts.sha(code)
            return "the badge did not answer"
        self.install.side_effect = late
        result = await scripts.program(self.badge, "an animation")
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.llm.stream.await_count, 1)               # no second, needless try
        self.assertIn("Ready", self.file.read_text())

    async def test_the_badge_shows_what_jarvis_is_doing_while_it_writes(self):
        self.sess.send = AsyncMock()
        self.install.side_effect = ['load: [string "new"]:3: layout: texts "a" and "b" overlap',
                                    "on touch: attempt to index a nil value", None]
        result = await scripts.program(self.badge, "make a quiz")
        self.assertTrue(result["ok"])
        captions = [c.kwargs["data"]["caption"] for c in self.sess.send.await_args_list]
        self.assertEqual(captions, ["Writing your app…", "Tidying the layout (2/3)…", "Fixing an error (3/3)…", ""])

    async def test_unclosed_code_block_is_retried_before_install(self):
        self.llm.stream.side_effect = [("```lua\nshow('partial')", []), ("show('Complete')", [])]
        result = await scripts.program(self.badge, "make a game")
        self.assertTrue(result["ok"])
        self.install.assert_awaited_once()
        self.assertIn("Complete", self.file.read_text())

    async def test_three_crowded_layouts_install_the_last_relaxed(self):
        # A layout flaw (not a crash) on every try: the last one installs with the rules relaxed.
        flaw = 'load: [string "kept"]:3: layout: texts "a" and "b" overlap'
        self.install.side_effect = [flaw] * scripts.GEN_TRIES + [None]
        result = await scripts.program(self.badge, "make a quiz")
        self.assertTrue(result["ok"])
        self.assertIn("crowded", result["done"])
        self.assertEqual(self.install.await_count, scripts.GEN_TRIES + 1)
        relaxed = self.install.await_args.args[2]
        self.assertIn(scripts.LENIENT, relaxed)
        self.assertTrue(relaxed.startswith("-- jarvis-app "))          # the header stays first
        self.assertIn(scripts.LENIENT, self.file.read_text())

    async def test_a_relaxed_install_remembers_its_flaw_without_the_library_traceback(self):
        flaw = ('load: [string "new@"]:15: layout: the text "D" at size 74 is 61 px wide but maxWidth is 48'
                "\nstack traceback:\n\t[C]: in function 'error'\n\tlib:layout: in field 'flaw'")
        self.install.side_effect = [flaw] * scripts.GEN_TRIES + [None]
        result = await scripts.program(self.badge, "a logo")
        self.assertIn("crowded", result["done"])
        relaxed = self.install.await_args.args[2]
        self.assertEqual(scripts.install.flaw_of(self.ctx, scripts.sha(relaxed)),
                         'load: [string "new@"]:15: layout: the text "D" at size 74 is 61 px wide but maxWidth is 48')
        sent = [m["content"] for m in self.llm.stream.await_args.args[0] if m["role"] == "user"]
        self.assertFalse(any("stack traceback" in c for c in sent))   # the writer never read display.lua's frames

    async def test_a_crash_is_never_relaxed(self):
        self.install.side_effect = ["on touch: attempt to index a nil value"] * scripts.GEN_TRIES
        result = await scripts.program(self.badge, "make a quiz")
        self.assertFalse(result["ok"])
        self.assertEqual(self.install.await_count, scripts.GEN_TRIES)

    async def test_failed_generation_never_resends_an_unverified_server_copy(self):
        self.sess.script_hash = scripts.sha("show('On badge')")
        self.install.return_value = "first frame failed"
        for old in (None, b"\xff", b"show('Stale')"):
            with self.subTest(old=old):
                self.file.unlink(missing_ok=True)
                if old is not None:
                    self.file.write_bytes(old)
                self.install.reset_mock()
                result = await scripts.program(self.badge, "make a game")
                self.assertFalse(result["ok"])
                self.assertEqual(self.install.await_count, scripts.GEN_TRIES)
                for call in self.install.await_args_list:
                    self.assertIn("Ready", call.args[2])
                self.assertEqual(self.file.read_bytes() if self.file.exists() else None, old)

    async def test_writer_receives_referenced_game_and_answers(self):
        self.sess.history = [{"role": "user", "content": "Let's play Chinese chess."},
                             {"role": "assistant", "content": "Which pieces?"}]
        self.badge.turn_messages = [
            {"role": "user", "content": "Make those pieces selectable"},
            {"role": "assistant", "tool_calls": [{"id": "q", "function": {"name": "badge_ask"}}]},
            {"role": "tool", "tool_call_id": "q", "content": '{"answers":["Both sides"]}'},
            {"role": "tool", "tool_call_id": "other", "content": "private response"}]
        result = await scripts.program(self.badge, "Make a selectable board")
        self.assertTrue(result["ok"])
        messages = self.llm.stream.await_args.args[0]
        self.assertIn(self.sess.history[0], messages)
        self.assertIn(self.badge.turn_messages[0], messages)
        self.assertIn("Both sides", str(messages[1:]))
        self.assertNotIn("private response", str(messages))
        request, note = messages[-1]["content"].split("\n\n")
        self.assertEqual(request, "Make a selectable board")
        self.assertIn("«Make those pieces selectable»", note)      # the wearer's words, not a badge answer

    async def test_switch_during_conversational_model_keeps_new_app(self):
        self.badge.app_at_request = (scripts.sha("original"), None)
        self.sess.script_hash = scripts.sha(self.file.read_text())
        result = await scripts.program(self.badge, "make these pieces larger", action="edit")
        self.assertEqual(result["error"], scripts.APP_CHANGED)
        self.llm.stream.assert_not_awaited()
        self.install.assert_not_awaited()

    async def test_only_explicit_reset_stops_an_app(self):
        result = await scripts.program(self.badge, "Default")
        self.assertTrue(result["ok"])
        self.assertTrue(self.install.await_args.args[2])
        self.sess.script_hash = scripts.sha(self.file.read_text())
        self.badge.app_at_request = (self.sess.script_hash, self.sess.script_note)
        result = await scripts.program(self.badge, "volver al inicio", reset=True)
        self.assertTrue(result["ok"])
        self.assertEqual(self.install.await_args.kwargs["command"], "reset@" + self.sess.script_hash)

    async def test_edit_requires_exact_source_and_rechecks_after_model(self):
        self.sess.script_hash = scripts.sha("other")
        result = await scripts.program(self.badge, "change the color", action="edit")
        self.assertFalse(result["ok"])
        self.llm.stream.assert_not_awaited()
        self.sess.script_hash = scripts.sha(self.file.read_text())
        async def switch(*args, **kwargs):
            self.sess.script_hash = scripts.sha("switched")
            return "show('Ready')", []
        self.llm.stream.side_effect = switch
        result = await scripts.program(self.badge, "change the color", action="edit")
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

    async def test_editing_the_app_on_screen_replaces_it_in_place(self):
        code, requests = self.generated_app_on_screen()
        result = await scripts.program(self.badge, "make the song longer", action="edit")
        self.assertTrue(result["ok"], result)
        self.assertNotIn("Kept", result["done"])
        self.assertEqual(self.install.await_args.kwargs["command"], "edit@" + scripts.sha(code))
        self.assertTrue(self.install.await_args.args[2].startswith("-- jarvis-app " + "a" * 32))  # same app
        self.assertNotIn("stage", [c.args[2] for c in requests.await_args_list])

    async def test_an_edit_that_comes_back_unchanged_is_tried_again_not_reported_done(self):
        # "It doesn't show": the writer returned the installed code as it was. The request asked for a
        # change, so it hears that and tries again (no install of the same bytes, no "done").
        code, _ = self.generated_app_on_screen()
        self.llm.stream.side_effect = [("```lua\nshow('Song')\n```", []), ("```lua\nshow('Song', 'big')\n```", [])]
        result = await scripts.program(self.badge, "the title does not show", action="edit")
        self.assertTrue(result["ok"], result)
        self.assertNotIn("identical", result["done"])
        self.assertEqual(self.llm.stream.await_count, 2)
        self.assertIn(scripts.writer.UNCHANGED, self.llm.stream.await_args.args[0][-1]["content"])
        self.install.assert_awaited_once()
        self.assertIn("'big'", self.install.await_args.args[2])

    async def test_fix_it_edits_hear_the_flaw_and_the_error_the_badge_reported(self):
        # The wearer says only "it doesn't show": the writer hears the flaw the app went in with and,
        # for the app on screen, the error it hit while running.
        code, _ = self.generated_app_on_screen()
        scripts.install.remember_flaw(self.ctx, scripts.sha(code), "layout: the text \"D\" does not fit")
        self.sess.script_error = "on tap: [string \"edit\"]:4: attempt to index a nil value"
        self.sess.script_failed = (0.0, self.sess.script_error)
        await scripts.program(self.badge, "it doesn't show", action="edit")
        told = self.llm.stream.await_args_list[0].args[0]
        note = next(m["content"] for m in told if m["content"].startswith("What the badge reported"))
        self.assertIn('the text "D" does not fit', note)
        self.assertIn("attempt to index a nil value", note)
        self.assertLess([m["content"] for m in told].index(note), len(told) - 1)   # before the request

    async def test_an_edit_hears_no_error_that_is_not_this_apps(self):
        code, _ = self.generated_app_on_screen()
        self.sess.script_error = scripts.APP_CHANGED                    # Jarvis's own note, not the app's
        self.sess.script_failed = None
        await scripts.program(self.badge, "make it blue", action="edit")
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
        result = await scripts.program(self.badge, "make the song longer", action="edit")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["done"], "Song")

    async def test_undo_puts_back_the_app_before_its_last_edit_and_again_redoes(self):
        code, _ = self.generated_app_on_screen()
        self.assertIn("no earlier version", (await scripts.program(self.badge, "undo", action="undo"))["error"])
        await scripts.program(self.badge, "make the song longer", action="edit")
        edited = self.install.await_args.args[2]
        self.sess.script_hash = scripts.sha(edited)                   # the edit is on screen
        result = await scripts.program(self.badge, "undo that", action="undo")
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.install.await_args.args[2], code)
        self.assertEqual(self.install.await_args.kwargs["command"], "edit@" + scripts.sha(edited))
        self.assertEqual(self.file.read_text(), code)
        self.sess.script_hash = scripts.sha(code)
        await scripts.program(self.badge, "undo that", action="undo")
        self.assertEqual(self.install.await_args.args[2], edited)       # undo again: the edit is back

    async def test_an_edit_waits_in_kept_when_the_wearer_switched_apps(self):
        code, requests = self.generated_app_on_screen()
        async def switch(*args, **kwargs):
            self.sess.script_hash = scripts.sha("another app")
            return "```lua\nshow('A longer song')\n```", []
        self.llm.stream.side_effect = switch
        result = await scripts.program(self.badge, "make the song longer", action="edit")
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
        result = await scripts.program(self.badge, "make it blue", action="edit")
        self.assertTrue(result["ok"], result)
        self.assertIn("Apply & open", result["done"])
        self.install.assert_not_awaited()

    async def test_all_lint_failures_leave_device_untouched(self):
        with patch.object(scripts.writer, "lint", return_value="unknown API"):
            result = await scripts.program(self.badge, "make a game")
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
        with patch.object(scripts.writer, "GEN_TRIES", 1):
            result = await scripts.program(self.badge, "make chess")
        self.assertEqual(result["error"], scripts.APP_CHANGED)
        self.assertEqual(self.install.await_count, 1)
        self.assertEqual(self.file.read_text(), "show('Keep me')")


class LibrarySync(unittest.IsolatedAsyncioTestCase):
    async def test_missing_or_blank_library_is_not_a_delete(self):
        sess = SimpleNamespace(files_lock=asyncio.Lock(), files={"motion": "old"})
        with patch.object(scripts.install, "libs", return_value={}):
            self.assertIsNone(await scripts.sync_files(sess, {}))
        self.assertEqual(sess.files, {"motion": "old"})

    async def test_only_app_libraries_are_synced(self):
        """The system UI is one release over USB: Jarvis syncs the app libraries and the face."""
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "lib"
            lib.mkdir()
            for name in ("shell", "display", "halo", "motion", "picker"):
                (lib / f"{name}.lua").write_text("-- " + name + "\nreturn {}\n")
            libs = scripts.libs({"cfg": {"server": {"scripts_dir": tmp}}})
        self.assertEqual(set(libs), {"motion", "picker"})
        self.assertEqual(libs["motion"], b"\nreturn {}\n")             # compacted, line for line

    async def test_changed_app_library_is_sent_and_signed(self):
        sess = SimpleNamespace(files_lock=asyncio.Lock(), files={"motion": scripts.sha("same")}, file_waiters={},
                               nonces=("c", "s"), signing_key="key")
        sent = []
        async def send(kind, **body):
            sent.append(body["name"])
            scripts.handle(sess, {}, {"type": "file_status", "name": body["name"], "ok": True, "hash": "saved"})
        sess.send = send
        with patch.object(scripts.install, "libs", return_value={"motion": b"same", "picker": b"new"}):
            self.assertIsNone(await scripts.sync_files(sess, {}))
        self.assertEqual(sent, ["picker"])
        self.assertEqual(sess.files["picker"], "saved")

    async def test_live_manifest(self):
        from jarvis import gateway
        sess = SimpleNamespace(files={}, state={})
        await gateway.handle(sess, {}, {"type": "state", "files": {"display": "new", "shell": "new"}, "battery": 52})
        self.assertEqual(sess.files["display"], "new")
        self.assertEqual(sess.state, {"battery": 52})


class Prompt(unittest.TestCase):
    LIBS = ["display", "sfx", "motion", "picker"]

    def test_apps_get_the_ui_libraries_and_the_synced_ones_not_the_shells(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "lib"
            lib.mkdir()
            for name in scripts.SYSTEM_UI | {"motion", "picker"}:
                (lib / f"{name}.lua").write_text("return {}\n")
            libraries = scripts.program_libraries({"cfg": {"server": {"scripts_dir": tmp}}})
        self.assertEqual(set(libraries), (scripts.SYSTEM_UI - scripts.SHELL_ONLY) | {"motion", "picker"})
        self.assertIn("use 'shell' is not allowed", scripts.lint("use 'shell'", [], libraries))
        self.assertIn("use 'halo' is not allowed", scripts.lint("use 'halo'", [], libraries))
        self.assertIn("no library 'chess'", scripts.lint("use 'chess'", [], libraries))

    def test_raw_drawing_names_its_canvas(self):
        # A happy face drawn around (180,180) without gfx.canvas(360) showed a quarter of itself, cut off
        # at the square's edges. Raw drawing must say which canvas; the display library chooses its own.
        libs = {"display": b"", "facekit": b""}
        for code in ("gfx.clear(0) gfx.circle(180,180,100,'red',true) gfx.present()",
                     "local d=use 'display' on('frame',function() gfx.circle(180,180,9,0) gfx.present() end)"):
            self.assertIn("Choose the canvas", scripts.lint(code, [], libs))
        for code in ("gfx.canvas(360) gfx.clear(0) gfx.circle(180,180,100,'red',true) gfx.present()",
                     "gfx.canvas(240) gfx.clear(0) gfx.present()",
                     "local d=use 'display' d.render('v',function() d.stack{{'title','Hi'}} gfx.rect(0,0,9,9,0) end)"):
            self.assertIsNone(scripts.lint(code, [], libs), code)

    def test_graphics_and_guides(self):
        self.assertIsNone(scripts.lint("gfx.canvas(240) gfx.circle(120,120,30,'red',true) gfx.present()", [], []))
        self.assertIn("gfx.star does not exist", scripts.lint("gfx.star(120,120,30)", [], []))
        self.assertIsNone(scripts.lint("draw({{'circle',120,120,30,'red',true}})", [], []))
        for api in ("d.control", "d.row", "d.toggle", "d.lines", "d.readout", "d.hit"):
            self.assertIn(api, scripts.DISPLAY_GUIDE)
        self.assertIn("d.picker", scripts.PICKER_GUIDE)
        self.assertIn("preview=function(item,x,y,r)", scripts.LIVE_PICKER_GUIDE)
        self.assertNotIn("covers the app while Jarvis talks", scripts.GEN_SYSTEM)

    def test_controls_smaller_than_a_finger_go_back_to_the_writer(self):
        lib = ["display"]
        app = "local d=use 'display'\nd.begin('q')\n%s\nd.render()\n"
        # The word-practice app that was hard to tap: 24px answer rows 2px apart.
        why = scripts.lint(app % "for i,w in ipairs(words) do d.pill(i,20,112+(i-1)*26,200,24,w) end", [], lib)
        self.assertIn("24px tall", why)
        self.assertIn(f"{scripts.MIN_TAP}px", why)
        self.assertIn("6px", why)
        self.assertIn("8px wide", scripts.lint(app % "d.control('x',0,0,8,44,'a, b')", [], lib))
        self.assertIn("text_action", scripts.lint(app % "d.text_action('more',10,200,90,20,'More')", [], lib))
        # Labels may hold commas and calls; computed sizes are the writer's to get right.
        for ok in ("d.control('add',30,156,180,52,'Add, now',d.accent)",
                   "d.pill(id,x,y,w,h,f('a,b',1),c,bg,{top=4},16)",
                   "d.control('center',60,192,120,40,'Center',d.accent)",
                   "d.target(10,10,20,20,'cell')                      -- board cells are the picker's job"):
            self.assertIsNone(scripts.lint(app % ok, [], lib), ok)
        self.assertIsNone(scripts.lint(app % "-- d.pill(1,0,0,200,24,'old')", [], lib))
        self.assertIn(f"at least {scripts.MIN_TAP}px wide and tall", scripts.DISPLAY_GUIDE)
        for example in (scripts.STACK_EXAMPLE, scripts.LIVE_PICKER_EXAMPLE):
            self.assertIsNone(scripts._small_control(scripts._code_of(example)))

    def test_picker_apps_need_the_picker_library(self):
        example = scripts._code_of(scripts.LIVE_PICKER_EXAMPLE)
        self.assertIsNone(scripts.lint(example, [], self.LIBS))
        self.assertIn("picker library", scripts.lint(example, [], ["display"]))

    def test_budget_and_limits(self):
        prompt = scripts.gen_system(set())
        self.assertIn(f"Source limit: {scripts.MAX_CODE} UTF-8 bytes", prompt)
        self.assertIn(f"per startup/event call: {scripts.P.LIMITS['app_event_steps']}. Per frame: 60000.", prompt)
        self.assertIsNone(scripts.check("\x01" * scripts.MAX_FILE))
        self.assertIsNotNone(scripts.check("x" * (scripts.MAX_FILE + 1), library=True))
        self.assertIsNotNone(scripts.check("return 1\0return 2"))
        self.assertIsNone(scripts.check("x" * scripts.MAX_CODE))
        self.assertIsNotNone(scripts.check("x" * (scripts.MAX_CODE + 1)))
        self.assertLess(6 * scripts.MAX_CODE + 512, scripts.P.LIMITS["rx_frame"])

    def test_background_design_accepts_a_nonvisual_program(self):
        code = "on('start',function() tone(440,100) end)"
        self.assertIsNone(scripts.lint(code, [], [], needs_screen=False))
        self.assertIsNotNone(scripts.lint(code, [], [], needs_screen=True))
        self.assertNotIn(scripts.STACK_EXAMPLE, scripts.gen_system(set(), interaction="background"))

    def test_one_example_and_permission_boundaries(self):
        for interaction, example in [("static", scripts.STACK_EXAMPLE), ("picker", scripts.LIVE_PICKER_EXAMPLE),
                                     ("animated", scripts.FRAME_EXAMPLE), ("motion", scripts.MOTION_DISPLAY_EXAMPLE)]:
            prompt = scripts.gen_system(set(), interaction=interaction)
            self.assertEqual(prompt.count("```lua"), 1)
            self.assertIn(example, prompt)
            self.assertNotIn(scripts.PERMISSION_API["speak"], prompt)
            code = scripts._code_of(example)
            self.assertIsNone(scripts.check(code))
            self.assertIsNone(scripts.lint(code, [], self.LIBS))
            self.assertIsNotNone(scripts.lint(code+"say('test')", [], self.LIBS))
        self.assertIn(scripts.PERMISSION_API["speak"], scripts.gen_system({"speak"}))

    def test_ordinary_screens_are_laid_out_by_rows(self):
        rows = scripts.gen_system(set())
        for part in (scripts.STACK_GUIDE, scripts.DISPLAY_GUIDE, scripts.PICKER_GUIDE, scripts.STORE_GUIDE, "use 'sfx'",
                     "use 'motion'"):
            self.assertIn(part, rows)
        self.assertLess(rows.index(scripts.STACK_GUIDE), rows.index(scripts.DISPLAY_GUIDE))
        self.assertNotIn("ui.card", rows)


if __name__ == "__main__":
    unittest.main()
