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
        self.libs = self.enterContext(patch.object(scripts, "sync_files", return_value=None))
        self.send_app = scripts.push
        self.push = self.enterContext(patch.object(scripts, "push"))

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
        with patch.object(scripts, "_home_node", return_value=self.badge), \
             patch.object(scripts, "_shell_ready", new_callable=AsyncMock):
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
        self.file.write_text("old")
        with patch.object(scripts, "try_on", return_value=None) as stop:
            await scripts.home(self.badge, self.ctx)
            stop.assert_not_awaited()
        self.assertEqual(self.badge.script_hash, "")
        for note in ("parked", "home"):
            self.badge.script_note = note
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
        self.sess = SimpleNamespace(abi=scripts.P.ABI_VERSION, kept_apps=True, script_hash="", script_note=None, files={})
        self.badge = Badge(self.ctx, self.sess)
        self.install = self.enterContext(patch.object(scripts, "try_on", new=AsyncMock(return_value=None)))
        self.enterContext(patch.object(scripts, "program_libraries", return_value={}))
        self.enterContext(patch.object(scripts, "check", return_value=None))
        self.enterContext(patch.object(scripts, "lint", return_value=None))
        self.enterContext(patch.object(scripts.grants, "set_program"))
        self.enterContext(patch.object(scripts.grants, "recorded", return_value=set()))

    async def test_local_app_blocks_reset_edit_and_old_firmware_without_model_or_write(self):
        self.sess.script_note = "local app"
        for kw in (dict(reset=True), dict(action="edit")):
            result = await scripts.program(self.badge, "make chess", **kw)
            self.assertEqual(result["error"], scripts.LOCAL_APP_ACTIVE)
            self.assertFalse(result["retryable"])
        self.sess.abi = scripts.LOCAL_REPLACE_ABI - 1
        result = await scripts.program(self.badge, "make chess")
        self.assertEqual(result["error"], scripts.LOCAL_APP_ACTIVE)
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
        self.sess.staged_edits = True
        self.sess.script_hash, self.sess.script_note = scripts.sha(code), "generated"
        async def badge(sess, ctx, operation, digest="", code_=""):
            if operation == "source":
                return {"ok": True, "source": code}
            return {"ok": True, "staged": scripts.sha(code_)}
        requests = self.enterContext(patch.object(scripts, "revision_request", new=AsyncMock(side_effect=badge)))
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
        with patch.object(scripts, "lint", return_value="unknown API"):
            result = await scripts.program(self.badge, "make a game")
        self.assertFalse(result["ok"])
        self.install.assert_not_awaited()

    async def test_stale_app_call_cannot_borrow_active_permissions(self):
        self.sess.script_hash = "new"
        self.sess.send = AsyncMock()
        with patch.object(scripts, "_do", new=AsyncMock()) as service:
            await scripts.answer_call(self.sess, self.ctx, {"id": 1, "hash": "old", "op": "say"})
            service.assert_not_awaited()
        self.assertFalse(self.sess.send.await_args.kwargs["ok"])

    async def test_local_launch_during_failed_install_blocks_rollback(self):
        async def rejected(*args, **kwargs):
            self.sess.script_note = "local app"
            return "script runtime error"
        self.install.side_effect = rejected
        with patch.object(scripts, "GEN_TRIES", 1):
            result = await scripts.program(self.badge, "make chess")
        self.assertEqual(result["error"], scripts.APP_CHANGED)
        self.assertEqual(self.install.await_count, 1)
        self.assertEqual(self.file.read_text(), "show('Keep me')")


class LibrarySync(unittest.IsolatedAsyncioTestCase):
    async def test_missing_or_blank_library_is_not_a_delete(self):
        sess = SimpleNamespace(abi=scripts.P.ABI_VERSION, files_lock=asyncio.Lock(), files={"shell": "old", "display": "old"})
        with patch.object(scripts, "libs", return_value={"display": b""}):
            self.assertIsNone(await scripts.sync_files(sess, {}))
        self.assertEqual(sess.files, {"shell": "old", "display": "old"})

    async def test_managed_ui_is_not_sent_and_app_library_does_not_hide_shell(self):
        sess = SimpleNamespace(abi=scripts.P.ABI_VERSION, files_lock=asyncio.Lock(), files={}, managed_files={"shell", "display"},
                               shell_up=asyncio.Event(), file_waiters={}, nonces=("c", "s"), signing_key="key")
        sess.shell_up.set()
        sent = []
        async def send(kind, **body):
            sent.append(body["name"])
            self.assertTrue(sess.shell_up.is_set())
            scripts.handle(sess, {}, {"type": "file_status", "name": body["name"], "ok": True, "hash": "saved"})
        sess.send = send
        with patch.object(scripts, "libs", return_value={"shell": b"new shell", "display": b"new display", "motion": b"new motion"}):
            self.assertIsNone(await scripts.sync_files(sess, {}))
        self.assertEqual(sent, ["motion"])

    async def test_old_firmware_does_not_receive_new_graphics_libraries(self):
        sess = SimpleNamespace(abi=scripts.NATIVE_GRAPHICS_ABI-1, files={}, send=AsyncMock())
        self.assertEqual(await scripts.sync_files(sess, {}), scripts.GRAPHICS_UPDATE)
        sess.send.assert_not_awaited()
        from jarvis.badge import Badge
        sess.script_hash=""
        with patch.object(scripts, "settled", new=AsyncMock()), patch.object(scripts, "wanted", return_value=""):
            result = await scripts.program(Badge({}, sess), "a chess game")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], scripts.GRAPHICS_UPDATE)

    async def test_live_manifest_after_usb_install(self):
        from jarvis import gateway
        sess = SimpleNamespace(files={}, managed_files=set(), state={})
        await gateway.handle(sess, {}, {"type": "state", "files": {"display": "new", "shell": "new"},
                                       "managed_files": ["display", "shell"], "battery": 52})
        self.assertEqual(sess.files["display"], "new")
        self.assertEqual(sess.managed_files, {"display", "shell"})
        self.assertEqual(sess.state, {"battery": 52})


class Prompt(unittest.TestCase):
    def test_display_requires_acknowledged_version(self):
        from hashlib import sha256
        for files, available in [(None, False), ({}, False), ({"display": "old"}, False),
                                 ({"display": sha256(b"current").hexdigest()}, True)]:
            with patch.object(scripts, "libs", return_value={"display": b"current"}):
                libs = scripts.program_libraries(SimpleNamespace(files=files), {})
            self.assertEqual("display" in libs, available)
            self.assertEqual(scripts.lint(scripts._code_of(scripts.DISPLAY_EXAMPLE), [], libs) is None, available)


    def test_managed_source_hash_and_unknown_graphics(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp) / "lib"
            lib.mkdir()
            source = b"-- public library\nreturn {}"
            (lib / "display.lua").write_bytes(source)
            sess = SimpleNamespace(files={"display": scripts.sha(source.decode())}, managed_files={"display"})
            with patch.object(scripts, "libs", return_value={"display": b"return {}"}):
                self.assertIn("display", scripts.program_libraries(sess, {"cfg": {"server": {"scripts_dir": tmp}}}))
                sess.files["display"] = "unknown"
                self.assertNotIn("display", scripts.program_libraries(sess, {"cfg": {"server": {"scripts_dir": tmp}}}))
        self.assertIsNone(scripts.lint("gfx.circle(120,120,30,'red',true) gfx.present()", [], []))
        self.assertIn("gfx.star does not exist", scripts.lint("gfx.star(120,120,30)", [], []))
        self.assertIsNone(scripts.lint("draw({{'circle',120,120,30,'red',true}})", [], []))
        for api in ("d.control", "d.row", "d.toggle", "d.lines", "d.readout"):
            self.assertIn(api, scripts.DISPLAY_GUIDE)
        self.assertIn("d.picker", scripts.PICKER_GUIDE)
        self.assertIn("d.hit", scripts.DISPLAY_GUIDE)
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
        for example in (scripts.DISPLAY_EXAMPLE, scripts.LIVE_PICKER_EXAMPLE):
            self.assertIsNone(scripts._small_control(scripts._code_of(example)))

    def test_live_picker_requires_current_firmware_display_and_the_picker_library(self):
        both = {"display", "picker"}
        for abi, libraries, available in ((9, both, True), (8, both, False), (9, {"display"}, False),
                                          (9, {"picker"}, False), (9, set(), False)):
            prompt = scripts.gen_system(set(), abi=abi, libraries=libraries)
            self.assertEqual(scripts.LIVE_PICKER_GUIDE in prompt, available)
            self.assertEqual(scripts.PICKER_GUIDE in prompt, libraries == both)
        example = scripts._code_of(scripts.LIVE_PICKER_EXAMPLE)
        self.assertIsNone(scripts.lint(example, [], both))
        # d.picker loads the picker library on its first call: a badge without it must not get such an app.
        self.assertIn("picker library", scripts.lint(example, [], {"display"}))
        self.assertIn("preview=function(item,x,y,r)", scripts.LIVE_PICKER_GUIDE)
        self.assertNotIn("54px", scripts.LIVE_PICKER_GUIDE)

    def test_writer_uses_the_target_badge_instruction_budget(self):
        for abi, steps in ((6, 200000), (7, 20000000)):
            prompt = scripts.gen_system(set(), abi=abi)
            self.assertIn(f"per startup/event call: {steps}. Per frame: 60000.", prompt)

    def test_library_guide_requires_its_own_installed_hash(self):
        source = {"motion": b"one", "sfx": b"two", "ui": b"three"}
        installed = {"motion": "old", "sfx": scripts.sha("two")}
        sess = SimpleNamespace(files=installed)
        with patch.object(scripts, "libs", return_value=source):
            libraries = scripts.program_libraries(sess, {})
        self.assertEqual(set(libraries), {"sfx"})
        prompt = scripts.gen_system(set(), libraries=libraries, interaction="motion")
        self.assertIn("use 'sfx'", prompt)
        self.assertNotIn("use 'motion'", prompt)
        self.assertNotIn("ui.card", prompt)

    def test_background_design_accepts_a_nonvisual_program(self):
        code = "on('start',function() tone(440,100) end)"
        self.assertIsNone(scripts.lint(code, [], [], needs_screen=False))
        self.assertIsNotNone(scripts.lint(code, [], [], needs_screen=True))
        self.assertNotIn(scripts.DISPLAY_EXAMPLE, scripts.gen_system(set(), libraries={"display"}, interaction="background"))

    def test_source_limits_follow_the_installed_interface(self):
        escaped = "\x01" * scripts.MAX_FILE
        self.assertIsNone(scripts.check(escaped))
        for abi in (7, None):
            self.assertIn("once escaped", scripts.check(escaped, abi))
            self.assertIn("32768", scripts.check("x" * 32769, abi))
        self.assertIsNotNone(scripts.check("x" * (scripts.MAX_FILE + 1), library=True))
        self.assertIsNotNone(scripts.check("return 1\0return 2"))
        self.assertIsNone(scripts.check("x" * scripts.MAX_CODE))
        self.assertIsNotNone(scripts.check("x" * (scripts.MAX_CODE + 1)))
        self.assertLess(6 * scripts.MAX_CODE + 512, scripts.P.LIMITS["rx_frame"])

    def test_one_example_and_permission_boundaries(self):
        for interaction, display, example in [
            ("static", True, scripts.DISPLAY_EXAMPLE),
            ("picker", True, scripts.LIVE_PICKER_EXAMPLE),
            ("static", False, scripts.CARD_EXAMPLE),
            ("animated", True, scripts.FRAME_EXAMPLE),
            ("motion", True, scripts.MOTION_DISPLAY_EXAMPLE),
            ("motion", False, scripts.MOTION_EXAMPLE),
        ]:
            prompt = scripts.gen_system(set(), interaction=interaction,
                                        libraries={"display", "motion", "picker"} if display else {"motion"})
            self.assertEqual(prompt.count("```lua"), 1)
            self.assertIn(example, prompt)
            self.assertEqual(scripts.DISPLAY_GUIDE in prompt, display)
            self.assertNotIn(scripts.PERMISSION_API["speak"], prompt)
            code = scripts._code_of(example)
            self.assertIsNone(scripts.check(code))
            self.assertIsNone(scripts.lint(code, [], ["display", "motion", "picker"]))
            self.assertIsNotNone(scripts.lint(code+"say('test')", [], ["display", "motion", "picker"]))
        self.assertIn(scripts.PERMISSION_API["speak"], scripts.gen_system({"speak"}))

    def test_ordinary_screens_are_laid_out_by_rows(self):
        """With ui beside display the writer names rows (d.stack) and its example does; without ui
        (an older badge) it keeps the coordinate guide and the counter example."""
        rows = scripts.gen_system(set(), libraries={"display", "ui"})
        self.assertIn(scripts.STACK_GUIDE, rows)
        self.assertIn(scripts.STACK_EXAMPLE, rows)
        self.assertLess(rows.index(scripts.STACK_GUIDE), rows.index(scripts.DISPLAY_GUIDE))
        self.assertEqual(rows.count("```lua"), 1)
        self.assertIsNone(scripts.lint(scripts._code_of(scripts.STACK_EXAMPLE), [], ["display", "ui"]))
        plain = scripts.gen_system(set(), libraries={"display"})
        self.assertNotIn(scripts.STACK_GUIDE, plain)
        self.assertIn(scripts.DISPLAY_EXAMPLE, plain)


if __name__ == "__main__":
    unittest.main()
