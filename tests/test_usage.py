"""Which apps the wearer uses (server/jarvis/usage.py): opens, the last one and the time on screen,
recorded from the badge's activity, an app's versions together, and the apps_list tool's answer.
A local vault in a temporary folder; the badge's Kept read is a stand-in. No badge, no model.

    .venv/bin/python -m unittest tests.test_usage
"""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis import usage, vault  # noqa: E402
from jarvis.registry import LocalSQL  # noqa: E402
from jarvis.scripts import install  # noqa: E402

DEVICE, DAY = "a1b2c3d4e5f6", 86400
HABITS_1 = "-- jarvis-app " + "1" * 32 + " Habits\nlocal ui = use 'ui'\n"
HABITS_2 = HABITS_1 + "-- v2\n"


class Usage(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.vault = vault.Vault(LocalSQL(Path(folder.name) / "vault.sqlite3", "app vault"))
        self.ctx = {"vault": self.vault}
        self.sess = SimpleNamespace(device=DEVICE, script_hash="")
        for code in (HABITS_1, HABITS_2):
            self.vault.keep(DEVICE, code, now=1000)

    def test_opens_and_time_on_screen_count_every_version_together(self):
        h1, h2, usb = install.sha(HABITS_1), install.sha(HABITS_2), "f" * 64
        usage.on_activity(self.sess, self.ctx, h1, "generated", now=10_000)
        usage.on_activity(self.sess, self.ctx, h1, "generated", now=10_001)        # told twice: one open
        usage.on_activity(self.sess, self.ctx, usb, "local app", now=10_600)        # Habits 10 min
        usage.on_activity(self.sess, self.ctx, "", "parked", now=10_660)            # Home: the USB app 1 min
        usage.on_activity(self.sess, self.ctx, h2, "generated", now=20_000)
        usage.on_activity(self.sess, self.ctx, "", "parked", now=20_000 + 5 * 3600)  # left open: at most 3 h
        use = self.vault.usage(DEVICE)
        self.assertEqual(use["1" * 32]["opens"], 2)                                 # (the app's id: both versions)
        self.assertEqual(use["1" * 32]["last_opened"], 20_000)
        self.assertEqual(use["1" * 32]["seconds"], 600 + usage.MAX_SPAN)
        self.assertEqual((use[usb]["opens"], use[usb]["seconds"]), (1, 60))

    async def test_apps_list_puts_the_used_first_and_says_when(self):
        h2, usb, never = install.sha(HABITS_2), "f" * 64, "e" * 64
        now = __import__("time").time()
        usage.on_activity(self.sess, self.ctx, usb, "local app", now=now - 3 * DAY)
        usage.on_activity(self.sess, self.ctx, h2, "generated", now=now - 100)
        tiles = [{"title": "Never", "id": never, "jarvis": False}, {"title": "Swatch", "id": usb, "jarvis": False},
                 {"title": "Habits", "id": h2, "jarvis": True}]
        async def kept(sess, ctx, operation, digest="", code=""):
            return {"ok": True, "apps": tiles} if operation == "tiles" else {"ok": False}
        saved = install.revision_request
        install.revision_request = kept
        self.addCleanup(setattr, install, "revision_request", saved)
        out = await usage.apps_list(SimpleNamespace(sess=self.sess, ctx=self.ctx))
        self.assertTrue(out["ok"])
        self.assertEqual([a["title"] for a in out["apps"]], ["Habits", "Swatch", "Never"])
        self.assertEqual(out["apps"][0]["last_opened"], "today")
        self.assertEqual(out["apps"][1]["last_opened"], "3 days ago")
        self.assertEqual((out["apps"][2]["opens"], out["apps"][2]["from"]), (0, "USB or Inbox"))
        self.assertIn("never", out["apps"][2]["last_opened"])


if __name__ == "__main__":
    unittest.main()
