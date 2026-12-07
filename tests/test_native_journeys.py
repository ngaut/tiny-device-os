"""Run after tests/host/build.sh. No hardware or external services."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from scripts.badge_journeys import CASES, run_one
from scripts.journeys.simulator import Disposable


class NativeJourneys(unittest.TestCase):
    def test_disposable_cases(self):
        for name, (group, _) in CASES.items():
            if group != "isolated":
                continue
            with self.subTest(name=name), TemporaryDirectory() as tmp:
                r = Disposable(SimpleNamespace(screens=False, settings=False), Path(tmp), tmp)
                result = run_one(r, name)
                self.assertEqual(result["result"], "PASS", result)
