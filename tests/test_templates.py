"""App templates (server/jarvis/scripts/templates.py, badge_scripts/templates/): every template, in each
of its shapes, passes the writer's lint and the badge's check; parameters are checked and can never
become code; badge_template installs a new Kept app at once and keeps its intent. No model, no badge."""
import asyncio
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "server")]
from jarvis import grants  # noqa: E402
from jarvis.scripts import templates as T, writer  # noqa: E402
from scripts.checkout_tmp import TMP  # noqa: E402

FOLDER = ROOT / "badge_scripts" / "templates"
CHECK = TMP / "check_app"
LIBS = writer.program_libraries({"cfg": {"server": {"scripts_dir": str(ROOT / "badge_scripts")}}})
SHAPES = {
    "timer": [("Tea", {"presets": [3]}), ("番茄钟", {"presets": [25, 5, 15, 50], "language": "zh"})],
    "checklist": [("Morning", {"items": ["Brush teeth"]}), ("早上", {"items": [f"事情 {i}" for i in range(20)], "language": "zh"})],
    "counter": [("Water", {"counters": ["Water"]}), ("喝水", {"counters": ["水", "茶", "咖啡", "果汁"], "goal": 8, "language": "zh"}),
                ("Push-ups", {"counters": ["Push-ups"], "goal": 50, "daily": True})],
    "flashcards": [("Hiragana", {"cards": [["あ", "a"]]}), ("首都", {"cards": [[f"国家 {i}", f"城市 {i}"] for i in range(50)], "language": "zh"})],
}


def badge_check(code):
    with tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False, encoding="utf-8") as f:
        f.write(code)
    try:
        return subprocess.run([str(CHECK), f.name], capture_output=True, text=True, timeout=60,
                              env=dict(os.environ, ASAN_OPTIONS="detect_leaks=0")).stdout.strip()
    finally:
        os.unlink(f.name)


class Templates(unittest.TestCase):
    def test_every_template_is_described_and_has_shapes(self):
        self.assertEqual(set(T.TEMPLATES), set(SHAPES))
        self.assertEqual({p.stem for p in FOLDER.glob("*.lua")}, set(T.TEMPLATES))
        for name in T.TEMPLATES:
            self.assertIn(name + ":", T.describe())

    @unittest.skipUnless(CHECK.exists(), "build the simulator first: firmware/ear-voice/tests/host/build.sh")
    def test_each_shape_passes_lint_and_the_badges_check(self):
        for name, shapes in SHAPES.items():
            for title, params in shapes:
                with self.subTest(template=name, title=title):
                    code = T.render(FOLDER, name, title, params)
                    self.assertTrue(code.startswith("-- jarvis-app "))
                    self.assertIsNone(writer.lint(code, set(), LIBS))
                    self.assertEqual(badge_check(code), "ok")

    def test_parameters_are_checked(self):
        bad = [("timer", {"presets": []}), ("timer", {"presets": [0]}), ("timer", {"presets": [1, 2, 3, 4, 5]}),
               ("timer", {"presets": ["5"]}), ("checklist", {"items": [""]}), ("checklist", {"items": ["x" * 61]}),
               ("counter", {"counters": ["a"], "goal": 0}), ("counter", {"counters": ["a"], "goal": True}),
               ("counter", {"counters": ["a"], "daily": "yes"}),
               ("flashcards", {"cards": [["only a front"]]}), ("nope", {}), ("checklist", None)]
        for name, params in bad:
            with self.subTest(name=name, params=params), self.assertRaises(ValueError):
                T.check(name, params)
        self.assertEqual(T.check("counter", {"counters": ["  Water  glasses "]}), {"language": "en", "counters": ["Water glasses"]})
        self.assertEqual(T.check("timer", {"presets": [5], "language": "fr"})["language"], "en")
        with self.assertRaises(ValueError):
            T.render(FOLDER, "timer", "", {"presets": [5]})

    def test_a_parameter_never_becomes_code(self):
        sneaky = 'x" .. os.exit() .. "\\\n]]--'
        code = T.render(FOLDER, "checklist", "Safe", {"items": [sneaky]})
        line = next(l for l in code.splitlines() if l.startswith("local P = "))
        self.assertNotIn('" .. os.exit', line)          # the quote is escaped, so the call stays text
        self.assertIn("\\034", line)                     # a quote, as Lua's decimal escape
        self.assertEqual(code.count("\n"), (FOLDER / "checklist.lua").read_text().count("\n") + 1)


class Install(unittest.IsolatedAsyncioTestCase):
    async def test_installs_a_new_kept_app_and_keeps_its_intent(self):
        from jarvis.badge import Badge
        with tempfile.TemporaryDirectory() as tmp:
            ctx = {"cfg": {"server": {"scripts_dir": str(ROOT / "badge_scripts")}}, "app_dir": Path(tmp)}
            sess = SimpleNamespace(script_hash="b" * 64, script_note="generated", files={})
            hv = Badge(ctx, sess)
            with patch("jarvis.scripts.install.try_on", new=AsyncMock(return_value=None)) as try_on, \
                 patch("jarvis.scripts.install.settled", new=AsyncMock()), \
                 patch.object(grants, "set_program") as granted, \
                 patch("jarvis.vault.remember_ask") as remember:
                result = await T.install(hv, "a tea timer", "timer", "Tea", {"presets": [3, 5]})
                bad = await T.install(hv, "a timer", "timer", "Tea", {"presets": []})
            self.assertTrue(result["ok"], result)
            code = try_on.await_args.args[2]
            self.assertEqual(try_on.await_args.kwargs["command"], "new@" + "b" * 64)
            self.assertTrue(code.startswith("-- jarvis-app ") and " Tea\n" in code)
            self.assertEqual(granted.call_args.args[2], set())                       # it needs no permission
            self.assertIn("template timer", remember.call_args.args[3])
            self.assertTrue((Path(tmp) / ".revisions").is_dir())
            self.assertFalse(bad["ok"])
            self.assertEqual(try_on.await_count, 1)                                  # a bad one is never sent

    def test_programs_may_not_install_apps(self):
        self.assertIn("badge_template", grants.ADMIN_TOOLS)
        self.assertFalse(grants.tool_ok("badge_template", set(grants.PERMS)))


if __name__ == "__main__":
    unittest.main()
