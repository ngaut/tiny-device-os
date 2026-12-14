"""Replay what the model wrote through today's platform: no model, no badge, no network, no bill.

  .venv/bin/python scripts/writer_replay.py                 the tracked seed (tests/writer_tape/) and the local tape
  .venv/bin/python scripts/writer_replay.py --seed          the tracked seed only (the suite's job)
  .venv/bin/python scripts/writer_replay.py --tape FILE     a tape (jarvis/scripts/tape.py's JSON lines)
  .venv/bin/python scripts/writer_replay.py --vault FILE    every app version a Jarvis vault kept (vault.sqlite3)
  .venv/bin/python scripts/writer_replay.py --json          one JSON report instead of lines
  .venv/bin/python scripts/writer_replay.py --promote N --to tests/writer_tape/NAME.jsonl
                                                   copy the local tape's record N (as listed) into a
                                                   tracked tape; read it first: it holds the request

Each recorded answer goes the way the writer sends it: its Lua block, the "-- jarvis-app" line, the
size check, the writer's lint (permissions, runtime calls, libraries, glyphs) and the badge's check
(check_app: the badge's kernel, fonts and system libraries on this machine). The verdict now is
compared with the one recorded then:

  kept       passed then, passes now
  REGRESSED  passed then, fails now: the platform broke an app the model got right (exit status 1)
  refused    passed then, fails now on a rule added since on purpose: the app had that bug
             (tests/writer_tape/accepted.jsonl names it by its code's fingerprint, the rule and why)
  fixed      failed then, passes now
  failing    failed then, fails now
  judged     no verdict on the code then (the wearer switched apps, the link): now's alone

It measures the platform (the ui library, lint, the check) against fixed model answers. Whether a
prompt change makes the model answer better needs new answers: scripts/app_lab.py (billed) records
them on the same tape. Build the simulator first: firmware/ear-voice/tests/host/build.sh.
"""
import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "server")]

from jarvis.grants import PERMS                                  # noqa: E402
from jarvis.scripts import tape                                  # noqa: E402
from jarvis.scripts.install import APP_HEADER, check as size_check  # noqa: E402
from jarvis.scripts.writer import _code_of, _what, lint, program_libraries  # noqa: E402
from scripts.checkout_tmp import TMP                             # noqa: E402

SEED = ROOT / "tests" / "writer_tape"
ACCEPTED = SEED / "accepted.jsonl"       # {"code": sha256 of the recorded text, "rule": "ux-...", "why": "..."}
LOCAL = ROOT / "badge_scripts" / ".evals" / "writer.jsonl"
CHECK = TMP / "check_app"
LIBS = program_libraries({"cfg": {"server": {"scripts_dir": str(ROOT / "badge_scripts")}}})
REPLAY_ID = "0" * 32


def badge_check(code):
    """The badge's check on code: 'ok' or the flaw it names."""
    with tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False, encoding="utf-8") as f:
        f.write(code)
    try:
        out = subprocess.run([str(CHECK), f.name], capture_output=True, text=True, timeout=60,
                             env=dict(os.environ, ASAN_OPTIONS="detect_leaks=0"))
        return out.stdout.strip() or out.stderr.strip()[-300:] or "the check said nothing"
    finally:
        os.unlink(f.name)


def judge(rec):
    """Today's verdict on a recorded answer: 'ok' or the reason it would not reach the wearer."""
    code = _code_of(rec["text"])
    if not code:
        return "Return one complete Lua app and close its code block."
    if not APP_HEADER.match(code):
        title = " ".join((_what(code) or "Replayed app").split())[:60] or "Replayed app"
        code = f"-- jarvis-app {REPLAY_ID} {title}\n" + code
    why = size_check(code) or lint(code, set(rec.get("allow") or ()), LIBS)
    if why:
        return why
    said = badge_check(code)
    return "ok" if said == "ok" else said


def fingerprint(rec):
    return hashlib.sha256(rec["text"].encode()).hexdigest()


def accepted():
    """{fingerprint: rule} of refusals made on purpose (the request stays out: it is the user's words)."""
    out = {}
    for line in ACCEPTED.read_text().splitlines() if ACCEPTED.exists() else []:
        if line.strip():
            a = json.loads(line)
            out[a["code"]] = a["rule"]
    return out


def verdict(then, now):
    if not tape.about_the_code(then):
        return "judged"
    ok_then, ok_now = then == "ok", now == "ok"
    return {(True, True): "kept", (True, False): "REGRESSED", (False, True): "fixed"}.get((ok_then, ok_now), "failing")


def vault_records(file):
    """Every version a vault kept (each passed the badge's check when installed), with how many asks
    its app's intent holds: a REGRESSED version with asks can be rebuilt (badge_program rebuild)."""
    db = sqlite3.connect(f"file:{file}?mode=ro", uri=True)
    try:
        rows = db.execute("SELECT device, app, title, code, allow FROM jarvis_vault ORDER BY first_seen").fetchall()
        try:
            specs = {(d, a): json.loads(spec) for d, a, spec in db.execute("SELECT device, app, spec FROM jarvis_specs")}
        except (sqlite3.Error, ValueError):
            specs = {}                                        # a vault from before intents were kept
    finally:
        db.close()
    # Permissions not recorded yet (NULL until the badge's Kept was read): not judged, so every one.
    return [{"request": f"(vault) {title}", "text": code,
             "allow": list(PERMS) if allow is None else [a for a in allow.split(",") if a],
             "outcome": "ok", "source": str(file),
             "asks": sum(1 for a in specs.get((device, app), {}).get("asks", []) if a.get("words"))}
            for device, app, title, code, allow in rows]


def sources(args):
    recs = []
    tapes = list(args.tape or [])
    if not args.tape and not args.vault:
        tapes = sorted(p for p in SEED.glob("*.jsonl") if p != ACCEPTED) + ([] if args.seed else [LOCAL])
    for file in tapes:
        recs += [dict(r, source=str(file)) for r in tape.read(file)]
    for file in args.vault or []:
        recs += vault_records(file)
    return recs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seed", action="store_true", help="only the tracked seed tapes")
    ap.add_argument("--tape", type=Path, action="append", help="a tape file (repeatable)")
    ap.add_argument("--vault", type=Path, action="append", help="a vault.sqlite3 (repeatable)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--promote", type=int, help="the local tape's record N (1-based, as listed)")
    ap.add_argument("--to", type=Path, help="the tracked tape --promote appends to")
    args = ap.parse_args()

    if args.promote:
        recs = tape.read(LOCAL)
        if not args.to or not 1 <= args.promote <= len(recs):
            sys.exit(f"--promote takes 1..{len(recs)} and --to FILE")
        tape.append(args.to, recs[args.promote - 1])
        print(f"appended record {args.promote} to {args.to}")
        return
    if not CHECK.exists():
        sys.exit("build the simulator first: firmware/ear-voice/tests/host/build.sh")

    results, counts, known = [], {}, accepted()
    for i, rec in enumerate(sources(args), 1):
        now = judge(rec)
        v = verdict(rec.get("outcome", "ok"), now)
        rule = known.get(fingerprint(rec))
        if v == "REGRESSED" and rule and now.startswith(rule):
            v = "refused"
        counts[v] = counts.get(v, 0) + 1
        results.append({"n": i, "verdict": v, "request": rec.get("request", "")[:120], "then": rec.get("outcome", "ok"),
                        "now": now, "source": rec.get("source"), "asks": rec.get("asks"), "code": fingerprint(rec)})
    if args.json:
        print(json.dumps({"counts": counts, "results": results}, ensure_ascii=False, indent=1))
    else:
        for r in results:
            line = f"{r['n']:4} {r['verdict']:9} {r['request'][:70]}"
            if r["verdict"] in ("REGRESSED", "failing", "judged", "refused") and r["now"] != "ok":
                line += f"\n          now: {r['now'][:200]}"
            if r["verdict"] == "REGRESSED" and r.get("asks") is not None:
                line += (f"\n          rebuild: ask Jarvis to rebuild it ({r['asks']} asks kept)" if r["asks"]
                         else "\n          no asks kept: it can only be edited")
            print(line)
        print(", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "nothing recorded")
    sys.exit(1 if counts.get("REGRESSED") else 0)


if __name__ == "__main__":
    main()
