"""What went wrong on the badge and in Jarvis since the last check: run it before starting work.

The wearer kept finding problems the logs already showed (a watchdog behind stuck taps, a learning
game refused three times, dropped wake-word audio) because nobody read the logs between their tests.
This reads each log from where the last check stopped (logs/.log_check.json; a rotated or shorter
file is read from its start) and prints what went wrong, grouped and counted, most serious first:

    badge        logs/badge_usb.log    watchdog, crash, restart, memory, storage, dropped audio, errors
    USB          logs/usb_broker.log   dropped sessions, corrupt packets, Jarvis not running
    Jarvis       logs/jarvis.log       apps refused or crashing, shell errors, exceptions, refused devices
    turns        logs/turns.jsonl      failed tools, apologies, slow answers; each failed turn is kept
                 as a draft check case in logs/turn_eval/drafts.jsonl (scripts/turn_eval.py --drafts)
    dumps        logs/usb_corrupt/     new corrupt-packet dumps
    writer       badge_scripts/.evals/writer.jsonl   new app-writing attempts: every recorded answer is
                 replayed through today's platform (scripts/writer_replay.py: no model, no bill), and
                 an app the model got right that now fails (REGRESSED) is serious

    apps         vault.sqlite3         not trouble, one line: the app versions written, and what the wearer
                 opened and for how long (Jarvis's count of use, server/jarvis/usage.py): whether what
                 was made got used is the measure of it, and nobody read it

    python3 scripts/log_check.py            since the last check (the first: the last 3000 lines)
    python3 scripts/log_check.py --peek     the same, without moving the mark
    python3 scripts/log_check.py --json     for tools

Restarts and dropped sessions also follow flashing and installing: compare their times with your
own work before blaming the badge. Reads only; writes nothing but its mark and the draft cases.
"""
import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRST_LINES = 3000
SLOW_TURN_MS = 15_000          # a whole turn (app writing aside)
SLOW_FIRST_AUDIO_MS = 6_000    # until the wearer hears the answer
HIGH, MEDIUM, LOW = 0, 1, 2
NAMES = {HIGH: "Serious", MEDIUM: "Worth a look", LOW: "Minor"}


class Findings:
    def __init__(self):
        self.items = {}
        self.use = {"turns": 0, "calls": 0, "prompt": 0, "cached": 0, "out": 0}    # (the model's billed tokens)

    def add(self, level, kind, example="", when=""):
        f = self.items.setdefault(kind, {"level": level, "kind": kind, "count": 0, "examples": [], "first": when, "last": when})
        f["count"] += 1
        f["last"] = when or f["last"]
        f["level"] = min(f["level"], level)
        example = " ".join(str(example).split())[:160]
        if example and len(f["examples"]) < 2 and example not in f["examples"]:
            f["examples"].append(example)

    def sorted(self):
        out = Report(sorted(self.items.values(), key=lambda f: (f["level"], -f["count"])))
        out.use = self.use
        out.apps = getattr(self, "apps", None)
        return out


class Report(list):
    """The findings, most serious first, with .use: what the model was asked since the last check, and
    .apps: what was written and what the wearer opened."""
    use = None
    apps = None


# ---------------------------------------------------------------- reading only what is new
def read_new(path, marks, peek, key=None):
    """The lines of path past its mark (the first time: the last FIRST_LINES), and move the mark."""
    key = key or str(path)
    try:
        st = path.stat()
    except FileNotFoundError:
        return []
    mark = marks.get(key)
    start = 0
    if mark and mark.get("inode") == st.st_ino and mark.get("offset", 0) <= st.st_size:
        start = mark["offset"]
    with open(path, "rb") as f:
        f.seek(start)
        data = f.read()
    lines = data.decode("utf-8", "replace").splitlines()
    if not mark:
        lines = lines[-FIRST_LINES:]
    if not peek:
        marks[key] = {"inode": st.st_ino, "offset": start + len(data)}
    return lines


# ---------------------------------------------------------------- the badge
UPTIME = re.compile(r"^[IWE] \((\d+)\) ")


def badge(lines, out):
    top, dropped = 0, None
    for line in lines:
        if line.startswith("[before this session]"):
            continue                                  # (a replay of lines already logged)
        m = UPTIME.match(line)
        when = f"uptime {int(m[1]) // 1000} s" if m else ""
        if m:
            up = int(m[1])
            if up + 10_000 < top:
                out.add(MEDIUM, "Badge restarted (a flash, a crash or the power key)", line, when)
                dropped = None
            top = up if up > top or up + 10_000 < top else top
        if "task_wdt" in line:
            out.add(HIGH, "Badge watchdog fired: a core was starved for 5 s (taps and audio stall)", line, when)
        if re.search(r"Guru Meditation|abort\(\) was called|Backtrace:|stack overflow", line):
            out.add(HIGH, "Badge crashed", line, when)
        if re.search(r"ESP_ERR_NO_MEM|[Nn]o memory|Insufficient memory", line):
            out.add(HIGH, "Badge ran out of memory", line, when)
        if "catalog: cannot read" in line or "store: unreadable" in line:
            out.add(HIGH, "Badge storage unreadable", line, when)
        d = re.search(r"dropped_samples=(\d+)", line)
        if d:
            n = int(d[1])
            if dropped is not None and n > dropped:
                out.add(MEDIUM, "Wake word lost audio (a \"Jarvis\" can be missed)", f"{(n - dropped) // 16} ms lost: {line}", when)
            dropped = n
        u = re.search(r"stream reply: \d+ ms played, ([1-9]\d*) underruns", line)
        if u:
            out.add(MEDIUM, "Jarvis's speech stuttered (playback underruns)", line, when)
        if "receiver waited" in line:
            out.add(MEDIUM, "USB receiver waited for the sender", line, when)
        e = re.match(r"^E \(\d+\) (\w+): (.*)", line)
        if e and "task_wdt" not in line and "NO_MEM" not in line:
            out.add(MEDIUM, f"Badge error ({e[1]})", line, when)
        if re.search(r"script check: load: ux-", line):
            pass                                      # (told by Jarvis's log, with the attempt)
        if "slow I2C" in line or "touch: slow read" in line:
            out.add(LOW, "Slow sensor reads", line, when)


# ---------------------------------------------------------------- the USB broker
def broker(lines, out):
    for line in lines:
        when = line[:8] if re.match(r"\d\d:\d\d:\d\d", line) else ""
        if "Corrupt USB packet" in line or "record layer failure" in line:
            out.add(HIGH, "USB link corrupted: bytes outside a packet (a raw print on the link?)", line, when)
        elif "USB session dropped" in line:
            reason = re.sub(r"\d+", "N", line.split("USB session dropped:", 1)[1].strip())[:60]
            out.add(MEDIUM, f"USB session dropped: {reason}", line, when)
        if "cannot reach Jarvis" in line:
            out.add(MEDIUM, "Jarvis was not running (the badge could not reach it)", line, when)
        if re.search(r"Traceback|TypeError|AttributeError|NameError", line):
            out.add(HIGH, "USB broker error", line, when)


# ---------------------------------------------------------------- Jarvis
def jarvis(lines, out):
    trace = None
    for line in lines:
        when = line[:8] if re.match(r"\d\d:\d\d:\d\d", line) else ""
        if line.startswith("Traceback"):
            trace = line
            continue
        if trace is not None:
            if line.startswith(" ") or not line.strip():
                continue
            out.add(HIGH, "Jarvis raised an exception", line, when)
            trace = None
        r = re.search(r"script refused: (?:load: )?(ux-[a-z]+)?(.*)", line)
        if r:
            rule = r[1] or "other"
            out.add(LOW, f"App refused by the check ({rule}; the writer retries)", r[0], when)
        if "script error:" in line:
            out.add(MEDIUM, "An app crashed on the badge", line.split("script error:", 1)[1], when)
        if "shell error:" in line:
            out.add(HIGH, "The badge's system shell hit an error", line.split("shell error:", 1)[1], when)
        if re.search(r" ERROR ", line) and "Error handling request" not in line:
            out.add(HIGH, "Jarvis logged an error", line, when)
        if "Error handling request" in line:
            out.add(MEDIUM, "An HTTP request to Jarvis failed (500)", line, when)
        if re.search(r"unknown device|refused badge|bad key from device", line):
            out.add(LOW, "A device was refused (unknown or bad key)", line, when)


# ---------------------------------------------------------------- turns
SORRY = re.compile(r"\b(sorry|couldn.?t|could not|can.?t|unable|failed)\b|抱歉|无法|没能|失败", re.I)


def draft(t, why):
    """A failed turn as a draft check case: what the wearer said, what the model saw (the status note and
    the dialogue before), what it did and why the turn counts as failed. turn_eval.py --drafts replays it."""
    return {"name": f"{t.get('time', '')} {str(t.get('transcript', ''))[:40]}", "time": t.get("time"),
            "say": t.get("transcript"), "status": t.get("status"), "history": t.get("before") or [],
            "did": [{"name": x.get("name"), "args": json.dumps(x.get("args"), ensure_ascii=False)[:600],
                     "ok": x.get("ok")} for x in t.get("tools") or []],
            "reply": str(t.get("reply") or "")[:300], "why": why}


def turns(lines, out, drafts=None):
    """drafts: a list that gets each failed turn the model saw, as a draft check case (draft)."""
    for line in lines:
        try:
            t = json.loads(line)
        except ValueError:
            continue
        when = str(t.get("time") or "")
        said = f"\u201c{t.get('transcript', '')}\u201d -> {t.get('reply', '')}"
        tools = t.get("tools") or []
        why = []
        for tool in tools:
            if tool.get("ok") is False:
                out.add(MEDIUM, f"A tool failed in a turn ({tool.get('name')})", f"{said} | {tool.get('error', '')}", when)
                why.append(f"{tool.get('name')} failed")
        writing = any(tool.get("name") == "badge_program" for tool in tools)
        if SORRY.search(str(t.get("reply") or "")):
            out.add(MEDIUM, "Jarvis told the wearer something failed", said, when)
            why.append("the reply says something failed")
        if t.get("error"):
            why.append(f"the turn failed: {t['error']}"[:200])
        if why and drafts is not None and t.get("status") and str(t.get("transcript") or "").strip():
            drafts.append(draft(t, why))
        total, first = t.get("total_ms") or 0, t.get("first_audio_ms") or 0
        if not writing and total > SLOW_TURN_MS:
            out.add(MEDIUM, f"Slow turn (over {SLOW_TURN_MS // 1000} s)", f"{total} ms: {said}", when)
        if first > SLOW_FIRST_AUDIO_MS and not writing:
            out.add(LOW, f"Slow first answer (over {SLOW_FIRST_AUDIO_MS // 1000} s)", f"{first} ms: {said}", when)
        if t.get("audio_s") and not str(t.get("transcript") or "").strip():
            out.add(LOW, "A voice turn heard nothing", "", when)
        rounds = t.get("rounds") or []
        if rounds:
            out.use["turns"] += 1
            out.use["calls"] += len(rounds)
            for k in ("prompt", "cached", "out"):
                out.use[k] += sum(int(r.get(k) or 0) for r in rounds)


def dumps(folder, marks, peek, out):
    """New corrupt-packet dumps. A packet in one that is plain text is a print that went raw onto the
    link: the badge's task watchdog, so far (its ROM print, from an interrupt), which is named."""
    seen = set(marks.get("usb_corrupt", []))
    files = sorted(p.name for p in folder.glob("*.txt")) if folder.is_dir() else []
    for name in files:
        if name not in seen:
            out.add(HIGH, "New corrupt-packet dump (what was on the link)", str(folder / name), name[:15])
            text = (folder / name).read_text(errors="replace")
            for raw in re.findall(r"raw bytes\n([0-9a-f]+)", text):
                try:
                    plain = bytes.fromhex(raw).decode("ascii")
                except ValueError:
                    continue                                 # (encrypted: not a print)
                if "task_wdt" in plain:
                    running = re.findall(r"CPU (\d): (\S+)", plain)
                    out.add(HIGH, "Badge watchdog fired: a core was starved for 5 s (taps and audio stall)",
                            "its print corrupted the USB link" + (": running " + ", ".join(
                                f"CPU {c} {t}" for c, t in running) if running else ""), name[:15])
    if not peek:
        marks["usb_corrupt"] = files


TAPE = ROOT / "badge_scripts" / ".evals" / "writer.jsonl"


def writer(tape, marks, peek, out, replay=True):
    """New writing attempts on the tape: replay the whole tape for free; a regression is serious."""
    new = read_new(tape, marks, peek, key="writer_tape")
    if not new or not replay:
        return
    python = ROOT / ".venv" / "bin" / "python"
    try:
        run = subprocess.run([str(python if python.exists() else sys.executable), str(ROOT / "scripts" / "writer_replay.py"),
                              "--tape", str(tape), "--json"], capture_output=True, text=True, timeout=600, cwd=ROOT)
        report = json.loads(run.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        out.add(LOW, "Could not replay the writer's tape (build the simulator: firmware/ear-voice/tests/host/build.sh)",
                str(e)[:120])
        return
    for r in report.get("results") or []:
        if r.get("verdict") == "REGRESSED":
            out.add(HIGH, "A recorded app the model got right now fails: the platform broke it (writer_replay)",
                    f"#{r.get('n')} {str(r.get('request'))[:60]}: {r.get('now', '')}")
    counts = report.get("counts") or {}
    out.add(LOW, "Writer tape replayed: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())),
            f"{len(new)} new attempts since the last check")


DRAFTS_MOST = 200                # draft cases kept (the oldest go)


def keep_drafts(path, new, out, peek):
    """Add the new failed turns to the draft check cases (private, in logs/), once each, and say so."""
    try:
        kept = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError):
        kept = []
    seen = {(d.get("time"), d.get("say")) for d in kept}
    new = [d for d in new if (d["time"], d["say"]) not in seen]
    for d in new:
        out.add(MEDIUM, "A failed turn, kept as a draft check case: write it a judge in scripts/turn_eval.py "
                "(turn_eval.py --drafts lists them)", f"\u201c{d['say']}\u201d: {'; '.join(d['why'])}", d["time"] or "")
    if new and not peek:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(d, ensure_ascii=False) + "\n" for d in (kept + new)[-DRAFTS_MOST:]),
                       encoding="utf-8")
        os.replace(tmp, path)


def apps(vault, marks, peek, out):
    """What the wearer did with apps since the last check: versions written, and each app's opens and
    seconds on screen (the vault's running totals, less what the last check saw)."""
    if not Path(vault).exists():
        return
    try:
        db = sqlite3.connect(f"file:{vault}?mode=ro", uri=True)
        titles = dict(db.execute("SELECT app, title FROM jarvis_vault ORDER BY first_seen"))
        titles.update(db.execute("SELECT digest, title FROM jarvis_vault"))       # (use is kept by either)
        written = db.execute("SELECT COUNT(*), MAX(first_seen) FROM jarvis_vault WHERE first_seen > ?",
                             (marks.get("apps", {}).get("written", 0),)).fetchone()
        totals = {app: [opens, seconds] for app, opens, seconds in
                  db.execute("SELECT app, SUM(opens), SUM(seconds) FROM jarvis_usage GROUP BY app")}
        db.close()
    except sqlite3.Error:
        return                                        # (an older vault, or one being written: next time)
    seen = marks.get("apps", {}).get("seen", {})
    used = []
    for app, (opens, seconds) in totals.items():
        was = seen.get(app, [0, 0])
        if opens > was[0] or seconds - was[1] >= 1:
            used.append({"title": titles.get(app) or app[:8], "opens": opens - was[0], "seconds": round(seconds - was[1])})
    used.sort(key=lambda u: -u["seconds"])
    out.apps = {"written": written[0], "used": used}
    if not peek:
        marks["apps"] = {"written": written[1] or marks.get("apps", {}).get("written", 0), "seen": totals}


def check(logs=ROOT / "logs", peek=False, tape=TAPE, replay=True, vault=None):
    mark_file = logs / ".log_check.json"
    try:
        marks = json.loads(mark_file.read_text())
    except (OSError, ValueError):
        marks = {}
    out = Findings()
    badge(read_new(logs / "badge_usb.log", marks, peek), out)
    broker(read_new(logs / "usb_broker.log", marks, peek), out)
    jarvis(read_new(logs / "jarvis.log", marks, peek), out)
    drafts = []
    turns(read_new(logs / "turns.jsonl", marks, peek), out, drafts)
    keep_drafts(logs / "turn_eval" / "drafts.jsonl", drafts, out, peek)
    dumps(logs / "usb_corrupt", marks, peek, out)
    writer(tape, marks, peek, out, replay)
    apps(vault or logs.parent / "vault.sqlite3", marks, peek, out)
    if not peek:
        tmp = mark_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(marks))
        os.replace(tmp, mark_file)
    return out.sorted()


def use_line(use):
    """One line of what the model was asked (the bill), or "" when it was not."""
    if not use or not use["calls"]:
        return ""
    if not use["prompt"]:
        return f"Model: {use['turns']} turns, {use['calls']} calls (their tokens were not recorded)."
    share = round(100 * use["cached"] / use["prompt"])
    return (f"Model: {use['turns']} turns, {use['calls']} calls, {use['prompt']:,} prompt tokens ({share}% from the "
            f"provider's cache), {use['out']:,} out.")


def apps_line(apps):
    """One line of what was written and what the wearer opened, or "" when neither happened."""
    if not apps or not (apps["written"] or apps["used"]):
        return ""
    opens, seconds = sum(u["opens"] for u in apps["used"]), sum(u["seconds"] for u in apps["used"])
    most = ", ".join(f"{u['title']} {u['seconds']} s" for u in apps["used"][:4])
    more = f", and {len(apps['used']) - 4} more" if len(apps["used"]) > 4 else ""
    return (f"Apps: {apps['written']} version{'' if apps['written'] == 1 else 's'} written; opened {opens} "
            f"time{'' if opens == 1 else 's'}, {seconds} s on screen" + (f": {most}{more}." if most else "."))


def show(findings):
    model = "\n".join(x for x in (use_line(getattr(findings, "use", None)), apps_line(getattr(findings, "apps", None))) if x)
    if not findings:
        return "\n".join(x for x in ("Nothing went wrong in the logs since the last check.", model) if x)
    lines = []
    for level in (HIGH, MEDIUM, LOW):
        group = [f for f in findings if f["level"] == level]
        if not group:
            continue
        lines.append(f"{NAMES[level]}:")
        for f in group:
            span = f" ({f['first']} .. {f['last']})" if f["first"] and f["count"] > 1 else (f" ({f['first']})" if f["first"] else "")
            lines.append(f"  {f['count']:>3} x {f['kind']}{span}")
            for e in f["examples"]:
                lines.append(f"        {e}")
    if model:
        lines.append(model)
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--peek", action="store_true", help="Do not move the mark: the next check sees the same")
    p.add_argument("--json", action="store_true", help="The findings as JSON")
    p.add_argument("--logs", type=Path, default=ROOT / "logs", help=argparse.SUPPRESS)
    a = p.parse_args()
    found = check(a.logs, a.peek)
    print(json.dumps(found, ensure_ascii=False, indent=1) if a.json else show(found))
    return 0


if __name__ == "__main__":
    sys.exit(main())
