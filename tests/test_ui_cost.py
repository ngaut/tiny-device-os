"""Home's face within the badge's instruction limits, counted on the Mac before a UI install (the
badge refuses a UI whose shell start or frame runs over: 200 000 and 60 000 instructions). Plain Lua,
milliseconds, no simulator (tests/face_cost.lua)."""
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from test_shell_policy import lua_host  # noqa: E402

START, FRAME = 200_000, 60_000          # the badge's limits (lua_runtime.c, abi/kernel.toml frame_steps)


class FaceCost(unittest.TestCase):
    def test_making_the_face_and_its_frames_leave_room(self):
        run = subprocess.run([str(lua_host()), str(ROOT / "tests/face_cost.lua"), str(ROOT)],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        made, frame = map(int, re.search(r"new (\d+) frame (\d+)", run.stdout).groups())
        self.assertLess(made, START * 0.6, "making the face: the shell's start runs out (an outline made at once did)")
        self.assertLess(frame, FRAME * 0.6, "the face's worst frame leaves the shell too little of a frame")


if __name__ == "__main__":
    unittest.main()
