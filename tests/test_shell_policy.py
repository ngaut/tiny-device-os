"""The shell's pure decisions (gestures.lua) against the screen contract (display.zones), in plain
Lua on the Mac: milliseconds, no simulator. Also checks the Jarvis app guide quotes the contract."""
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT))
from scripts.checkout_tmp import TMP  # noqa: E402 (this checkout's build)
LUA = ROOT / "firmware/common/lua"
RUNNER = ROOT / "firmware/ear-voice/tests/host/lua_run.c"
BINARY = TMP / "lua_host_plain"


def lua_host():
    """Build the badge's own Lua as a plain interpreter once (a few seconds), then reuse it."""
    sources = sorted(LUA.glob("*.c")) + [RUNNER]
    if not BINARY.exists() or BINARY.stat().st_mtime < max(p.stat().st_mtime for p in sources):
        subprocess.run(["cc", "-O1", "-w", "-DLUAI_MAXCCALLS=40", "-DLUA_BADGE", f"-I{LUA}",
                        *map(str, sources), "-lm", "-o", str(BINARY)], check=True)
    return BINARY


class ShellPolicy(unittest.TestCase):
    def test_routes_and_status_against_the_screen_contract(self):
        run = subprocess.run([str(lua_host()), str(ROOT / "tests/shell_policy.lua"), str(ROOT)],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertRegex(run.stdout, r"^ok \d{3,}")

    def test_app_controls_are_finger_sized(self):
        run = subprocess.run([str(lua_host()), str(ROOT / "tests/display_controls.lua"), str(ROOT)],
                             capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertRegex(run.stdout, r"^ok \d{2,}")

    def test_the_app_guide_quotes_the_contract(self):
        from jarvis import scripts
        z = scripts.ZONES
        self.assertEqual((z["size"], z["square"], z["strip"], z["status"]), (360, 60, 60, 30))
        for text in (f"safe radius {z['safe']}", f"y={z['strip']}..{z['size'] - z['strip'] - 1}"):
            self.assertIn(text, scripts.GEN_SYSTEM)
        self.assertIn(f"above y={z['status']}", scripts.LIVE_PICKER_GUIDE)
        self.assertIn(f"at least {z['tap']}px wide and tall", scripts.DISPLAY_GUIDE)
        self.assertIn(f"Leave {z['gap']}px between", scripts.DISPLAY_GUIDE)
        self.assertNotIn("@", scripts.DISPLAY_GUIDE)


if __name__ == "__main__":
    unittest.main()
