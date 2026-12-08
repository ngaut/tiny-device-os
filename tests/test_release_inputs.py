"""Private device data must never enter a normal cloud or firmware build."""
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deploy.vercel.deploy import files
from scripts.bundle_system_libraries import LIB, REQUIRED, bundle


class ReleaseInputs(unittest.TestCase):
    def test_installer_matches_firmware_parser(self):
        import re
        from scripts.update_badge_ui import NAMES
        source = (ROOT / "firmware/ear-voice/main/system_ui.c").read_text()
        names = source.split("ui_names[] = {", 1)[1].split("};", 1)[0]
        self.assertEqual(NAMES, re.findall(r'"([a-z]+)"', names))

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

    def test_private_sqlite_files_stay_out_of_git_and_cloud(self):
        names = ["devices.sqlite3", "db/registry.db", "registry.sqlite3-wal", "registry.sqlite3-shm",
                 "other/test.db-journal", "registry.DB3", ".env.production"]
        ignored = subprocess.check_output(["git", "check-ignore", "--no-index", "--", *names], cwd=ROOT, text=True)
        self.assertEqual(set(ignored.splitlines()), set(names))
        self.assertTrue(set(names).isdisjoint(files()))

    def test_offline_bundle(self):
        sources = sorted(LIB.glob("*.lua"))
        self.assertEqual(bundle(sources), bundle(sources[::-1]))
        for bad in (sources[:-1], sources+[ROOT/"badge_scripts/badge.lua"],
                    [ROOT/sources[0].name]+sources[1:]):
            with self.assertRaises(ValueError):
                bundle(bad)


if __name__ == "__main__":
    unittest.main()
