"""Opening an app by voice (server/jarvis/scripts/opening.py): the Kept app whose name the wearer said,
or the only one containing it, whether Jarvis wrote it or it came over USB or Inbox; several or none:
the names, so Jarvis can ask. The badge's tiles read and its open@ are stand-ins: no badge, no model."""
import sys
import tempfile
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
        async def trash_app(sess, ctx, digest):
            self.trashed.append(digest)
            return None
        async def read(sess, ctx, operation, digest="", code=""):
            if operation == "data":
                return {"ok": True, "data": {"day": "2026-12-15", "done": "water,walk"} if digest == "a" * 64 else {}}
            return await catalog(sess, ctx, operation, digest, code)
        self.trashed = []
        saved = install.revision_request, install.open_app, install.trash_app
        install.revision_request, install.open_app, install.trash_app = read, open_app, trash_app
        self.addCleanup(lambda: [setattr(install, n, f) for n, f in
                                 zip(("revision_request", "open_app", "trash_app"), saved)])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        ctx = {"cfg": {"server": {"grants_file": str(Path(folder.name) / "grants.json")}}, "app_dir": Path(folder.name)}
        self.hv = SimpleNamespace(ctx=ctx, sess=SimpleNamespace(script_hash="", device="a1b2c3d4e5f6"))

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



    async def test_remove_moves_the_named_app_to_trash_only(self):
        out = await opening.remove_by_title(self.hv, "focus")
        self.assertEqual((out["ok"], out["moved_to_trash"]), (True, "Focus"))
        self.assertEqual(self.trashed, ["d" * 64])
        several = await opening.remove_by_title(self.hv, "喝水")              # two match: nothing moves
        self.assertFalse(several["ok"])
        self.assertEqual(self.trashed, ["d" * 64])

    async def test_data_is_read_only_after_the_wearer_agrees(self):
        """The model judges the wearer's answer; code holds it to having asked about that app, and to
        the wearer's reply (a later turn), so it cannot ask and agree for them in one turn."""
        from jarvis import grants
        wearer_turn = lambda: grants.turn_started(self.hv.ctx)             # (each wearer turn starts here)
        wearer_turn()
        self.assertIn("Ask the user first", (await opening.data_by_title(self.hv, "habits", allowed=True))["error"])
        first = await opening.data_by_title(self.hv, "habits")
        self.assertEqual((first["ok"], first.get("needs_consent")), (False, True))       # asked, not read
        same_turn = await opening.data_by_title(self.hv, "habits", allowed=True)
        self.assertIn("Wait for the user's answer", same_turn["error"])
        wearer_turn()                                                      # "sure, go ahead"
        other = await opening.data_by_title(self.hv, "focus", allowed=True)
        self.assertIn("Ask the user first", other["error"])                # (the agreement was about Habits)
        out = await opening.data_by_title(self.hv, "habits", allowed=True)
        self.assertEqual((out["ok"], out["app"], out["data"]["done"]), (True, "Habits 习惯", "water,walk"))
        wearer_turn()
        self.assertTrue((await opening.data_by_title(self.hv, "habits"))["ok"])          # kept: not asked again
        self.assertTrue((await opening.data_by_title(self.hv, "focus")).get("needs_consent"))   # per app
        stopped = await opening.data_by_title(self.hv, "habits", stop=True)
        self.assertEqual(stopped["reading"], "stopped")
        self.assertTrue((await opening.data_by_title(self.hv, "habits")).get("needs_consent"))

    async def test_the_owners_admin_call_reads_without_asking(self):
        out = await opening.data_by_title(self.hv, "focus", asked_by_owner=True)
        self.assertEqual((out["ok"], out["data"]), (True, "nothing saved yet"))

if __name__ == "__main__":
    unittest.main()
