"""Jarvis's look at the app it wrote (server/jarvis/eyes.py): the badge's {w, h, rgb565} read as a
picture, and no picture taken as no failure. Offline: no badge, no model.
    python -m unittest tests.test_eyes"""
import base64
import io
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis import eyes   # noqa: E402
from jarvis.scripts import install   # noqa: E402


def screen(w=180, h=180, pixel=0x07E0, spot=None):
    raw = bytearray(pixel.to_bytes(2, "little") * (w * h))
    if spot:
        x, y, v = spot
        raw[2 * (y * w + x):2 * (y * w + x) + 2] = v.to_bytes(2, "little")
    return {"w": w, "h": h, "rgb565": base64.b64encode(bytes(raw)).decode()}


class Eyes(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sess = SimpleNamespace(caps={"script"}, script_hash="a" * 64, device="d")
        self.enterContext(patch.object(eyes, "SETTLE", 0))
        self.enterContext(patch.object(install, "revision_source", return_value="local ui = use 'ui'\nui.app{}\n"))

    def badge(self, answer):
        return self.enterContext(patch.object(install, "revision_request", new=AsyncMock(return_value=answer)))

    def test_the_badges_pixels_become_a_picture_the_screens_size(self):
        from PIL import Image
        img = Image.open(io.BytesIO(eyes.png(screen(spot=(90, 90, 0xF800))))).convert("RGB")
        self.assertEqual(img.size, (eyes.SHOWN, eyes.SHOWN))
        self.assertEqual(img.getpixel((5, 5)), (0, 255, 0))                  # green, low byte first
        r, g, b = img.getpixel((181, 181))                                   # the red spot, where it was
        self.assertGreater(r, g)
        for bad in ({"w": 180, "h": 180, "rgb565": "AAAA"}, {"w": 4000, "h": 4000, "rgb565": ""}, {"rgb565": "x"}):
            with self.assertRaises(ValueError):
                eyes.png(bad)

    async def test_a_look_is_the_picture_and_the_words_about_it(self):
        read = self.badge({"ok": True, "screen": screen()})
        seen = await eyes.look(self.sess, {}, fresh=True)
        self.assertEqual(read.await_args.args[::2], (self.sess, "screen"))
        self.assertTrue(seen["url"].startswith("data:image/png;base64,"))
        self.assertIn("Say what it shows, not what was meant", seen["note"])

    async def test_no_picture_is_no_failure(self):
        self.badge({"ok": False, "error": "No app is on the screen."})
        self.assertIsNone(await eyes.look(self.sess, {}, fresh=True))
        self.badge({"ok": True, "screen": {"w": 180, "h": 180, "rgb565": "AAAA"}})     # not what it says it is
        self.assertIsNone(await eyes.look(self.sess, {}, fresh=True))
        self.badge({"error": "The badge did not acknowledge the revision."})
        self.assertIsNone(await eyes.look(self.sess, {}, fresh=True))
        asked = self.badge({"ok": True, "screen": screen()})
        self.assertIsNone(await eyes.look(SimpleNamespace(caps={"battery"}), {}, fresh=True))     # a badge that runs no apps
        asked.assert_not_awaited()

    async def test_an_app_that_keeps_data_is_looked_at_only_where_jarvis_may_read_it(self):
        asked = self.badge({"ok": True, "screen": screen()})
        sess = SimpleNamespace(caps={"script"}, script_hash="a" * 64, device="d")
        keeps = "local ui = use 'ui'\nlocal n = store.get('n')\nui.app{}\n"
        plain = "local ui = use 'ui'\nui.app{view = function() return ui.title 'TiDB' end}\n"
        shared = "local ui = use 'ui'\nui.app{update = function(s, e, fx) fx.recall('weight', 'w') end}\n"
        with patch("jarvis.grants.readable", return_value=False) as readable, patch("jarvis.usage._key", return_value="app1"), \
             patch.object(install, "revision_source", return_value=keeps) as source:
            self.assertIsNone(await eyes.look(sess, {}))                 # changed, keeps data, not let read: no look
            asked.assert_not_awaited()
            readable.assert_called_once_with({}, "app1")
            self.assertIsNotNone(await eyes.look(sess, {}, fresh=True))  # made just now: nothing of theirs in it
            source.return_value = plain
            self.assertIsNotNone(await eyes.look(sess, {}))              # it keeps nothing: nothing kept to show
            source.return_value = "-- a data app\nScreen.app({}, {})\n"
            self.assertIsNone(await eyes.look(sess, {}))                 # a data app's state is kept
            source.return_value = shared                                  # the memory apps share: even a new app
            self.assertIsNone(await eyes.look(sess, {}, fresh=True))     # can show what another remembered
            source.return_value = None
            self.assertIsNone(await eyes.look(sess, {}, fresh=True))     # its code unknown (a USB app): as if it kept data
        with patch("jarvis.grants.readable", return_value=True), patch("jarvis.usage._key", return_value="app1"), \
             patch.object(install, "revision_source", return_value=shared):
            seen = await eyes.look(sess, {}, note=eyes.NOW)
        self.assertEqual(seen["note"], eyes.NOW)

    async def test_only_the_app_the_turn_is_about_is_looked_at(self):
        asked = self.badge({"ok": True, "screen": screen()})
        sess = SimpleNamespace(caps={"script"}, script_hash="b" * 64, device="d")
        plain = "local ui = use 'ui'\nui.app{}\n"
        with patch.object(install, "revision_source", return_value=plain):
            self.assertIsNone(await eyes.look(sess, {}, fresh=True, made="a" * 64))    # the wearer opened another app
            asked.assert_not_awaited()
            self.assertIsNotNone(await eyes.look(sess, {}, fresh=True, made="b" * 64))

            async def switched(*a):                                      # ... or opens one while Jarvis looks
                sess.script_hash = "c" * 64
                return {"ok": True, "screen": screen()}
            self.enterContext(patch.object(install, "revision_request", new=switched))
            self.assertIsNone(await eyes.look(sess, {}, fresh=True, made="b" * 64))
        self.assertIsNone(await eyes.look(SimpleNamespace(caps={"script"}, script_hash=""), {}, fresh=True))   # Home

    async def test_a_look_that_cannot_be_checked_is_no_picture_not_an_error(self):
        self.badge({"ok": True, "screen": screen()})
        sess = SimpleNamespace(caps={"script"}, script_hash="a" * 64, device="d")
        with patch.object(install, "revision_source", side_effect=OSError("the vault is locked")):
            self.assertIsNone(await eyes.look(sess, {}, fresh=True))

    async def test_a_badge_that_never_answers_costs_a_bounded_wait(self):
        import asyncio
        done = asyncio.Event()

        async def slow(*a):
            await asyncio.sleep(0.2)
            done.set()                                                   # (the read is not dropped half way:
            return {"ok": True, "screen": screen()}                      # the badge would refuse the next install)
        self.enterContext(patch.object(install, "revision_request", new=slow))
        self.enterContext(patch.object(eyes, "WAIT", 0.05))
        ctx = {}
        with patch.object(install, "revision_source", return_value="ui.app{}"):
            self.assertIsNone(await eyes.look(self.sess_on("a"), ctx, fresh=True))
        self.assertFalse(done.is_set())
        await asyncio.wait_for(done.wait(), 1)
        await asyncio.sleep(0)
        self.assertEqual(ctx["looks"], set())

    def sess_on(self, letter):
        return SimpleNamespace(caps={"script"}, script_hash=letter * 64, device="d")

if __name__ == "__main__":
    unittest.main()
