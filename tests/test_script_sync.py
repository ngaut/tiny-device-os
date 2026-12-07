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
        self.sess = SimpleNamespace(abi=scripts.P.ABI_VERSION, script_hash="", script_note=None, files={})
        self.badge = Badge(self.ctx, self.sess)
        self.install = self.enterContext(patch.object(scripts, "try_on", new=AsyncMock(return_value=None)))
        self.enterContext(patch.object(scripts, "program_libraries", return_value={}))
        self.enterContext(patch.object(scripts, "check", return_value=None))
        self.enterContext(patch.object(scripts, "lint", return_value=None))
        self.enterContext(patch.object(scripts.grants, "set_program"))
        self.enterContext(patch.object(scripts.grants, "recorded", return_value=set()))

    async def test_local_app_blocks_generation_and_reset_without_model_or_write(self):
        self.sess.script_note = "local app"
        for reset in (False, True):
            result = await scripts.program(self.badge, "make chess", reset=reset)
            self.assertEqual(result["error"], scripts.LOCAL_APP_ACTIVE)
            self.assertFalse(result["retryable"])
        self.llm.stream.assert_not_awaited()
        self.install.assert_not_awaited()
        self.assertEqual(self.file.read_text(), "show('Keep me')")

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
        self.assertEqual(result["error"], scripts.LOCAL_APP_ACTIVE)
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
        sess = SimpleNamespace(abi=scripts.P.ABI_VERSION-1, files={}, send=AsyncMock())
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
        self.assertIn("d.hit", scripts.DISPLAY_GUIDE)
        self.assertNotIn("covers the app while Jarvis talks", scripts.GEN_SYSTEM)

    def test_one_example_and_permission_boundaries(self):
        for request, display, example in [
            ("tap counter", True, scripts.DISPLAY_EXAMPLE),
            ("greeting", False, scripts.CARD_EXAMPLE),
            ("game", True, scripts.FRAME_EXAMPLE),
            ("tilt game", True, scripts.MOTION_DISPLAY_EXAMPLE),
            ("tilt game", False, scripts.MOTION_EXAMPLE),
        ]:
            prompt = scripts.gen_system(set(), request, display=display)
            self.assertEqual(prompt.count("```lua"), 1)
            self.assertIn(example, prompt)
            self.assertEqual(scripts.DISPLAY_GUIDE in prompt, display)
            self.assertNotIn(scripts.PERMISSION_API["speak"], prompt)
            code = scripts._code_of(example)
            self.assertIsNone(scripts.check(code))
            self.assertIsNone(scripts.lint(code, [], ["display", "motion"]))
            self.assertIsNotNone(scripts.lint(code+"say('test')", [], ["display", "motion"]))
        self.assertIn(scripts.PERMISSION_API["speak"], scripts.gen_system({"speak"}))


if __name__ == "__main__":
    unittest.main()
