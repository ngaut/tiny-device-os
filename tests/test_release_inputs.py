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
        """One list (abi/kernel.toml system_ui) orders the release for the installer and the firmware's
        offline copy (via kernel_abi.h), and names the libraries on disk. The firmware takes a release's
        own names, so the list changes with a UI update; it holds the badge's limit and the shell."""
        import re
        from scripts.update_badge_ui import NAMES
        source = (ROOT / "firmware/ear-voice/main/system_ui.c").read_text()
        self.assertNotIn("KABI_SYSTEM_UI", source)
        self.assertIn("shell", NAMES)
        self.assertLessEqual(len(NAMES), int(re.search(r"#define KABI_LIMIT_UI_FILES (\d+)",
            (ROOT / "firmware/common/kernel_abi/include/kernel_abi.h").read_text())[1]))
        header = (ROOT / "firmware/common/kernel_abi/include/kernel_abi.h").read_text()
        self.assertEqual(NAMES, re.findall(r'"([a-z]+)"', header.split("#define KABI_SYSTEM_UI ", 1)[1].split("\n", 1)[0]))
        self.assertTrue(all((LIB / f"{n}.lua").is_file() for n in NAMES))

    def test_cloud(self):
        inputs = set(files())
        self.assertIn("server/jarvis/data/badge_builtin16.txt", inputs)
        self.assertIn("deploy/vercel/start.sh", inputs)
        self.assertNotIn("COPY . .", (ROOT / "Dockerfile").read_text())
        self.assertEqual({p for p in inputs if p.startswith("badge_scripts/")},
                         {f"badge_scripts/lib/{n}.lua" for n in REQUIRED}
                         | {f"badge_scripts/templates/{p.name}" for p in (ROOT / "badge_scripts/templates").glob("*.lua")})
        self.assertFalse(any(p.startswith(("output/", "firmware/", "tests/")) for p in inputs))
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
