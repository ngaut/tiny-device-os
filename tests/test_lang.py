"""The system UI's languages (badge_scripts/lib/lang.lua): its lookups in plain Lua, and each table's
words against the badge's font and the English keys they translate."""
from pathlib import Path
import re
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tests"))
from jarvis.scripts.screens import BADGE_GLYPHS  # noqa: E402
from jarvis import badge, config, turn  # noqa: E402
from jarvis.scripts import install  # noqa: E402
from test_shell_policy import lua_host  # noqa: E402

SOURCE = (ROOT / "badge_scripts/lib/lang.lua").read_text(encoding="utf-8")
PAIRS = re.findall(r"\['((?:[^'\\]|\\.)*)'\] = '((?:[^'\\]|\\.)*)'", SOURCE)


class Lang(unittest.TestCase):
    def test_lookups(self):
        run = subprocess.run([str(lua_host()), str(ROOT / "tests/lang_lib.lua"), str(ROOT)],
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("checks passed", run.stdout)

    def test_every_word_has_its_values_and_the_font_draws_it(self):
        self.assertGreater(len(PAIRS), 250)
        for key, said in PAIRS:
            with self.subTest(key=key):
                self.assertEqual(sorted(re.findall(r"%[st]", key)), sorted(re.findall(r"%[st]", said)))
                missing = {c for c in said if ord(c) > 126 and c not in BADGE_GLYPHS}
                self.assertFalse(missing, f"not in the badge's font: {''.join(sorted(missing))}")

    def test_each_language_is_named_in_itself_and_drawable(self):
        names = dict(re.findall(r"(\w+) = '([^']+)'", SOURCE.split("L.NAMES = {", 1)[1].split("}", 1)[0]))
        codes = re.findall(r"'(\w+)'", SOURCE.split("L.CODES = {", 1)[1].split("}", 1)[0])
        self.assertEqual(set(codes), set(names))
        for name in names.values():
            self.assertFalse({c for c in name if ord(c) > 126 and c not in BADGE_GLYPHS}, name)


class JarvisSpeaksIt(unittest.TestCase):
    """The shell says its language as it starts and on coming online; Jarvis tells the model."""

    def test_the_shell_says_it_and_the_model_is_told(self):
        import copy
        import tempfile
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            cfg = copy.deepcopy(config.DEFAULTS)
            for name in ("standing", "home", "memory", "grants"):
                cfg["server"][f"{name}_file"] = str(Path(folder) / f"{name}.json")
            ctx = {"cfg": cfg, "app_dir": Path(folder), "sessions": {}}
            sess = SimpleNamespace(caps=set(), state={}, script_hash=None, widget=None, asking=None,
                                   shell_up=SimpleNamespace(set=lambda: None))
            hv = SimpleNamespace(ctx=ctx, state={}, sess=sess)
            self.assertNotIn("the badge's language", turn.live_status(hv, set()))   # (English: nothing added)
            install.handle(sess, ctx, {"type": "script_event", "name": "language", "data": {"lang": "zh"}})
            self.assertIn("the badge's language (the user chose it): Chinese", turn.live_status(hv, set()))
            self.assertEqual(badge.Badge(ctx, sess).language, "Chinese (简体中文)")
            install.handle(sess, ctx, {"type": "script_event", "name": "language", "data": {"lang": "klingon"}})
            self.assertEqual(ctx["language"], "zh", "an unknown code changes nothing")
            self.assertEqual(set(badge.LANGUAGES), set(re.findall(r"'(\w+)'", SOURCE.split("L.CODES = {", 1)[1]
                                                                    .split("}", 1)[0])), "Jarvis knows each")


if __name__ == "__main__":
    unittest.main()
