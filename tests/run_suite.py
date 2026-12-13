#!/usr/bin/env python3
"""Every test suite, side by side (tests/run_all.sh runs this).

The builds come first, one at a time (they write the simulator the suites run). Then the suites run
in parallel, each with its own simulator files, and the few that measure frame rates or timings run
alone at the end, so a loaded machine cannot fail them.

  tests/run_all.sh            everything (about 4 minutes on an 8-core Mac)
  tests/run_all.sh --quick    the checks that need no simulator: policies, units, the writer, the
                              firmware's Lua and C checks (about a minute): for everyday edits
  tests/run_all.sh --jobs 4   fewer at once (default: the CPU count, at most 6)
  tests/run_all.sh e2e ui_sleep   only these jobs (by name)

Each job's output is kept in $CHECKOUT_TMP/suite/<name>.log; a failing job's tail is printed.
"""
import argparse
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.checkout_tmp import TMP  # noqa: E402  (this checkout's binaries, files and logs)


def interpreter(venv):
    """A virtual environment's Python, else Jarvis's own, else the system's."""
    for v in (venv, ".venv"):
        if (ROOT / v / "bin/python").exists():
            return str(ROOT / v / "bin/python")
    return "python3"


PY, USB, FLASH = interpreter(".venv"), interpreter(".venv-usb"), interpreter(".venv-flash")
T = str(TMP)
FW = "firmware/ear-voice"
CC_ASAN = f"cc -std=gnu11 -fsanitize=address,undefined -pthread -I{FW}/main -I{FW}/main/jarvis -Ifirmware/common/kernel_abi/include"

BUILDS = [
    "bash firmware/ear-voice/tests/host/build.sh",
    "bash firmware/ear-voice/tests/host/build.sh --screen-test",
    "bash firmware/ear-voice/tests/host/build.sh --motion-test",
]

# (name, tier, command): quick (no simulator) or full (the simulator). The ALONE ones measure frame
# rates or time a write: they run after the others, one at a time, on an idle machine.
JOBS = [
    ("abi", "quick", "python3 tests/test_abi.py"),
    ("shell_policy", "quick", f"{PY} -m unittest tests.test_shell_policy"),
    ("script_sync", "quick", f"{PY} tests/test_script_sync.py"),
    ("turn", "quick", f"{PY} -m unittest tests.test_turn_ack tests.test_clarification tests.test_text"),
    ("jarvis_units", "quick", f"{PY} -m unittest tests.test_device_approval tests.test_staged_edits"),
    ("vault", "quick", f"{PY} -m unittest tests.test_vault"),
    ("workspaces", "quick", f"{PY} tests/test_badge_workspaces.py"),
    ("cloud", "quick", f"{PY} tests/test_cloud.py"),
    ("release_inputs", "quick", f"{PY} tests/test_release_inputs.py"),
    ("standing", "quick", f"{PY} tests/test_standing.py"),
    ("memory_events", "quick", f"{PY} -m unittest tests.test_memory_events"),
    ("grants", "quick", f"{PY} tests/test_grants.py"),
    ("badge_tool", "quick", f"{PY} tests/test_badge_tool.py"),
    ("usb_bridge", "quick", f"{USB} tests/test_usb_bridge.py"),
    ("badge_debug", "quick", f"{USB} -m unittest tests.test_badge_debug"),
    *([("usb_secure", "quick", f"{FLASH} -m unittest tests.test_usb_secure tests.test_studio_trust")]
      if (ROOT / ".venv-flash").exists() else []),      # (the flash tool's own environment, when made)
    ("firmware_units", "quick", f"{PY} -m unittest tests.test_ws_send tests.test_physical_key tests.test_halo_mask"),
    ("badge_script", "quick", "bash firmware/common/badge_script/tests/run.sh"),
    ("app_corpus", "quick", f"{PY} -m unittest tests.test_app_corpus"),     # badge_scripts/UX.md
    ("templates", "quick", f"{PY} -m unittest tests.test_templates"),
    ("writer_api", "quick", f"{PY} -m unittest tests.test_writer_api"),
    ("writer_replay", "quick", f"{PY} -m unittest tests.test_writer_tape && {PY} scripts/writer_replay.py --seed"),
    ("app_data_store", "quick", "bash firmware/ear-voice/tests/host/run_app_data_store.sh"),
    ("motion_fusion", "quick", f"cd firmware/common/motion/tests && cc -O1 -I.. test_motion_fusion.c ../motion_fusion.c "
                               f"-lm -o {T}/test_motion_fusion && {T}/test_motion_fusion"),
    ("app_preview", "quick", f"{CC_ASAN} {FW}/tests/host/test_app_preview.c {FW}/tests/host/jv_port_host.c "
                             f"{FW}/main/app_preview.c -o {T}/helmet_preview && {T}/helmet_preview"),
    ("app_state", "quick", f"{CC_ASAN} {FW}/tests/host/test_app_state.c {FW}/main/app_state.c "
                           f"{FW}/tests/host/jv_port_host.c -o {T}/helmet_app_state && {T}/helmet_app_state"),
    ("small_c", "quick", " && ".join(
        f"cc -std=c11 {'-fsanitize=address,undefined ' if n == 'thumbnail' else ''}{FW}/tests/host/test_{n}.c "
        f"-o {T}/helmet_{n} && {T}/helmet_{n}" for n in ("thumbnail", "touch_irq", "frame_clock", "wifi_retry"))),

    ("e2e", "full", f"{PY} tests/test_e2e.py"),
    ("badge_client", "full", f"{PY} -u tests/test_badge_client.py"),
    ("library_transport", "full", f"{PY} tests/test_library_transport.py"),
    ("badge_ui_update", "full", f"{PY} tests/test_badge_ui_update.py"),
    ("usb_debug_transport", "full", f"{USB} -m unittest tests.test_usb_debug_transport"),
    ("badge_studio", "full", f"{USB} -m unittest tests.test_badge_studio"),
    ("badge_journeys", "full", f"{USB} -m unittest tests.test_badge_journeys"),
    ("native_journeys", "full", f"{USB} -m unittest tests.test_native_journeys"),
    ("quiet_voice", "full", f"{USB} -m unittest tests.test_quiet_voice"),
    ("wake_word", "full", f"{PY} -m unittest tests.test_wake_word"),
    ("recorded_touches", "full", f"{PY} -m unittest tests.test_recorded_touches"),
    ("ui_sleep", "full", f"{PY} -m unittest tests.test_ui_sleep"),
    ("app_preview_pixels", "full", f"{PY} -m unittest tests.test_app_preview_pixels"),
    ("chess_app", "full", f"{PY} -m unittest tests.test_chess_app"),
    ("xiangqi_touch", "full", f"{PY} -m unittest tests.test_xiangqi_touch"),
    ("voice_uplink", "full", f"{PY} -m unittest tests.test_voice_uplink"),
    ("tls_usb", "full", f"{PY} -m unittest tests.test_tls_usb"),
    ("screen_test", "full", f"ASAN_OPTIONS=detect_leaks=0 {T}/badge_screen_test"),
    ("motion_test", "full", f"ASAN_OPTIONS=detect_leaks=0 {T}/badge_motion_test"),

    ("ui_performance", "full", f"{PY} -m unittest tests.test_ui_performance"),
    ("badge_navigation", "full", f"{PY} tests/test_badge_navigation.py"),
]


ALONE = ("ui_performance", "badge_navigation", "app_state")
LONGEST = ("badge_client", "xiangqi_touch", "native_journeys", "standing", "library_transport", "e2e",
           "jarvis_units")


def run(name, command, log_dir):
    """One job in its own simulator files; returns (name, ok, seconds)."""
    files = Path(T) / "suite" / "files" / name
    files.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, JV_FILES_DIR=str(files), JV_KEY_FILE=str(files / "key"), HELMET_TMP=T)
    start = time.monotonic()
    with open(log_dir / f"{name}.log", "w") as log:
        done = subprocess.run(command, shell=True, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    return name, done.returncode == 0, time.monotonic() - start


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true", help="only the checks that need no simulator")
    ap.add_argument("--jobs", type=int, default=min(6, os.cpu_count() or 2))
    ap.add_argument("only", nargs="*", help="run only these jobs")
    args = ap.parse_args()
    known = {name for name, _, _ in JOBS}
    if set(args.only) - known:
        ap.error(f"no job {sorted(set(args.only) - known)}; jobs: {', '.join(sorted(known))}")
    jobs = [j for j in JOBS if (not args.only or j[0] in args.only) and (not args.quick or j[1] == "quick")]
    log_dir = Path(T) / "suite"
    log_dir.mkdir(parents=True, exist_ok=True)
    began = time.monotonic()

    if any(tier != "quick" for _, tier, _ in jobs):
        for command in BUILDS:
            build = subprocess.run(command, shell=True, cwd=ROOT, env=dict(os.environ, HELMET_TMP=T),
                                   capture_output=True, text=True)
            if build.returncode:
                print(build.stdout[-3000:], build.stderr[-3000:], f"✗ build: {command}", sep="\n")
                return 1
        print(f"built in {time.monotonic() - began:.0f} s", flush=True)

    results = []
    # The longest first (badge_client takes ~140 s), so the quick ones fill the gaps beside it.
    together = sorted((j for j in jobs if j[0] not in ALONE), key=lambda j: (j[0] not in LONGEST, j[1] == "quick"))
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futures = [pool.submit(run, name, command, log_dir) for name, _, command in together]
        for f in futures:
            name, ok, seconds = f.result()
            results.append((name, ok, seconds))
            print(f"{'✓' if ok else '✗'} {name:22} {seconds:6.1f} s", flush=True)
    for name, _, command in (j for j in jobs if j[0] in ALONE):
        name, ok, seconds = run(name, command, log_dir)
        results.append((name, ok, seconds))
        print(f"{'✓' if ok else '✗'} {name:22} {seconds:6.1f} s (alone)", flush=True)

    failed = [name for name, ok, _ in results if not ok]
    for name in failed:
        tail = (log_dir / f"{name}.log").read_text(errors="replace").splitlines()[-25:]
        print(f"\n---- {name} (log: {log_dir / name}.log)", *tail, sep="\n")
    print(f"\n{len(results) - len(failed)}/{len(results)} jobs passed in {time.monotonic() - began:.0f} s"
          + (f"; failed: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
