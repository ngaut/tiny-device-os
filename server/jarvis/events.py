"""One event stream per badge workspace: what happened, for everything in Jarvis that reacts to it.

Publishers (all through publish(ctx, name, data)):
    "online" / "offline"        the badge's link to Jarvis (gateway.ws_badge)
    "back"                      the wearer woke the badge after a long while unused ({"away_min"}; the
                                shell's, scripts/install.handle)
    a gesture name              the badge's motion gestures, P.GESTURES (gateway.handle)
    "badge:<name>"              an app on the badge called send("<name>", data) (scripts/install.handle)
    "standing"                  a standing instruction was carried out ({"id", "why"}; standing._run)
    "made"                      an app Jarvis was writing in the background ended ({"app", "ok"}; scripts/making.py)

Subscribers (subscribe(fn)) are called at once, in the publisher's task, with (ctx, event); one
that fails is logged and the rest still run, so a publisher (the badge's connection) never dies of
one. Standing instructions are such a subscriber (standing._on_event, with their own rate limits), and
so is Jarvis speaking first (initiative._on_event: the model decides whether a moment is worth a word).
Jarvis's live status reads the recent ones (status_line). The history is bounded (HISTORY events,
each event's data cut to DATA_CHARS) and kept in memory only: it is what happened lately, not a log.
"""
import collections
import json
import logging
import re
import time

log = logging.getLogger("jarvis.events")

HISTORY = 100               # events kept per workspace
DATA_CHARS = 200            # of an event's data, as JSON
NAME_CHARS = 54             # "badge:" + the 47 a badge event's name may have (scripts/install.handle)
STATUS_EVENTS, STATUS_WINDOW = 6, 15 * 60      # what the live status shows: at most, seconds back

_subscribers = []


def subscribe(fn):
    """fn(ctx, event) runs for every event published from now on (once, however often subscribed)."""
    if fn not in _subscribers:
        _subscribers.append(fn)


def unsubscribe(fn):
    if fn in _subscribers:
        _subscribers.remove(fn)


def _brief(data):
    """data, small enough to keep: as it is, or cut to DATA_CHARS of its JSON."""
    if data is None:
        return None
    try:
        text = json.dumps(data, ensure_ascii=False)
    except (TypeError, ValueError):
        text = json.dumps(str(data), ensure_ascii=False)
        data = str(data)
    return data if len(text) <= DATA_CHARS else text[:DATA_CHARS] + "…"


def history(ctx):
    if "events" not in ctx:
        ctx["events"] = collections.deque(maxlen=HISTORY)
    return ctx["events"]


def publish(ctx, name, data=None):
    """Something happened on this workspace's badge: keep it, and tell every subscriber."""
    ev = {"name": str(name)[:NAME_CHARS], "t": time.time(), "data": _brief(data)}
    history(ctx).appendleft(ev)
    for fn in list(_subscribers):
        try:
            fn(ctx, ev)
        except Exception:                                   # noqa: BLE001  (never the publisher's problem)
            log.exception("event %s: subscriber %s failed", ev["name"], getattr(fn, "__name__", fn))
    return ev


def recent(ctx, seconds=None, limit=None):
    """The newest events first, within `seconds` (None: all kept), at most `limit`."""
    now, out = time.time(), []
    for ev in history(ctx):
        if seconds is not None and now - ev["t"] > seconds:
            break
        out.append(ev)
        if limit is not None and len(out) >= limit:
            break
    return out


def _ago(seconds):
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    return f"{int(seconds // 3600)} h ago"


_PLAIN = re.compile(r"[A-Za-z0-9_]{1,40}")      # a name a program chose, shown only when it is a plain word
_LINK = {"online": "the badge connected", "offline": "the badge disconnected",
         "back": "the user picked up the badge after a while"}


def _label(ev):
    """An event for the model: its name only (data a program sent stays out of the prompt)."""
    name, d = ev["name"], ev.get("data")
    if name == "standing" and isinstance(d, dict):
        return f"standing instruction #{d.get('id')} ran ({d.get('why')})"
    if name == "made" and isinstance(d, dict):
        app = str(d.get("app") or "an app")[:60]
        return f"the app you were writing, {app}, " + ("runs on the badge" if d.get("ok") else "did not work")
    if name.startswith("badge:"):
        return "badge event " + (name[6:] if _PLAIN.fullmatch(name[6:]) else "(unnamed)")
    return _LINK.get(name) or ("gesture " + name if _PLAIN.fullmatch(name) else "event")


def status_line(ctx):
    """For Jarvis's live status note: the last few events, short; "" when nothing happened lately."""
    evs = recent(ctx, STATUS_WINDOW, STATUS_EVENTS)
    if not evs:
        return ""
    now = time.time()
    return "recent events: " + ", ".join(f"{_label(e)} ({_ago(now - e['t'])})" for e in evs)
