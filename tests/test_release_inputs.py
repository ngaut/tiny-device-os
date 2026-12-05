"""Private device data must never enter a normal cloud or firmware build."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deploy.vercel.deploy import files
from scripts.bundle_system_libraries import LIB, REQUIRED, bundle


class ReleaseInputs(unittest.TestCase):
    def test_cloud(self):
        inputs = set(files())
        self.assertIn("server/jarvis/data/badge_builtin16.txt", inputs)
        self.assertIn("deploy/vercel/start.sh", inputs)
        self.assertNotIn("COPY . .", (ROOT / "Dockerfile").read_text())
        self.assertEqual({p for p in inputs if p.startswith("badge_scripts/")},
                         {f"badge_scripts/lib/{n}.lua" for n in REQUIRED})
        self.assertFalse(any(p.startswith(("output/", "firmware/", "face_styles/", "tests/")) for p in inputs))
        self.assertNotIn("deploy/vercel/badge-pins.txt", inputs)
        self.assertNotIn("badge-pins.txt", (ROOT / "deploy/vercel/start.sh").read_text())

    def test_offline_bundle(self):
        sources = sorted(LIB.glob("*.lua"))
        self.assertEqual(bundle(sources), bundle(sources[::-1]))
        for bad in (sources[:-1], sources+[ROOT/"badge_scripts/badge.lua"],
                    [ROOT/sources[0].name]+sources[1:]):
            with self.assertRaises(ValueError):
                bundle(bad)


if __name__ == "__main__":
    unittest.main()
