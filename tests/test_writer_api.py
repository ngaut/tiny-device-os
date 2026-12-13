"""The writer's reference to the ui library is written once, beside each builder in badge_scripts/lib/ui.lua
(`--@ row` / `--@ shape` lines, prompts.ui_reference), and agrees with the library: every name the writer
is told exists, every builder an app may use is told, and the badge's copy carries none of it."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "server")]
from jarvis.lua_source import compact  # noqa: E402
from jarvis.scripts import prompts  # noqa: E402

UI = (ROOT / "badge_scripts" / "lib" / "ui.lua").read_text(encoding="utf-8")
# ui names apps are not told about: the shell's (show, hit, box, forget, icon, target) and helpers the
# prompt describes in words (fit, lines, readout; zones arrive as numbers).
SHELL_ONLY = {"show", "hit", "box", "forget", "icon", "target", "fit", "lines", "readout", "zones"}


class WriterApi(unittest.TestCase):
    def test_the_reference_comes_from_ui_lua(self):
        rows, shapes = prompts.ui_reference("row"), prompts.ui_reference("shape")
        self.assertTrue(rows.startswith("  ui.title(") and "\n  ui.gap(px)" in rows, rows)
        self.assertIn("(ids 1, 2, 3...)", rows)                   # a `--@ row+` line continues the one before
        self.assertTrue(shapes.startswith("  ui.rect{") and "ui.button{" in shapes, shapes)
        system = prompts.gen_system(set(), interaction="static")
        self.assertIn(rows, system)
        self.assertIn(shapes, system)
        self.assertNotIn("@ROWS@", system)
        self.assertNotIn("@SHAPES@", system)

    def test_the_writer_is_told_only_what_exists_and_all_an_app_may_use(self):
        told = set(re.findall(r"\bui\.([a-z_]+)", prompts.gen_system(set(), interaction="static")))
        defined = set(re.findall(r"^function ui\.([a-z_]+)", UI, re.M)) | set(re.findall(r"^ui\.([a-z_]+)", UI, re.M)) \
            | {"colors", "zones", "fit", "readout", "lines", "app"}       # (set on one line: ui.colors, ui.zones = ...)
        self.assertEqual(told - defined, set(), "the writer is told of ui names the library lacks")
        self.assertEqual(defined - told - SHELL_ONLY, set(), "a builder apps may use is missing from the reference")

    def test_the_badge_carries_none_of_it(self):
        self.assertNotIn("--@", compact(UI.encode()).decode())
        self.assertEqual(compact(UI.encode()).decode().count("\n"), UI.count("\n"))   # lines kept: errors point right


if __name__ == "__main__":
    unittest.main()
