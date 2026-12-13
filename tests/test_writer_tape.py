"""The writer's tape (server/jarvis/scripts/tape.py) and the replay's verdicts (scripts/writer_replay.py):
what is recorded, that it stays bounded and never fails an install, and how then and now compare."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "server")]
from jarvis.scripts import tape  # noqa: E402


class Tape(unittest.TestCase):
    def test_records_each_attempt_with_its_outcome(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx = {"cfg": {"server": {"scripts_dir": tmp}}}
            tape.record(ctx, request="a timer", interaction="animated", allowed={"speak"}, action="create",
                        attempt=1, system="the prompt", text="```lua\nshow()\n```", outcome="Lua syntax error: x")
            tape.record(ctx, request="a timer", interaction="animated", allowed=set(), action="create",
                        attempt=2, system="the prompt", text="```lua\nok()\n```", outcome=None)
            recs = tape.read(tape.path(ctx))
            self.assertEqual([r["attempt"] for r in recs], [1, 2])
            self.assertEqual(recs[0]["allow"], ["speak"])
            self.assertEqual([r["outcome"] for r in recs], ["Lua syntax error: x", "ok"])
            self.assertEqual(recs[0]["system"], recs[1]["system"])       # the same prompt, the same hash
            self.assertEqual(tape.path(ctx), Path(tmp) / ".evals" / "writer.jsonl")

    def test_bounded_and_never_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "t.jsonl"
            for i in range(30):
                tape.append(file, {"text": str(i)})
            tape.trim(file, keep=5)
            self.assertEqual([r["text"] for r in tape.read(file)], [str(i) for i in range(25, 30)])
            file.write_text(file.read_text() + "not json\n")
            self.assertEqual(len(tape.read(file)), 5)                    # a damaged line is skipped
            tape.record({}, request="x", interaction="static", allowed=(), action="create", attempt=1,
                        system="", text="", outcome=None)               # no folder: nothing, no error
            tape.append(Path(tmp) / "t.jsonl" / "below a file", {"text": "x"})   # an unwritable place

    def test_which_outcomes_judged_the_code(self):
        self.assertTrue(tape.about_the_code("ok"))
        self.assertTrue(tape.about_the_code("load: ux-layout: overlap"))
        self.assertFalse(tape.about_the_code("App changed. Open the intended app and try again."))
        self.assertFalse(tape.about_the_code("the badge did not answer"))

    def test_replay_verdicts(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import writer_replay as R
        self.assertEqual(R.verdict("ok", "ok"), "kept")
        self.assertEqual(R.verdict("ok", "ux-layout: overlap"), "REGRESSED")
        self.assertEqual(R.verdict("Lua syntax error", "ok"), "fixed")
        self.assertEqual(R.verdict("Lua syntax error", "Lua syntax error"), "failing")
        self.assertEqual(R.verdict("the badge did not answer", "ok"), "judged")


if __name__ == "__main__":
    unittest.main()
