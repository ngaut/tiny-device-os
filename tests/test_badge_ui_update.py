"""Run after building firmware/ear-voice/tests/host/build.sh."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.update_badge_ui import RECOVER, package
from scripts.checkout_tmp import SIM  # noqa: E402 (this checkout's simulator)


def check(root):
    files = root / "files"
    files.mkdir()
    (files / "shell").write_text("error('stale individual UI must never run')")
    saved = root / "key.lua"
    saved.write_bytes(b"gfx.clear(0x0000ff) gfx.present()")
    current = files / ".system-ui"

    def run(data=None, result=None, digest=None):
        env = dict(os.environ, JV_FILES_DIR=str(files), JV_KEY_FILE=str(root / "key"),
                   JV_IP_DELAY_MS="5000", ASAN_OPTIONS="detect_leaks=0")
        if data is not None:
            (files / ".update").write_bytes(data)
            env["JV_TEST_UI_HASH"] = digest or hashlib.sha256(data).hexdigest()
        sim = subprocess.run([str(SIM), "127.0.0.1", "1", "-", "1"],
                             capture_output=True, text=True, check=True, timeout=10, env=env)
        if result is not None:
            assert f"UI_RESULT {result}\n" in sim.stdout, sim.stderr + sim.stdout
        assert sim.stderr.count("script kept running") == 1, sim.stderr
        assert saved.read_bytes() == b"gfx.clear(0x0000ff) gfx.present()"
        return sim.stderr

    data = package()
    run(data, 1)
    assert current.read_bytes() == data
    assert "system UI: writable" in run()
    run(data, 255, "0" * 64)
    run(data[:-1], 255)
    run(data[:data.index(b"facekit\0")], 255)  # No partial/legacy UI releases.
    run(data.replace(b"\0chrome\0", b"\0apps\0", 1), 255)
    bad = data.replace(b"\0shell\0", b"\0shell\0error('failed startup')\n", 1)
    run(bad, 253)
    assert current.read_bytes() == data
    unsupported = data.replace(b"\0shell\0", b"\0shell\0gfx.compose=nil\n", 1)
    run(unsupported, 253)
    assert current.read_bytes() == data
    current.write_bytes(bad)
    assert "startup failed, using recovery" in run()
    run(RECOVER, 2)
    assert not current.exists()
    print("UI install, restart, rejection, rollback, recovery and active app preservation passed.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
