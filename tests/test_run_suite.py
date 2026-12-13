"""tests/run_suite.py --changed: its table names real jobs and real paths, and maps paths as documented.
Offline, standard library only; runs no job.

    python3 tests/test_run_suite.py
"""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests import run_suite as suite  # noqa: E402

JOBS = {name for name, _, _ in suite.JOBS}


class ChangedTable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        listed = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
        cls.files = listed.stdout.splitlines()

    def test_job_names_are_unique(self):
        names = [name for name, _, _ in suite.JOBS]
        self.assertEqual(len(names), len(set(names)))

    def test_every_named_job_exists(self):
        optional = {"usb_secure"}                    # only with .venv-flash
        for pattern, needs in suite.CHANGED:
            if needs != suite.EVERY:
                with self.subTest(glob=pattern):
                    self.assertFalse(set(needs) - JOBS - optional)

    def test_every_glob_matches_a_tracked_file(self):
        for pattern, _ in suite.CHANGED:
            with self.subTest(glob=pattern):
                regex = suite.glob_regex(pattern)
                self.assertTrue(any(regex.match(f) for f in self.files), f"{pattern} matches no tracked file")

    def test_every_job_finds_its_test_files(self):
        for name, _, command in suite.JOBS:
            if name not in ("motion_fusion", "screen_test", "motion_test"):   # (cd'd into, or a built binary)
                with self.subTest(job=name):
                    self.assertTrue(suite.test_files(command), command)

    def test_mappings(self):
        self.assertEqual(suite.jobs_for("REVIEW.md"), {"review_rules"})
        self.assertEqual(suite.jobs_for("README.md"), set())
        self.assertEqual(suite.jobs_for("tests/test_vault.py"), {"vault"})
        self.assertEqual(suite.jobs_for("tests/test_text.py"), {"turn"})
        self.assertEqual(suite.jobs_for("firmware/ear-voice/tests/host/test_text.c"), {"turn"})   # compiled by it
        self.assertEqual(suite.jobs_for("firmware/ear-voice/tests/host/test_thumbnail.c"), {"small_c"})
        self.assertIn("badge_debug", suite.jobs_for("scripts/badge_debug.py"))
        self.assertIn("badge_cli", suite.jobs_for("scripts/badge.py"))
        self.assertIn("e2e", suite.jobs_for("server/jarvis/turn.py"))
        self.assertNotIn("small_c", suite.jobs_for("server/jarvis/turn.py"))
        self.assertEqual(suite.jobs_for("server/jarvis/lua_source.py"), JOBS)
        self.assertIsNone(suite.jobs_for("badge_scripts/lib/shell.lua"))     # not in the table: every job
        self.assertIsNone(suite.jobs_for("abi/kernel.toml"))
        self.assertIsNone(suite.jobs_for("a/new/file.txt"))


if __name__ == "__main__":
    sys.exit(not unittest.main(exit=False).result.wasSuccessful())
