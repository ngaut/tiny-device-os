"""deploy/vercel/ignore_build.sh, Vercel's Ignored Build Step: Jarvis Cloud is built only when a
container input changed since the last deployment, and whenever it cannot tell."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "deploy/vercel/ignore_build.sh"


class IgnoreBuild(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")
        shutil.copy(ROOT / ".dockerignore", self.dir / ".dockerignore")
        for f in ("server/jarvis/gateway.py", "firmware/ear-voice/main/x.c", "tests/test_x.py",
                  "badge_scripts/lib/ui.lua", "badge_scripts/lib/sub/deep.lua"):
            self.write(f, "1\n")
        self.base = self.commit("base")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.dir, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, name, text):
        (self.dir / name).parent.mkdir(parents=True, exist_ok=True)
        (self.dir / name).write_text(text)

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def decide(self, base):
        env = dict(os.environ, VERCEL_GIT_PREVIOUS_SHA=base)
        r = subprocess.run(["sh", str(SCRIPT)], cwd=self.dir, env=env, capture_output=True, text=True)
        return {0: "skip", 1: "build"}.get(r.returncode, r.returncode), r.stdout + r.stderr

    def test_firmware_and_tests_alone_do_not_build(self):
        self.write("firmware/ear-voice/main/x.c", "2\n")
        self.write("tests/test_x.py", "2\n")
        self.write("badge_scripts/lib/sub/deep.lua", "2\n")         # (*.lua lets in one folder only)
        self.commit("firmware")
        self.assertEqual(self.decide(self.base)[0], "skip")

    def test_a_container_input_anywhere_in_the_push_builds(self):
        self.write("server/jarvis/gateway.py", "2\n")
        self.commit("server")
        self.write("firmware/ear-voice/main/x.c", "2\n")
        self.commit("firmware after it")                             # the newest commit alone is firmware
        self.assertEqual(self.decide(self.base)[0], "build")
        self.write("vercel.json", "{}\n")
        self.assertEqual(self.decide(self.commit("config"))[0], "skip")
        self.write("vercel.json", "{\"x\": 1}\n")
        head = self.git("rev-parse", "HEAD")
        self.commit("config again")
        self.assertEqual(self.decide(head)[0], "build")

    def test_when_it_cannot_tell_it_builds(self):
        self.assertEqual(self.decide("")[0], "build")                 # a first deployment
        self.assertEqual(self.decide("0" * 40)[0], "build")           # a commit it cannot fetch



class CloudImage(unittest.TestCase):
    """Every module Jarvis imports reaches the Cloud image: the Dockerfile copies it, and .dockerignore lets it
    into the build context (a new package directory was once left out of both)."""

    def test_every_jarvis_module_is_copied(self):
        import fnmatch
        docker = (ROOT / "Dockerfile").read_text()
        copied = [w for line in docker.splitlines() if line.startswith("COPY ")
                  for w in line.split()[1:-1]]
        allowed = [line[1:] for line in (ROOT / ".dockerignore").read_text().splitlines() if line.startswith("!")]
        for path in sorted((ROOT / "server/jarvis").rglob("*.py")):
            rel = str(path.relative_to(ROOT))
            if "__pycache__" in rel:
                continue
            with self.subTest(rel=rel):
                self.assertTrue(any(fnmatch.fnmatchcase(rel, c) and rel.count("/") == c.count("/") for c in copied),
                                "the Dockerfile copies it")
                self.assertTrue(any(fnmatch.fnmatchcase(rel, a) and rel.count("/") == a.count("/") for a in allowed),
                                ".dockerignore lets it in")

if __name__ == "__main__":
    unittest.main()
