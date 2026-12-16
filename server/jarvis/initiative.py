"""Jarvis speaking first: when something happens on the badge that may be worth a word, the model
decides whether to say anything, and what.

The moments (events.py) that may be: the wearer coming back to the badge after a while ("back": the
shell sends it when a touch or the key wakes it after BACK_MIN minutes unused) and a shake no standing
instruction waits for (the wearer reaching for Jarvis). The model gets the moment as a turn of its own
(origin "moment"): it sees what a wearer's turn sees of them (their memory, how their habits went, the
check-ins and instructions pending, the time), may use the tools a standing instruction may, and says
nothing when nothing is worth it (it answers [quiet]; the badge then shows nothing at all).

Code only chooses which moments reach the model and how often, since each costs a model turn: never in
the quiet hours (standing.quiet), never while the wearer or Jarvis talks (SETTLE s after the event:
the wearer may start talking anyway), at most PER_HOUR an hour and GAP seconds apart, never for an
event a standing instruction is waiting for (that is the user's own word for it), and only while config
initiative.on.
"""
import asyncio
import collections
import json
import logging
import time

from . import events, standing

log = logging.getLogger("jarvis.initiative")

BACK_MIN = 120              # minutes unused before a wake is "back" (the shell's BACK_MS)
PER_HOUR = 3                # moments the model gets an hour, at most
GAP = 15 * 60               # seconds between two, at least
READS = ("standing_list", "apps_list", "app_restore", "app_data")   # a look that changes nothing


def looked(call):
    """A tool call of a turn (turn.py's m["tools"] entry) that only looked: READS, or badge_app get."""
    if call["name"] in READS:
        return True
    try:
        return call["name"] == "badge_app" and json.loads(call.get("args") or "{}").get("action") == "get"
    except (ValueError, AttributeError):
        return False


SETTLE = 3                  # seconds after the event before deciding (the wearer may start talking)

PREFIX = ("(Nobody asked you anything: {what} Say something only if it is worth their attention now: "
          "something of theirs coming up or worth following up, a habit worth a word, an answer they were "
          "waiting for. Then a sentence or two, in their language. If nothing is, reply only [quiet]: the "
          "badge then stays as it is. Never greet only to greet, and never repeat what you said today.)")


def _hours(seconds):
    h = int(seconds // 3600)
    return f"{h} hours" if h >= 2 else "an hour" if h == 1 else f"{max(1, int(seconds // 60))} minutes"


def what(name, data, talked=None):
    """The moment, as the model reads it; talked: seconds since the wearer's last turn (the history
    carries no times: without it the model cannot tell yesterday's words from this morning's)."""
    since = f" You last talked with them {_hours(talked)} ago." if talked is not None else ""
    if name == "back":
        mins = data.get("away_min") if isinstance(data, dict) else None
        away = (f"{int(mins) // 60} hours" if isinstance(mins, (int, float)) and mins >= 120 else "a while")
        return f"the user just picked up the badge, unused for {away}.{since}"
    if name == "shake":
        return ("the user shook the badge (no instruction of theirs waits for a shake): they may be "
                f"reaching for you; if you cannot tell why, you may ask in a few words, ending with [listen].{since}")
    return None


def _limits_ok(ctx):
    runs = ctx.setdefault("moment_runs", collections.deque())
    now = time.time()
    while runs and now - runs[0] > 3600:
        runs.popleft()
    return len(runs) < PER_HOUR and (not runs or now - runs[-1] >= GAP)


def _claimed(ctx, name):
    """A standing instruction waits for this event: it is the user's, not a moment. (Read without
    making the store when there is none, as standing._on_event.)"""
    from pathlib import Path
    if "standing" not in ctx and not Path(ctx["cfg"]["server"].get("standing_file") or "standing.json").exists():
        return False
    return any(it["trigger"].get("on") == name for it in standing.store(ctx).items)


def _on_event(ctx, ev):
    """The event stream's subscriber: a moment that may be worth a word goes to the model."""
    name = ev["name"]
    if name not in ("back", "shake") or not (ctx["cfg"].get("initiative") or {}).get("on", True):
        return
    if name == "back":
        d = ev.get("data")
        if not isinstance(d, dict) or not isinstance(d.get("away_min"), (int, float)) or d["away_min"] < BACK_MIN:
            return
    if _claimed(ctx, name) or standing.badge(ctx) is None:
        return
    task = asyncio.create_task(_run(ctx, name, ev.get("data")))
    ctx.setdefault("moment_tasks", set()).add(task)
    task.add_done_callback(ctx["moment_tasks"].discard)


async def _run(ctx, name, data):
    """After SETTLE s (a wake by the key may be the start of talking), start the moment's turn if the
    badge is free; False when it did not."""
    from .gateway import start_turn
    await asyncio.sleep(SETTLE)
    if _claimed(ctx, name) or standing._quiet(ctx["cfg"].get("standing") or {}, time.time()):
        return False
    sess = standing.badge(ctx)
    if sess is None or standing._busy(sess):
        return False                                    # (the wearer is talking already: that is theirs)
    if not _limits_ok(ctx):
        log.info("moment %s: not now (%d in the last hour)", name, len(ctx["moment_runs"]))
        return False
    ctx["moment_runs"].append(time.time())
    log.info("moment %s: the model decides whether to speak", name)
    at = ctx.get("wearer_turn_at")
    await start_turn(sess, ctx, text=PREFIX.format(what=what(name, data, time.time() - at if at else None)),
                     origin="moment")
    return True


events.subscribe(_on_event)
