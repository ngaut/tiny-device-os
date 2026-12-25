"""Home's face within the badge's instruction limits, counted on the Mac before a UI install (the
badge refuses a UI whose shell start or frame runs over: 200 000 and 60 000 instructions). Plain Lua,
milliseconds, no simulator (tests/face_cost.lua). And a frame of an app's shapes, laid out as the badge
and as the check do it (tests/layout_cost.lua)."""
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from test_shell_policy import lua_host  # noqa: E402

START, FRAME = 200_000, 60_000          # the badge's limits (lua_runtime.c, abi/kernel.toml frame_steps)


class LayoutCost(unittest.TestCase):
    def test_a_frame_of_shapes_costs_the_badge_what_the_check_counts(self):
        """The badge lays a frame out with its surface's memory, the check without: for a group of plain
        shapes the two cost the same, moving or still. (Reuse once compared and remembered every shape,
        three times the instructions of laying it out: an animation the check passed at 45 000 a frame
        took over 60 000 on the badge, where the kernel cuts a frame off.)"""
        run = subprocess.run([str(lua_host()), str(ROOT / "tests/layout_cost.lua"), str(ROOT)],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        cost = {name: (int(b), int(c)) for name, b, c in re.findall(r"(\w+) badge (\d+) check (\d+)", run.stdout)}
        self.assertEqual(set(cost), {"moving", "still", "labels"}, run.stdout)
        for name in ("moving", "still"):
            badge, check = cost[name]
            self.assertLess(badge, check * 1.1, f"{name}: the badge's layout costs more than the check counts")
            self.assertLess(badge, 8_000, f"{name}: 70 plain shapes laid out (6 400 when this was written)")
        badge, check = cost["labels"]
        self.assertLess(badge, check * 1.5, "labels: remembering them costs little more than laying them out")
        print(f"A frame of 70 shapes: {cost['moving'][0]} instructions moving, {cost['still'][0]} still.")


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
