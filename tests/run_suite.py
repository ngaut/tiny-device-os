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
  tests/run_all.sh --changed      only the jobs that cover the paths changed since HEAD (committed,
                                  staged, unstaged or new); --changed main: since main. The CHANGED
                                  table below maps paths to jobs; a path it does not know runs all

Each job's output is kept in $CHECKOUT_TMP/suite/<name>.log; a failing job's tail is printed.
"""
import argparse
import os
import re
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
    ("review_rules", "quick", "python3 tests/test_review_rules.py"),        # REVIEW.md's format
    ("suite_map", "quick", "python3 tests/test_run_suite.py"),              # --changed's table
    ("shell_policy", "quick", f"{PY} -m unittest tests.test_shell_policy"),
    ("lang", "quick", f"{PY} -m unittest tests.test_lang"),                 # the system UI's languages
    ("ui_cost", "quick", f"{PY} -m unittest tests.test_ui_cost"),       # facekit within the badge's limits
    ("appkit_drag", "quick", f"{PY} -m unittest tests.test_appkit_drag"),
    ("ignore_build", "quick", f"{PY} -m unittest tests.test_ignore_build"),
    ("script_sync", "quick", f"{PY} tests/test_script_sync.py"),
    ("turn", "quick", f"{PY} -m unittest tests.test_turn_ack tests.test_clarification tests.test_text"),
    ("jarvis_units", "quick", f"{PY} -m unittest tests.test_device_approval tests.test_staged_edits tests.test_repair tests.test_app_open tests.test_usage"),
    ("vault", "quick", f"{PY} -m unittest tests.test_vault"),
    ("workspaces", "quick", f"{PY} tests/test_badge_workspaces.py"),
    ("cloud", "quick", f"{PY} tests/test_cloud.py"),
    ("release_inputs", "quick", f"{PY} tests/test_release_inputs.py"),
    ("standing", "quick", f"{PY} tests/test_standing.py"),
    ("memory_events", "quick", f"{PY} -m unittest tests.test_memory_events"),
    ("guides", "quick", f"{PY} -m unittest tests.test_guides"),             # formats read on demand
    ("making", "quick", f"{PY} -m unittest tests.test_making"),             # apps written in the background, the inbox
    ("notes", "quick", f"{PY} -m unittest tests.test_notes"),               # the model's own notes, the kept conversation
    ("reminders", "quick", f"{PY} -m unittest tests.test_reminders"),       # rung by the badge itself
    ("backends", "quick", f"{PY} -m unittest tests.test_backends"),         # the model out of reach, or blind
    ("eyes", "quick", f"{PY} -m unittest tests.test_eyes"),                 # Jarvis's look at the app it wrote
    ("initiative", "quick", f"{PY} -m unittest tests.test_initiative"),     # speaking first; [wait] and [quiet]
    ("face", "quick", f"{PY} -m unittest tests.test_face"),                 # badge_face: Jarvis's own face
    ("grants", "quick", f"{PY} tests/test_grants.py"),
    ("badge_tool", "quick", f"{PY} tests/test_badge_tool.py"),
    ("badge_cli", "quick", f"{USB} -m unittest tests.test_badge_cli"),      # scripts/badge.py's commands
    ("usb_bridge", "quick", f"{USB} tests/test_usb_bridge.py"),
    ("badge_debug", "quick", f"{USB} -m unittest tests.test_badge_debug"),
    *([("usb_secure", "quick", f"{FLASH} -m unittest tests.test_usb_secure tests.test_studio_trust")]
      if (ROOT / ".venv-flash").exists() else []),      # (the flash tool's own environment, when made)
    ("firmware_units", "quick", f"{PY} -m unittest tests.test_ws_send tests.test_physical_key tests.test_halo_mask"),
    ("badge_script", "quick", "bash firmware/common/badge_script/tests/run.sh"),
    ("app_corpus", "quick", f"{PY} -m unittest tests.test_app_corpus"),
    ("log_check", "quick", f"{PY} -m unittest tests.test_log_check"),     # badge_scripts/UX.md
    ("data_apps", "quick", f"{PY} -m unittest tests.test_data_apps"),
    ("turn_eval", "quick", f"{PY} -m unittest tests.test_turn_eval"),
    ("home", "quick", f"{PY} -m unittest tests.test_home"),
    ("notice", "quick", f"{PY} -m unittest tests.test_notice"),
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
        f"cc -std=c11 {'-fsanitize=address,undefined ' if n in ('thumbnail', 'raster') else ''}-I{FW}/../common/badge_script/include {FW}/tests/host/test_{n}.c -lm "
        f"-o {T}/helmet_{n} && {T}/helmet_{n}" for n in ("thumbnail", "touch_irq", "frame_clock", "wifi_retry", "raster"))),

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
    ("face_mood", "full", f"{PY} -m unittest tests.test_face_mood"),          # Home's face takes the reply's mood
    ("voice_uplink", "full", f"{PY} -m unittest tests.test_voice_uplink"),
    ("link_rest", "full", f"{PY} -m unittest tests.test_link_rest"),
    ("tls_usb", "full", f"{PY} -m unittest tests.test_tls_usb"),
    ("screen_test", "full", f"ASAN_OPTIONS=detect_leaks=0 {T}/badge_screen_test"),
    ("motion_test", "full", f"ASAN_OPTIONS=detect_leaks=0 {T}/badge_motion_test"),

    ("ui_performance", "full", f"{PY} -m unittest tests.test_ui_performance"),
    ("badge_navigation", "full", f"{PY} tests/test_badge_navigation.py"),
]


# --changed: what a changed path needs. The first matching glob wins ('*' within a folder, '**'
# across); EVERY means every job; () means no test reads it. A path no entry matches runs every job,
# so the table may stay incomplete, never wrong: when unsure, leave a path out (or map it to EVERY).
# A test file named by a job's command (or a host C test that test compiles) maps to that job first.
EVERY = "*"
C_ONLY = ("motion_fusion", "app_preview", "app_state", "small_c", "badge_script", "app_data_store",
          "screen_test", "motion_test", "tls_usb")
USB_TOOLS = ("badge_cli", "badge_debug", "usb_bridge", "usb_debug_transport", "badge_studio", "badge_journeys",
             "native_journeys", "quiet_voice", "recorded_touches", "badge_tool", "usb_secure")
SERVER = tuple(name for name, _, _ in JOBS                     # Jarvis, and the tests that run it
               if name not in (*C_ONLY, *USB_TOOLS, "review_rules", "suite_map"))
CHANGED = [
    # documentation, settings and launchers
    ("REVIEW.md", ("review_rules",)),
    ("AGENTS.md", ("review_rules",)),
    ("JOURNEYS.md", ("badge_journeys",)),
    ("badge_scripts/README.md", ("abi",)),             # test_abi: every Lua call is documented
    ("README.md", ()),
    ("USB_DEBUG.md", ()),
    ("badge_scripts/DESIGN.md", ()),
    ("badge_scripts/UX.md", ()),
    ("badge_scripts/words.txt", ("lang",)),          # the English words the model translates
    ("protocol/*.md", ()),
    ("deploy/**/*.md", ()),
    ("firmware/**/*.md", ()),
    ("firmware/**/*.yaml", ()),
    ("firmware/**/OFL.txt", ()),
    (".ignore", ()),
    (".gitattributes", ()),
    (".gitignore", ()),
    (".dockerignore", ("ignore_build", "cloud")),
    ("vercel.json", ("ignore_build",)),
    ("*.command", ()),
    # the suite itself, and test inputs shared by several tests
    ("tests/run_suite.py", ("suite_map", "review_rules")),
    ("tests/run_all.sh", ("suite_map",)),
    ("tests/apps/*.lua", ("app_corpus",)),
    ("scripts/log_check.py", ("log_check",)),
    ("scripts/turn_eval.py", ("turn_eval",)),
    ("tests/test_turn_eval.py", ("turn_eval",)),
    ("tests/test_log_check.py", ("log_check",)),
    ("tests/fixtures/touches/*.json", ("recorded_touches",)),
    ("tests/fixtures/xiangqi_full.lua", ("xiangqi_touch", "recorded_touches")),
    ("tests/fixtures/xiangqi.lua", ("chess_app",)),
    ("tests/fixtures/preview_swatch.lua", ("native_journeys", "jarvis_units")),
    ("tests/shell_policy.lua", ("shell_policy",)),
    ("tests/reminders_lib.lua", ("reminders",)),
    ("badge_scripts/lib/reminders.lua", ("reminders",)),
    ("tests/lang_lib.lua", ("lang",)),
    ("tests/face_cost.lua", ("ui_cost",)),
    ("tests/layout_cost.lua", ("ui_cost",)),
    ("tests/appkit_drag.lua", ("appkit_drag",)),
    ("tests/writer_tape/*.jsonl", ("writer_replay",)),
    ("tests/screen_lib.lua", ("data_apps",)),
    ("tests/check_usb_owner.py", ()),                  # run by hand against a real badge
    ("tests/studio_browser_smoke.py", ()),             # run by hand with Chrome
    # the badge tools (scripts/badge.py and the modules it runs)
    ("scripts/badge.py", ("badge_cli", "badge_tool", "usb_secure", "badge_debug")),
    ("scripts/badge_debug.py", ("badge_cli", "badge_debug", "recorded_touches")),
    ("scripts/badge_usb.py", USB_TOOLS),
    ("scripts/badge_screen.py", USB_TOOLS),
    ("scripts/finger.py", (*USB_TOOLS, "xiangqi_touch")),
    ("scripts/touch_report.py", ("badge_cli", "badge_debug")),
    ("scripts/send_app_to_inbox.py", ("badge_cli", "badge_debug")),
    ("scripts/touch_fixture.py", ("recorded_touches",)),
    ("scripts/quiet_voice.py", ("quiet_voice", "badge_cli")),
    ("scripts/usb_*.py", (*USB_TOOLS, "tls_usb")),
    ("scripts/app_folders.py", USB_TOOLS),
    ("scripts/studio_access.py", ("badge_studio", "usb_secure")),
    ("scripts/badge_studio.py", ("badge_studio", "usb_secure")),
    ("scripts/studio/**", ("badge_studio",)),
    ("scripts/generate_halo_mask.py", ("firmware_units",)),
    ("scripts/pack_wake_model.py", ("wake_word",)),
    ("scripts/app_lab.py", ()),                        # billed model calls: never in the suite
    ("scripts/writer_replay.py", ("writer_replay",)),
    ("scripts/ux_check.py", ()),                       # runs on a real badge
    ("scripts/start_*.sh", ()),
    # Jarvis (lua_source.py also packages the UI every simulator test installs: not listed)
    ("server/jarvis/lua_source.py", EVERY),
    ("server/**", SERVER),
    ("deploy/vercel/ignore_build.sh", ("ignore_build",)),
    ("deploy/**", ("cloud",)),
    # firmware outside the simulator: host tests where they exist, else only a firmware build checks it
    ("firmware/common/app_data_store/**", ("app_data_store", "abi")),
    ("firmware/common/badge_hal/appdata_mount.*", ("app_data_store",)),
    ("firmware/ear-voice/main/app_source_store.*", ("app_data_store",)),
    ("firmware/common/badge_hal/touch_irq.h", ("small_c",)),
    ("firmware/ear-voice/main/frame_clock.h", ("small_c",)),
    ("firmware/ear-voice/main/thumbnail.h", ("small_c",)),
    ("firmware/ear-voice/main/wifi_retry.h", ("small_c",)),
    ("firmware/ear-voice/main/wake_session.h", ("wake_word",)),
    ("firmware/ear-voice/main/wake_gate.h", ("wake_word",)),
    ("firmware/ear-voice/main/wake_gain.h", ("wake_word",)),
    ("firmware/ear-voice/main/wake_follow.h", ("wake_word",)),
    ("firmware/ear-voice/main/wake_go_on.h", ("wake_word",)),
    ("firmware/ear-voice/main/wake_turn.h", ("wake_word",)),
    ("firmware/ear-voice/tests/host/test_wake_*.c", ("wake_word",)),
    ("firmware/ear-voice/main/jarvis/jv_tls_usb.*", ("tls_usb",)),
    ("firmware/ear-voice/main/debug_*.h", ("badge_debug",)),
    ("firmware/common/badge_hal/**", ("abi",)),
    ("firmware/common/sugarat_imu/**", ("abi",)),
    ("firmware/ear-voice/components/**", ("abi",)),
    ("firmware/ear-voice/main/usb_debug.*", ("abi",)),
    ("firmware/ear-voice/main/usb_owner.*", ("abi",)),
    ("firmware/ear-voice/main/wake_word.*", ("abi", "wake_word")),
    ("firmware/ear-voice/main/debug_voice.*", ("abi", "quiet_voice")),
    ("firmware/ear-voice/main/jarvis/jv_port_esp.c", ("abi",)),
    ("firmware/ear-voice/main/main.c", ("abi",)),
    ("firmware/ear-voice/main/idf_component.yml", ()),
    # Not listed, so every job: abi/, badge_scripts/lib/, scripts/update_badge_ui.py, gen_abi.py,
    # checkout_tmp.*, scripts/journeys/, the simulator's firmware and its host build, requirements.
]


def glob_regex(pattern):
    """'**' crosses folders, '*' and '?' stay within one (as REVIEW.md's paths)."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        else:
            out, i = out + {"*": "[^/]*", "?": "[^/]"}.get(pattern[i], re.escape(pattern[i])), i + 1
    return re.compile(out + r"\Z")


def test_files(command):
    """The test files a job's command names, and the host C tests those Python tests compile."""
    command = command.replace(f"{FW}/", "firmware/ear-voice/")
    found = set(re.findall(r"(?:firmware/[\w/.-]+/)?tests/[\w/.-]+\.(?:py|sh|c|lua)", command))
    found |= {"tests/" + m + ".py" for m in re.findall(r"\btests\.(test_\w+)", command)}
    for path in [f for f in found if f.endswith(".py") and (ROOT / f).is_file()]:
        source = (ROOT / path).read_text(errors="replace")
        found |= set(re.findall(r"ROOT\s*/\s*['\"](firmware/[\w/.-]+/tests/[\w/.-]+\.c)", source))
    return {f for f in found if (ROOT / f).is_file()}


def jobs_for(path, jobs=JOBS):
    """The names of the jobs a changed path needs, or None when no entry knows it (run every job)."""
    named = {name for name, _, command in jobs if path in test_files(command)}
    if named:
        return named
    for pattern, needs in CHANGED:
        if glob_regex(pattern).match(path):
            return {name for name, _, _ in jobs} if needs == EVERY else set(needs)
    return None


def changed_paths(ref):
    """Paths changed since ref: committed after it, staged, unstaged, and new (untracked) files."""
    def lines(*args):
        done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True)
        return done.stdout.splitlines()
    return sorted(set(filter(None, lines("diff", "--name-only", ref, "--")
                             + lines("ls-files", "--others", "--exclude-standard"))))


def select_changed(ref):
    """(the job names to run, one line per changed path saying why)."""
    every, wanted, why = {name for name, _, _ in JOBS}, set(), []
    for path in changed_paths(ref):
        needs = jobs_for(path)
        names = every if needs is None else needs & every
        why.append(f"  {path}: " + ("not in the table, so every job" if needs is None
                                    else ", ".join(sorted(names)) or "no job"))
        wanted |= names
    return wanted, why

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
    ap.add_argument("--changed", nargs="?", const="HEAD", metavar="REF",
                    help="only the jobs covering paths changed since REF (default HEAD) and in the working tree")
    ap.add_argument("only", nargs="*", help="run only these jobs")
    args = ap.parse_args()
    known = {name for name, _, _ in JOBS}
    if set(args.only) - known:
        ap.error(f"no job {sorted(set(args.only) - known)}; jobs: {', '.join(sorted(known))}")
    if args.changed is not None:
        if args.only:
            ap.error("--changed picks the jobs itself: give job names or --changed, not both")
        try:
            wanted, why = select_changed(args.changed)
        except subprocess.CalledProcessError as error:
            ap.error(f"cannot compare with {args.changed!r}: {error.stderr.strip()}")
        print(f"changed since {args.changed}:", *(why or ["  nothing"]), sep="\n", flush=True)
        if not wanted:
            print("no job covers these changes")
            return 0
        args.only = sorted(wanted)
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
    # What the model is told, against the last live check (scripts/turn_eval.py: billed, so only said here).
    stale = subprocess.run([PY, str(ROOT / "scripts/turn_eval.py"), "--stale"], capture_output=True, text=True)
    if stale.returncode == 0 and "up to date" not in stale.stdout:
        print(stale.stdout.strip())
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
