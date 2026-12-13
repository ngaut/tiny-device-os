"""The writer's tape: every answer the model gave the app writer, kept so it can be replayed for free.

Each attempt of the generation loop (writer.py `_program`, and `scripts/app_lab.py`'s paid runs) adds
one JSON line to <app_dir>/.evals/writer.jsonl: the request, its interaction and permissions, the
attempt, a short hash of the system prompt, the model's whole answer and what came of it ("ok", or
the error the writer or the badge gave). `scripts/writer_replay.py` runs recorded answers through
today's lint and the badge's check (check_app) with no model and no badge: an answer that passed then
and fails now is a regression of the platform (the ui library, lint, the check), not of the model.

Local user data, like .revisions: never synced, never committed (the user's requests are in it).
Bounded: past MAX_BYTES only the newest KEEP lines stay.
"""
import hashlib
import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger("jarvis.scripts")

KEEP = 1000
MAX_BYTES = 8 * 1024 * 1024
# Outcomes that say nothing about the code: the wearer switched apps, the link, a local app.
NOT_THE_CODE = ("App changed", "the badge did not answer", "Local app active", "this badge does not run scripts",
                "The badge did not")


def path(ctx):
    from .install import app_dir
    return Path(app_dir(ctx)) / ".evals" / "writer.jsonl"


def entry(request, interaction, allowed, action, attempt, system, text, outcome):
    return {"t": round(time.time()), "request": str(request)[:2000], "interaction": interaction,
            "allow": sorted(allowed or ()), "action": action, "attempt": attempt,
            "system": hashlib.sha256((system or "").encode()).hexdigest()[:16],
            "text": text or "", "outcome": outcome or "ok"}


def append(file, rec):
    """Add rec to the tape at file; never raises (a full disk must not fail an install)."""
    try:
        file = Path(file)
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if file.stat().st_size > MAX_BYTES:
            trim(file)
    except OSError as e:
        log.warning("writer tape: not recorded: %s", e)


def record(ctx, **fields):
    """Record one writer attempt; never raises."""
    try:
        file = path(ctx)
    except (KeyError, TypeError, AttributeError) as e:      # a context with no scripts folder
        log.debug("writer tape: no folder: %s", e)
        return
    append(file, entry(**fields))


def trim(file, keep=KEEP):
    lines = Path(file).read_text(encoding="utf-8").splitlines(keepends=True)[-keep:]
    tmp = Path(file).with_suffix(".tmp")
    tmp.write_text("".join(lines), encoding="utf-8")
    os.replace(tmp, file)


def read(file):
    """The records of a tape, oldest first; a damaged line is skipped."""
    out = []
    try:
        for line in Path(file).read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and isinstance(rec.get("text"), str):
                out.append(rec)
    except OSError:
        pass
    return out


def about_the_code(outcome):
    """Did this outcome judge the code (ok, or a lint, check or runtime error)?"""
    return not any(str(outcome or "").startswith(p) for p in NOT_THE_CODE)
