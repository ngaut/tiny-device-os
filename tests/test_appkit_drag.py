"""appkit's drags in plain Lua with a stubbed runtime (no simulator): every drag an app is given ends,
with 'up' or 'cancel', even when the release is lost on its way (REVIEW.md touch-13)."""
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_shell_policy import lua_host  # noqa: E402 (the badge's Lua, built once)

ROOT = Path(__file__).resolve().parents[1]


class AppkitDrag(unittest.TestCase):
    def test_every_drag_ends(self):
        run = subprocess.run([str(lua_host()), str(ROOT / "tests/appkit_drag.lua"), str(ROOT)],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertRegex(run.stdout, r"ok \d+")


if __name__ == "__main__":
    unittest.main()
