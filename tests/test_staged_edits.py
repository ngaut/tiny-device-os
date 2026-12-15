"""Two disposable apps, a real authenticated Cloud connection and native badge input."""
import asyncio
import copy
import secrets
import sys
import tempfile
import unittest
from contextlib import ExitStack, asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiohttp.test_utils import TestServer

from scripts.journeys.simulator import Disposable
from scripts.update_badge_ui import package

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis import config, gateway, pairing, scripts
from jarvis.badge import Badge


async def wait_for(check, seconds=12):
    async def poll():
        while not (value := check()):
            await asyncio.sleep(.05)
        return value
    return await asyncio.wait_for(poll(), seconds)


class StagedEdits(unittest.IsolatedAsyncioTestCase):
    @asynccontextmanager
    async def worker(self, root, number, udp_port):
        cfg = copy.deepcopy(config.DEFAULTS)
        cfg["server"].update(devices_file=str(root / "devices.sqlite3"), workspace_dir=str(root / str(number)),
                             log_dir=str(root), scripts_dir=str(root / "public"))
        ctx = dict(cfg=cfg, llm=SimpleNamespace(stream=AsyncMock()), asr=None, tts=None)
        async with TestServer(gateway.make_app(ctx)) as server:
            discovery = await pairing.start_discovery("127.0.0.1", udp_port, server.port)
            try:
                yield ctx, discovery.get_extra_info("sockname")[1]
            finally:
                discovery.close()
                for session in list(ctx["sessions"].values()):
                    await session.ws.close()

    async def test_edit_during_switch_and_cold_reconnect(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".system-ui").write_bytes(package())
            r = Disposable(SimpleNamespace(screens=False), root, tmp)
            r.name = "staged-edit"
            title = secrets.token_hex(4)
            swatch = (Path(__file__).parent / "fixtures/preview_swatch.lua").read_text().replace("Preview swatch", title)
            # Exercise the byte ceiling in both directions, including JSON expansion.
            # The app only draws after Lua has counted every byte in the asset blocks.
            header_size = len(f"-- jarvis-app {'0' * 32} {title}\n".encode())
            block = "count = count + #[[" + "\x01" * 4096 + "]]\n"
            main = "local count = 0\n" + block * 31 + f"assert(count == {31 * 4096})\n"
            swatch = swatch.replace("local ui", main + "local ui")
            spare = scripts.MAX_CODE - header_size - len(swatch.encode()) - len("--[[]]\n")
            self.assertGreaterEqual(spare, 0)
            swatch += "--[[" + "x" * spare + "]]\n"
            peer = ("-- " + secrets.token_hex(4) + "\nlocal ui = use 'ui'\nui.app{view = function() return ui.group{w = 240, "
                    "h = 240, ui.rect{x = 0, y = 0, w = 240, h = 240, color = 0xff0000}} end}\n")

            async def select(slot):
                r.before = r.c.status()
                try:
                    await asyncio.to_thread(r.grid)
                except RuntimeError as error:
                    log = (root / "simulator.log").read_text(errors="replace")
                    self.fail(str(error) + "\n" + "\n".join(line for line in log.splitlines() if "shell" in line or "error" in line)[-3000:])
                await asyncio.to_thread(r.c.gesture, 100 + 80*(slot-1), 130, 100 + 80*(slot-1), 130, 80)

            def connected(ctx):
                return next(iter(ctx["sessions"].values()), None)

            async with self.worker(root, 1, 0) as (ctx, port):
                device, key = ctx["devices"].add("fixture", "")
                (root / "key").write_text(device + ":" + key)
                with r.boot(port):
                    sess = await wait_for(lambda: connected(ctx))
                    space = ctx["workspaces"][device]
                    for body in (swatch, peer):
                        ctx["llm"].stream.return_value = (body, [])
                        result = await scripts.program(Badge(space, sess), "Create a new app")
                        self.assertTrue(result["ok"], result)
                    original = (root / ".jarvis-01").read_text()
                    self.assertEqual(len(original.encode()), scripts.MAX_CODE)
                    other = (root / ".jarvis-02").read_text()
                    await select(1)
                    await wait_for(lambda: sess.script_hash == scripts.sha(original))
                    # Returning the installed bytes cannot grant a newly requested permission.
                    scripts.grants.set_program(space, original, ["speak"])
                    ctx["llm"].stream.return_value = (swatch, [])
                    unchanged = await scripts.program(Badge(space, sess), "Keep the current app",
                                                      action="edit", allow=["internet"])
                    self.assertTrue(unchanged["ok"], unchanged)
                    self.assertEqual(unchanged["permissions"], ["speak"])
                    self.assertEqual(scripts.grants.recorded(space, original), {"speak"})
                    self.assertFalse((root / ".update-01").exists())
                    self.assertEqual(sess.script_hash, scripts.sha(original))
                    # Editing the app on screen replaces it in place: no update waits in Kept.
                    ctx["llm"].stream.return_value = (peer.replace("0xff0000", "0x0000ff"), [])
                    await select(2)
                    await wait_for(lambda: sess.script_hash == scripts.sha(other))
                    edited = await scripts.program(Badge(space, sess), "Make it blue", action="edit")
                    self.assertTrue(edited["ok"], edited)
                    self.assertNotIn("Kept", edited["done"])
                    other = (root / ".jarvis-02").read_text()
                    self.assertIn("0x0000ff", other)
                    self.assertEqual(sess.script_hash, scripts.sha(other))
                    self.assertFalse((root / ".update-02").exists())
                    await select(1)                       # (the journey continues from the first app)
                    await wait_for(lambda: sess.script_hash == scripts.sha(original))

            # This worker has the device registration and no app or grant files.
            with ExitStack() as badge_lifetime:
                async with self.worker(root, 2, port) as (ctx, _):
                    badge_lifetime.enter_context(r.boot(port))
                    sess = await wait_for(lambda: connected(ctx))
                    space = ctx["workspaces"][device]
                    self.assertIsNone(scripts.revision_source(space, sess))
                    async def writer(messages, *args, **kwargs):
                        self.assertTrue(any(swatch.strip() in m["content"] for m in messages))
                        await select(2)
                        await wait_for(lambda: sess.script_hash == scripts.sha(other))
                        return swatch.replace("0x00ff00", "0xffff00"), []
                    ctx["llm"].stream.side_effect = writer
                    result = await scripts.program(Badge(space, sess), "Change the left half to yellow", action="edit")
                    self.assertTrue(result["ok"], result)
                    self.assertIn("Kept", result["done"])
                    self.assertEqual((root / ".jarvis-01").read_text(), original)
                    self.assertEqual(r.c.status()["active_slot"], 2)
                    candidate = (root / ".update-01").read_text().split("\n", 1)[1]
                    rejected = await scripts.revision_request(sess, space, "stage", scripts.sha(other), candidate)
                    self.assertFalse(rejected["ok"])
                    self.assertFalse((root / ".update-02").exists())

                    before_handoff = r.c.status()["uptime_ms"]

                async with self.worker(root, 3, port) as (ctx, _):
                    sess = await wait_for(lambda: connected(ctx))
                    self.assertEqual(sess.script_hash, scripts.sha(other))
                    self.assertGreater(r.c.status()["uptime_ms"], before_handoff)
                    await select(1)
                    x, y = await asyncio.to_thread(r.expect, "Apply & open", 24, "bg", "accent")
                    await asyncio.to_thread(r.c.gesture, x, y, x, y, 90)
                    await wait_for(lambda: sess.script_hash == scripts.sha(candidate))
                    await wait_for(lambda: not r.c.status()["panel"])
                    self.assertEqual((root / ".jarvis-01").read_text(), candidate)
                    self.assertEqual((root / ".jarvis-02").read_text(), other)
                    self.assertFalse((root / ".update-01").exists())
                    frame = r.capture()
                    self.assertEqual(frame[(180*360+120)*2: (180*360+120)*2+2], bytes.fromhex("ffe0"))
                    refused = await scripts.revision_request(sess, ctx["workspaces"][device], "stage",
                                                             scripts.sha(original), candidate)
                    self.assertFalse(refused["ok"])

                    # Open another app and edit the first by its actual catalog title.
                    await select(2)
                    await wait_for(lambda: sess.script_hash == scripts.sha(other))
                    ctx["llm"].stream.return_value = (swatch, [])
                    result = await scripts.program(Badge(ctx["workspaces"][device], sess), "Restore the left color",
                                                   action="edit", app_title=title.upper())
                    self.assertTrue(result["ok"], result)
                    self.assertEqual(sess.script_hash, scripts.sha(other))
                    await select(1)
                    x, y = await asyncio.to_thread(r.expect, "Discard update", 22)
                    await asyncio.to_thread(r.c.gesture, x, y, x, y, 90)
                    await wait_for(lambda: not (root / ".update-01").exists())
                    self.assertEqual((root / ".jarvis-01").read_text(), candidate)
                    self.assertEqual(sess.script_hash, scripts.sha(other))

                    # Duplicate visible names require selecting a preview before editing.
                    result = await scripts.program(Badge(ctx["workspaces"][device], sess), "Create another app")
                    self.assertTrue(result["ok"], result)
                    ctx["llm"].stream.reset_mock()
                    result = await scripts.program(Badge(ctx["workspaces"][device], sess), "Edit the named app",
                                                   action="edit", app_title=title)
                    self.assertFalse(result["ok"])
                    self.assertIn("Several apps", result["error"])
                    ctx["llm"].stream.assert_not_awaited()

                    # A candidate may pass lint and still fail during Lua startup.
                    broken = candidate.replace("full = true", "full = 1+{}")   # (as long: the candidate is the largest app)
                    staged = await scripts.revision_request(sess, ctx["workspaces"][device], "stage",
                                                            scripts.sha(candidate), broken)
                    self.assertEqual(staged.get("staged"), scripts.sha(broken), staged)
                    previous_slot = r.c.status()["active_slot"]

            with r.boot():
                self.assertEqual(r.c.status()["active_slot"], previous_slot)
                await select(1)
                x, y = await asyncio.to_thread(r.expect, "Apply & open", 24, "bg", "accent")
                await asyncio.to_thread(r.c.gesture, x, y, x, y, 90)
                await asyncio.to_thread(r.expect, "Action failed", 25)
                self.assertEqual(r.c.status()["active_slot"], previous_slot)
                self.assertEqual((root / ".jarvis-01").read_text(), candidate)
                self.assertEqual((root / ".jarvis-02").read_text(), other)
