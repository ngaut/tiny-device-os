"""The app corpus (tests/apps/*.lua) and the writer's examples, under the badge's check (badge_scripts/UX.md):
every app breaks the rule it says (-- ux-expect: rule) and the good ones, and every example in the writer's
prompt, pass. check_app is the badge's kernel, fonts and system libraries on this machine
(firmware/ear-voice/tests/host/build.sh). No model, no badge, no network."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "server"))
from checkout_tmp import TMP  # noqa: E402
from jarvis.scripts import prompts  # noqa: E402

CHECK = TMP / "check_app"
APPS = sorted((ROOT / "tests" / "apps").glob("*.lua"))


def check(path):
    """What the badge's check says about the app at path: 'ok' or the flaw."""
    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0")
    out = subprocess.run([str(CHECK), str(path)], capture_output=True, text=True, timeout=60, env=env)
    return out.stdout.strip()


def expected(code):
    m = re.search(r"^-- ux-expect: (\S+)", code, re.M)
    return m[1] if m and m[1] != "none" else None


@unittest.skipUnless(CHECK.exists(), "build the simulator first: firmware/ear-voice/tests/host/build.sh")
class AppCorpus(unittest.TestCase):
    def test_every_rule_catches_its_apps_and_good_apps_pass(self):
        self.assertTrue(APPS, "tests/apps holds the corpus")
        for app in APPS:
            with self.subTest(app=app.name):
                said, rule = check(app), expected(app.read_text())
                if rule:
                    self.assertTrue(said.startswith(rule + ":"), said)
                    self.assertIn("After: ", said)
                else:
                    self.assertEqual(said, "ok")

    def test_the_writers_examples_pass(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, text in prompts.EXAMPLES.items() | {("group", prompts.GROUP_EXAMPLE)}:
                with self.subTest(example=name):
                    path = Path(folder) / f"{name}.lua"
                    path.write_text(re.search(r"```lua\n(.*?)```", text, re.S)[1])
                    self.assertEqual(check(path), "ok")


if __name__ == "__main__":
    unittest.main()
