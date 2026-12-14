"""Opening an app by voice (server/jarvis/scripts/opening.py): the Kept app whose name the wearer said,
or the only one containing it, whether Jarvis wrote it or it came over USB or Inbox; several or none:
the names, so Jarvis can ask. The badge's tiles read and its open@ are stand-ins: no badge, no model."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis.scripts import install, opening  # noqa: E402

KEPT = [{"title": "Habits 习惯", "id": "a" * 64, "jarvis": True}, {"title": "喝水记录", "id": "b" * 64, "jarvis": True},
        {"title": "喝水记 14", "id": "c" * 64, "jarvis": True}, {"title": "Focus", "id": "d" * 64, "jarvis": False}]


class AppOpen(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.opened = []
        async def catalog(sess, ctx, operation, digest="", code=""):
            # tiles lists every Kept app; catalog (Jarvis apps only) would miss Focus, a USB app.
            return {"ok": True, "apps": KEPT} if operation == "tiles" else {"ok": False, "error": "wrong read"}
        async def open_app(sess, ctx, digest):
            self.opened.append(digest)
            return None
        saved = install.revision_request, install.open_app
        install.revision_request, install.open_app = catalog, open_app
        self.addCleanup(lambda: setattr(install, "revision_request", saved[0]) or setattr(install, "open_app", saved[1]))
        self.hv = SimpleNamespace(ctx={}, sess=SimpleNamespace(script_hash=""))

    async def test_by_its_name_or_words_of_it(self):
        self.assertEqual(await opening.open_by_title(self.hv, "focus"), {"ok": True, "opened": "Focus"})
        self.assertEqual((await opening.open_by_title(self.hv, "habits"))["opened"], "Habits 习惯")
        self.assertEqual((await opening.open_by_title(self.hv, "喝水记录"))["opened"], "喝水记录")   # exact beats contains
        self.assertEqual(self.opened, ["d" * 64, "a" * 64, "b" * 64])

    async def test_several_or_none_give_the_names_to_ask_with(self):
        several = await opening.open_by_title(self.hv, "喝水")
        self.assertEqual((several["ok"], several["apps"]), (False, ["喝水记录", "喝水记 14"]))
        none = await opening.open_by_title(self.hv, "chess")
        self.assertEqual((none["ok"], len(none["apps"])), (False, 4))
        self.assertEqual(self.opened, [])


if __name__ == "__main__":
    unittest.main()
