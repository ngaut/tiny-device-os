"""Guides (server/jarvis/guides.py): a format only one tool needs is read by the model when it uses that
tool, not sent with every turn. Every guide a tool names exists and says what the checks enforce; a refusal
or a read carries the guide along once a conversation; the tools' text stays within what a turn should carry."""
import json
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
from jarvis import face, guides, tools  # noqa: E402
from jarvis.scripts import screens  # noqa: E402

CAPS = {"script", "battery"}


def objects(text):
    """Every {...} of a text that reads as JSON (a guide's examples)."""
    out, depth, start = [], 0, None
    for i, ch in enumerate(text):
        if ch == "{":
            start, depth = (i if depth == 0 else start), depth + 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0:
                try:
                    out.append(json.loads(text[start:i + 1]))
                except ValueError:
                    pass
    return out


class Guides(unittest.TestCase):
    def test_every_guide_a_tool_names_exists_and_every_guide_is_named(self):
        text = json.dumps(tools.schemas(CAPS), ensure_ascii=False)
        named = set(re.findall(r"guide '([a-z ]+)'", text))
        self.assertEqual(named, set(guides.GUIDES))
        self.assertEqual(tools.SPECS["guide"]["parameters"]["properties"]["topic"]["enum"], list(guides.GUIDES))

    def test_the_tool_answers_with_the_text_and_refuses_an_unknown_topic(self):
        self.assertEqual(guides.tool(None, {"topic": "face"}), {"ok": True, "guide": guides.GUIDES["face"]})
        self.assertIn("data app, face", guides.tool(None, {"topic": "apps"})["error"])
        for topic, text in guides.GUIDES.items():
            self.assertTrue(text.startswith(guides.MARK.format(topic=topic)), topic)

    def test_the_data_app_guides_examples_pass_jarvis_own_check(self):
        apps = [o for o in objects(guides.GUIDES["data app"]) if isinstance(o, dict) and "rows" in o]
        self.assertGreaterEqual(len(apps), 3)                       # (a counter, a timer, flashcards)
        for app in apps:
            screens.app_of(app)
        for word in ("state", "daily", "history", "pages", "timers", "rows", "picture", "clear_done", "ago(minutes)"):
            self.assertIn(word, guides.GUIDES["data app"])

    def test_the_face_guide_names_every_part_the_check_takes(self):
        for part in face.FORMAT:
            self.assertIn(f"\n{part}: ", guides.GUIDES["face"])
        props = set(tools.SPECS["badge_face"]["parameters"]["properties"])
        self.assertEqual(props, set(face.FORMAT) | {"reset"})        # (tools._check drops an argument it has no entry for)
        self.assertEqual(face.check({"eyes": {"shape": face.EYES[0]}, "brows": "none"})["brows"], "none")

    def test_a_guide_rides_along_once_a_conversation(self):
        hv = SimpleNamespace(sess=SimpleNamespace(history=[]), turn_messages=[])
        refused = guides.attach(hv, "data app", {"ok": False, "error": "rows: a list"})
        self.assertEqual(refused["format"], guides.GUIDES["data app"])
        hv.turn_messages = [{"role": "tool", "tool_call_id": "1", "content": json.dumps(refused, ensure_ascii=False)}]
        self.assertTrue(guides.known(hv, "data app"))
        self.assertEqual(guides.attach(hv, "data app", {"ok": False, "error": "again"}), {"ok": False, "error": "again"})
        self.assertFalse(guides.known(hv, "face"))
        hv.turn_messages, hv.sess.history = [], [{"role": "tool", "content": json.dumps(guides.tool(None, {"topic": "face"}))}]
        self.assertTrue(guides.known(hv, "face"))                   # (read in an earlier turn: still in the history)

    def test_what_every_turn_carries_stays_small(self):
        """The tools' whole text, sent with every turn: a format that grows it past this belongs in a guide."""
        size = len(json.dumps(tools.schemas(CAPS), ensure_ascii=False))
        self.assertLess(size, 20000, "a tool's format grew the text every turn carries: move it to a guide")
        for name in ("badge_app", "badge_face"):
            spec = next(t for t in tools.schemas(CAPS) if t["function"]["name"] == name)
            self.assertLess(len(json.dumps(spec, ensure_ascii=False)), 2600, name)


class TheTools(unittest.IsolatedAsyncioTestCase):
    async def test_a_refused_app_or_face_carries_its_format_for_the_next_try(self):
        import tempfile
        from jarvis.scripts import dataapps
        with tempfile.TemporaryDirectory() as tmp:
            ctx = {"cfg": {"server": {"face_file": str(Path(tmp) / "face.json")}}}
            hv = SimpleNamespace(sess=SimpleNamespace(history=[]), turn_messages=[], ctx=ctx)
            refused = await dataapps.tool(hv, {"action": "create", "title": "Water", "app": {"rows": "nonsense"}})
            self.assertEqual((refused["ok"], refused["format"]), (False, guides.GUIDES["data app"]))
            self.assertNotIn("format", await dataapps.tool(hv, {"action": "keep", "title": "Water"}))   # (nothing to write)
            styled = await face.tool(hv, {"eyes": {"shape": "triangle"}})
            self.assertEqual((styled["ok"], styled["format"]), (False, guides.GUIDES["face"]))
            hv.turn_messages = [{"role": "tool", "content": json.dumps(styled, ensure_ascii=False)}]
            self.assertNotIn("format", await face.tool(hv, {"eyes": {"shape": "triangle"}}))


if __name__ == "__main__":
    unittest.main()
