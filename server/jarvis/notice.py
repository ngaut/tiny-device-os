"""How the wearer's habits went, for the model to bring up when something in it is worth saying (a
streak kept, a habit slipping). The model judges what is worth it, and whether and how to say it (in
the wearer's words, at most once, only when it fits); this only works out each habit's days.

Once a day, while the badge is online (the standing loop calls tick), Jarvis reads the data apps the
wearer let it read (opening.readable_data_apps: grants.readable, as Home and app_data) and works out how
each habit went on the days kept (screens.runs: a dots row of days). It costs no model call and wakes
nothing: the facts wait in the status note of the wearer's next turn.
"""
import asyncio
import logging
import time

log = logging.getLogger("jarvis.notice")

RETRY = 600                         # s before trying again when reading the apps failed
HABITS = 6                          # habits in the note at most
DAYS = 14                           # days of each, at most


class Notices:
    def __init__(self):
        self.day = None             # the day the facts are for
        self.facts = []
        self.task = None            # (reading the apps, in its own task: the loop never waits on the badge)
        self.retry_at = 0


def store(ctx):
    if "notices" not in ctx:
        ctx["notices"] = Notices()
    return ctx["notices"]


def facts_of(title, runs):
    """One app's habits (screens.runs) as lines for the model: each day held (✓) or not (✗), oldest first."""
    out = []
    for r in runs:
        days = r["days"][-DAYS:]
        today = "" if r["today"] is None else ("; today so far ✓" if r["today"] else "; today so far ✗")
        out.append(f"{title}: “{r['when']}” the last {len(days)} days up to yesterday, oldest first: "
                   f"{''.join('✓' if d else '✗' for d in days)}{today}")
    return out


async def refresh(ctx, sess):
    """Work out today's facts from the apps the wearer let Jarvis read."""
    from .badge import Badge
    from .scripts import opening, screens
    n, today, facts = store(ctx), time.strftime("%Y-%m-%d"), []
    apps = await opening.readable_data_apps(Badge(ctx, sess))
    for title, app, data in apps:
        facts += facts_of(title, screens.runs(app, data, today))
    n.day, n.facts = today, facts[:HABITS]
    log.info("notice: %d facts for %s, from %d apps Jarvis may read", len(n.facts), today, len(apps))


async def tick(ctx, sess):
    """A new day (or Jarvis started) and the badge is online: work the facts out again, in its own task."""
    n = store(ctx)
    if (sess is None or getattr(sess, "script_hash", None) is None or n.day == time.strftime("%Y-%m-%d")
            or (n.task and not n.task.done()) or time.monotonic() < n.retry_at):
        return

    async def run():
        try:
            await refresh(ctx, sess)
        except Exception:                                    # noqa: BLE001  (noticing never breaks the loop)
            log.exception("notice: refresh failed")
            n.retry_at = time.monotonic() + RETRY
    n.task = asyncio.create_task(run())


def note(facts):
    """The status note's line for these facts."""
    return ("How the user's habits went, from apps they let you read (unlike the rest of this note, you may "
            "bring one up unasked when something in it is worth saying, as a streak kept or a habit slipping: "
            "at most one, briefly and in your own words, only when it fits what they are doing and you have "
            "not already today; never as a lecture): " + "; ".join(facts))


def status_line(hv):
    """For the status note of the wearer's own turns: today's facts, or ""."""
    n = store(hv.ctx)
    if n.day != time.strftime("%Y-%m-%d") or not n.facts:
        return ""
    return note(n.facts)
