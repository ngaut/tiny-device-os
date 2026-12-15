"""A crash of an app Jarvis wrote: Jarvis offers the fix on the badge once a revision, and the writer
runs only when the wearer taps it (server/jarvis/scripts/repair.py). The badge_ask and the writer
are stand-ins: no badge, no model, no bill."""
import asyncio
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis.scripts import install, repair, widgets, writer  # noqa: E402

APP = "-- jarvis-app " + "a" * 32 + " 摇摇躲星：倾斜躲陨石\nlocal ui = use 'ui'\n"


class Repair(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.asked, self.programs, self.cards, self.pick = [], [], [], None
        async def ask(hv, args):
            self.asked.append(args["questions"][0])
            return {"ok": True, "answers": [{"picked": [self.pick]}]} if self.pick else {"ok": True, "cancelled": True}
        async def program(hv, request, action="create", **kw):
            self.programs.append((request, action, hv.app_at_request))
            return {"ok": True}
        async def show(hv, args, keep=True):
            self.cards.append(dict(args, keep=keep))
            return {"ok": True}
        saved = widgets.ask, writer.program, widgets.show, install.revision_source
        widgets.ask, writer.program, widgets.show = ask, program, show
        install.revision_source = lambda ctx, sess, digest=None: APP
        self.addCleanup(lambda: setattr(widgets, "ask", saved[0]) or setattr(writer, "program", saved[1])
                        or setattr(widgets, "show", saved[2]) or setattr(install, "revision_source", saved[3]))
        self.sess = SimpleNamespace(script_hash="h1", script_note="generated", asking=None, turn_task=None)
        self.ctx = {}

    async def crash(self, error="[string \"kept\"]:28: attempt to index a nil value"):
        task = repair.crashed(self.sess, self.ctx, error)
        if task:
            await task
        return task

    async def test_fix_it_has_the_writer_edit_that_revision_with_the_error(self):
        self.pick = "修复"
        await self.crash()
        self.assertEqual(self.asked[0]["question"], "摇摇躲星出错了，修复吗？")
        request, action, at = self.programs[0]
        self.assertEqual((action, at), ("edit", ("h1", "generated")))
        self.assertIn("attempt to index a nil value", request)
        self.assertEqual(self.cards[-1]["rows"], [{"text": "修好了"}])
        self.assertFalse(self.cards[-1]["keep"])            # (Jarvis's own note: never what "keep it" keeps)

    async def test_one_offer_a_revision_and_none_while_busy(self):
        self.pick = "以后再说"
        await self.crash()
        self.assertIsNone(await self.crash())              # the same revision crashing again: no second ask
        self.assertEqual((len(self.asked), self.programs), (1, []))   # declined: the model never ran
        self.sess.script_hash = "h2"                       # a new revision may be offered again ...
        self.sess.asking = object()                        # ... but not over another question
        self.assertIsNone(await self.crash())
        self.sess.asking = None
        self.sess.turn_task = asyncio.get_running_loop().create_future()   # nor during a turn
        self.assertIsNone(await self.crash())

    async def test_only_apps_jarvis_wrote(self):
        self.sess.script_note = "local"
        self.assertIsNone(await self.crash())
        self.assertEqual(self.asked, [])


if __name__ == "__main__":
    unittest.main()
