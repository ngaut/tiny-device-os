"""Run real badge journeys through the enrolled USB debugger. See JOURNEYS.md."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from .update_badge_ui import package
from .journeys.driver import cloud_route, CASES, Runner, Skip, case, digest, unchanged, validate
from .journeys.pixels import ROOT
from .journeys import system, voice, apps, fixture, navigation  # noqa: F401 (register in execution order)
from .journeys.simulator import Disposable


@case("owner", "owner")
def owner(r):
    """With the bridge stopped, check unauthorized commands, certificates, replay and reconnect."""
    from tests.check_usb_owner import check

    unchanged(r.before, check(r.args.badge))


@case("host", "host")
def host(r):
    """Run the isolated firmware, Lua, Mac, Cloud and Studio regression suites."""
    with (r.out / "host.log").open("w") as log:
        subprocess.run(
            ["bash", "tests/run_all.sh"], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True
        )


def run_one(r, name):
    group, fn = CASES[name]
    r.name, r.steps, r.metrics, r.frame = name, [], {}, None
    start = time.monotonic()
    result = {"case": name, "group": group, "steps": r.steps, "metrics": r.metrics}
    try:
        if group in ("interrupt", "host", "owner", "isolated", "handoff"):
            fn(r)
        else:
            with r.connect():
                validate(r.status())
                fn(r)
                validate(r.status())
        result["result"] = "PASS"
    except Skip as e:
        result.update(result="SKIP", reason=str(e))
    except (Exception, KeyboardInterrupt) as e:
        result.update(result="FAIL", reason=f"{type(e).__name__}: {e}")
        r.save("failure")
    result["seconds"] = round(time.monotonic() - start, 2)
    print(name, result["result"], result.get("reason", ""), flush=True)
    return result


def selected(args):
    names = args.only or list(CASES)
    enabled = {"usb"} | {g for g, _ in CASES.values() if getattr(args, g, False)}
    if "isolated" in enabled:
        if enabled != {"usb", "isolated"} or args.badge or args.require_cloud:
            raise ValueError("Use --isolated without hardware or other groups")
        enabled = {"isolated"}
    if args.interrupt:
        enabled.add("voice")
    if args.only and any(CASES[n][0] not in enabled for n in names):
        raise ValueError("Optional cases also require their group flag")
    return [n for n in names if CASES[n][0] in enabled]


def reliability(cases, names, repeat):
    summary = {}
    for name in names:
        results = [c["result"] for c in cases if c["case"] == name]
        attempts = len(results) - results.count("SKIP")
        passes = results.count("PASS")
        summary[name] = dict(
            planned=repeat,
            attempted=attempts,
            passed=passes,
            skipped=results.count("SKIP"),
            not_run=repeat - len(results),
            success_rate=round(passes / attempts, 3) if attempts else None,
        )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="List cases without a device")
    parser.add_argument("--badge", help="Unique serial suffix")
    parser.add_argument("--only", nargs="+", choices=CASES)
    for group in sorted({g for g, _ in CASES.values()} - {"usb", "recipe"}):
        parser.add_argument("--" + group, action="store_true", help="Include " + group + " tests")
    parser.add_argument(
        "--repeat",
        type=int,
        choices=range(1, 11),
        default=1,
        help="Repeat selected reversible cases. Stop on the first failure.",
    )
    parser.add_argument("--require-cloud", action="store_true")
    parser.add_argument("--acoustic", action="store_true",
                        help="Play voice fixtures aloud on the Mac and badge for a physical audio test")
    parser.add_argument(
        "--recipe", type=Path, help="JSON gestures for the active app. Use --only app-recipe."
    )
    parser.add_argument(
        "--screens", action="store_true", help="Save private screen evidence locally"
    )
    parser.add_argument(
        "--wake-file", type=Path, help="Use a local recording instead of Mac synthesized Jarvis"
    )
    parser.add_argument(
        "--gain",
        type=float,
        default=1,
        help="Test playback gain, 0.1 to 2. Leaves Mac volume unchanged",
    )
    parser.add_argument("--out", type=Path, help="New private output directory")
    args = parser.parse_args()
    if not 0.1 <= args.gain <= 2:
        parser.error("--gain must be 0.1 to 2")
    if args.list:
        for name, (group, fn) in CASES.items():
            print(f"{name:20s} {group:10s} {fn.__doc__}")
        return 0
    try:
        names = selected(args)
    except ValueError as e:
        parser.error(str(e))
    if len(set(names)) != len(names):
        parser.error("Duplicate case. Use --repeat for repeated checks.")
    if args.repeat > 1 and not all(
        CASES[n][0] in ("usb", "voice", "isolated", "network") for n in names
    ):
        parser.error("Only read-only journeys, voice, direct HTTPS and isolated cases may repeat")
    hardware = not args.isolated and names != ["host"]
    if hardware and not args.badge:
        parser.error("--badge is required")
    if args.owner and names != ["owner"]:
        parser.error("Use --owner --only owner with the bridge stopped")
    if args.recipe and names != ["app-recipe"]:
        parser.error("Use --recipe FILE --only app-recipe")
    os.umask(0o077)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    out = args.out or ROOT / "output" / "journeys" / stamp
    out.mkdir(parents=True, mode=0o700, exist_ok=False)
    print("Report directory", out, flush=True)
    report = dict(started=stamp, cases=[], not_run=list(CASES))
    failures = False

    def write():
        report["summary"] = reliability(report["cases"], names, args.repeat)
        dest = out / "report.json"
        pending = dest.with_suffix(".tmp")
        pending.write_text(json.dumps(report, indent=2) + "\n")
        pending.replace(dest)

    try:
        with tempfile.TemporaryDirectory() as tmp:
            if args.isolated:
                with (out / "build.log").open("w") as log:
                    subprocess.run(
                        ["bash", "firmware/ear-voice/tests/host/build.sh"],
                        cwd=ROOT,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        check=True,
                    )
            if not args.isolated:
                r = Runner(args, out, tmp)
            if hardware:
                with r.connect() as c:
                    r.before = c.status()
                    validate(r.before)
                    report.update(firmware=r.before["firmware_elf_sha256"], ui=digest(package()))
            for i, name in enumerate(names * args.repeat):
                attempt = 1 + i // len(names)
                if args.isolated:
                    directory = Path(tmp) / str(i)
                    directory.mkdir()
                    r = Disposable(args, out, directory)
                r.attempt = attempt
                result = run_one(r, name)
                result["attempt"] = attempt
                report["cases"].append(result)
                if name in report["not_run"]:
                    report["not_run"].remove(name)
                write()
                if result["result"] == "FAIL":
                    failures = True
                    break  # No automatic clicks on an unknown screen.
            if hardware and not failures:
                with r.connect():
                    s = r.status()
                    validate(s)
                    if args.require_cloud:
                        r.until(cloud_route, "No authenticated session with the configured Cloud host", 20)
                    report["preserved"] = True
    except (Exception, KeyboardInterrupt) as e:
        failures = True
        report["error"] = f"{type(e).__name__}: {e}"
        print(report["error"])
    finally:
        write()
    counts = {k: sum(c["result"] == k for c in report["cases"]) for k in ("PASS", "FAIL", "SKIP")}
    print(counts, flush=True)
    if failures:
        return 1
    if not counts["PASS"] or (args.only and counts["SKIP"]):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
