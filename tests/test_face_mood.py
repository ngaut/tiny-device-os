"""Home's face shows the mood Jarvis gave its reply (shell_msg {mood}) while it speaks and a while after
(REVIEW voice-16), on the simulator with the real shell."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest

from scripts.journeys.simulator import Disposable

EYES = (70, 80, 290, 215)          # the eyes on Home's face (a mood is their shape), above mouth and caption


def looks(r, n=3):
    """How much of the eyes is drawn, n looks apart: a calm face draws the same every time; a mood
    animates."""
    out = []
    for _ in range(n):
        frame = r.capture()
        out.append(sum(frame[2 * (y * 360 + x):2 * (y * 360 + x) + 2] != b"\0\0"
                       for y in range(EYES[1], EYES[3], 2) for x in range(EYES[0], EYES[2], 2)))
        time.sleep(0.25)
    return out


def usual(values):
    """The look most of them show (a blink may take one)."""
    return Counter(values).most_common(1)[0][0]


def soon(r, want, seconds=4):
    """The usual look, once want(it) holds or the time is up (a loaded machine draws late)."""
    end = time.monotonic() + seconds
    while True:
        seen = usual(looks(r))
        if want(seen) or time.monotonic() > end:
            return seen


class FaceMood(unittest.TestCase):
    def test_the_reply_mood_shows_while_speaking_and_fades_after(self):
        with TemporaryDirectory() as tmp:
            r = Disposable(SimpleNamespace(screens=False, settings=False), Path(tmp), tmp)
            r.seed()
            with r.boot():
                time.sleep(1)
                r.c.command("home")
                r.c.command("online")
                time.sleep(1.5)
                calm = usual(looks(r, 5))
                r.c.command("phase thinking")
                r.c.command('message {"mood":"love"}')
                r.c.command("phase speaking")
                self.assertNotEqual(soon(r, lambda v: v != calm), calm, "the face did not take the reply's mood")
                r.c.command("phase idle")
                time.sleep(0.5)
                self.assertNotEqual(usual(looks(r)), calm, "the mood went at once after the reply")
                time.sleep(4.5)
                self.assertEqual(soon(r, lambda v: v == calm), calm, "the mood stayed past its time")
                r.c.command('message {"mood":"love"}')
                for phase in ("listening", "thinking", "speaking", "idle"):   # a new turn: not the last mood
                    r.c.command("phase " + phase)
                self.assertEqual(soon(r, lambda v: v == calm, 2), calm, "a new turn kept the last reply's mood")


if __name__ == "__main__":
    unittest.main()
