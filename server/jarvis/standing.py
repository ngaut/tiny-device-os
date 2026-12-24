"""Standing instructions: the user's everyday agents, kept as data, not code.

A standing instruction is a trigger and a sentence: "every day at 08:00: tell me today's weather
and my first appointment, briefly", "in 25 minutes: tell me the focus time is over", "when I shake
the badge: say the battery level". When it is due, the sentence goes to Jarvis as a turn of its own
(marked as a standing instruction), so it can use every tool it has: speak, put something on the
badge. Nothing new runs on the Mac and no program is written. An instruction that is only words to say
(the model gives them as say instead of instruction) is said at once, with no turn.

Triggers (exactly one):
    {"at": <unix time>}                  once (from in_minutes, or a date and time); then removed
    {"daily": "HH:MM", "days": [0..6]}   every day at a time (days: Monday = 0; absent = every day)
    {"every": <minutes>}                 every N minutes (at least MIN_EVERY)
    {"on": <event>}                      when something happens on the badge: see EVENTS

Event triggers are a subscription to the workspace's event stream (events.py), the same stream
Jarvis's live status reads: the badge coming online, its gestures and its apps' send("<name>")
(badge:<name>) are published there, and _on_event runs the instructions waiting for them. Each
instruction carried out is published back as a "standing" event (never a trigger itself).

Kept in server.standing_file (local data). The tools standing_add,
standing_list and standing_remove are how Jarvis manages them; /api/standing lists them.

Watching a data app: an instruction may name one (app) whose values the wearer let Jarvis read. An if
(an expression of its names, screens/expressions.py's) must hold when it is due, else nothing happens; words to
say show its values as {expressions}; any other instruction gets the values with it. All worked out
here, so a reminder that is not needed, or only says words, costs no model turn.

Kept on the badge too (badge_scripts/lib/reminders.lua): whenever they change, the next times of the
instructions with words of their own to show (say, or words beside an instruction) go to the badge
(keep_on_badge). One due while Jarvis is out of reach, or that Jarvis did not take, the badge rings
itself with those words; an alarm it always rings itself. It tells what it rang ("rang", on_rang), so
nothing comes twice, and a turn that failed before a word was heard is rung by the badge (_ring).

Check-ins of Jarvis's own (own): the model may set one unasked, in a turn the wearer started, to
follow something up later ("in 25 minutes: ask how the focus session went"): once (in_minutes or at),
OWN_MOST pending at most, listed as its own, and carried out as its own when due (OWN_PREFIX). It
costs a model turn only when due, as any instruction.

Limits: a time trigger that comes while the user or Jarvis is talking waits for the turn to end;
one that finds the badge offline (or in the quiet hours) runs when it can, within GRACE seconds,
else it is skipped (a missed reminder an hour late helps nobody). An event trigger runs at most
once a minute (an hour for "online", so a flaky Wi-Fi does not repeat the morning briefing), and at
most PER_HOUR instructions run an hour.
"""
import asyncio
import collections
import json
import logging
import re
import time
from pathlib import Path

from aiohttp import web

from . import events
from . import protocol as P

log = logging.getLogger("jarvis.standing")

EVENTS = {
    "online": "the badge connects to Jarvis (e.g. it was switched on)",
    "back": "the user picks up the badge after two hours or more without using it",
    "shake": "the user shakes the badge",
    "tilt_left": "the user holds the badge tilted to the left",
    "tilt_right": "the user holds the badge tilted to the right",
    "tip_forward": "the user holds the badge tipped forward (top edge away from them)",
    "tip_back": "the user holds the badge tipped back (top edge toward them)",
    "face_down": "the user lays the badge face down",
}
GESTURES = P.GESTURES        # the badge's motion gestures (abi/kernel.toml)
BADGE_EVENT = re.compile(r"^badge:[A-Za-z0-9_]{1,40}$")    # the badge's program called send("<name>", ...)
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MIN_EVERY = 5               # minutes
MAX_ITEMS = 50
GRACE = 30 * 60             # seconds a due time trigger may wait (offline, busy, quiet hours)
EVENT_GAP = {"online": 3600}
DEFAULT_GAP = 60
PER_HOUR = 20
TICK = 1.0
ON_BADGE = 16               # times the badge keeps (reminders.lua R.MOST), from the next HORIZON seconds
HORIZON = 7 * 24 * 3600
WORDS_BYTES = 120           # of each (reminders.lua R.WORDS)
RANG_WAIT = 8               # seconds after connecting that the badge may take to tell what it rang
ALARM_WAIT = 90             # seconds after which Jarvis says an alarm the badge did not ring
# The tools that change the instructions: never in a turn an instruction started (turn.run_turn), so
# carrying one out cannot add more.
CHANGES = ("standing_add", "standing_remove")

PREFIX = ("(A standing instruction the user gave earlier is due now. Carry it out without asking "
          "back, briefly; the user may be doing something else.) ")
# Check-ins Jarvis sets itself (standing_add own): once, a few at a time, only from the wearer's turns.
OWN_MOST = 3
OWN_PREFIX = ("(A check-in you set yourself earlier, unasked, is due now. Follow it up in a sentence or two; "
              "the user may be doing something else and may not want it.) ")


# ---------------------------------------------------------------- time
def _now():
    return time.time()


def _hhmm(text):
    m = re.fullmatch(r"\s*(\d{1,2})[:：.](\d{2})\s*", str(text))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError(f"a time is HH:MM, not {text!r}")
    return int(m.group(1)), int(m.group(2))


def _at(text, now):
    """'YYYY-MM-DD HH:MM' or 'HH:MM' (the next one) as a unix time."""
    text = str(text).strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})[ T](\d{1,2}:\d{2})", text)
    if m:
        h, mi = _hhmm(m.group(4))
        t = time.mktime((int(m.group(1)), int(m.group(2)), int(m.group(3)), h, mi, 0, 0, 0, -1))
        if t <= now:
            raise ValueError(f"{text} has passed")
        return t
    h, mi = _hhmm(text)
    lt = time.localtime(now)
    t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, mi, 0, 0, 0, -1))
    return t if t > now else time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + 1, h, mi, 0, 0, 0, -1))


def next_due(trig, after):
    """The first time after `after` that `trig` fires (None for an event trigger, or a one-shot
    already past)."""
    if "at" in trig:
        return trig["at"] if trig["at"] > after else None
    if "every" in trig:
        return after + trig["every"] * 60
    if "daily" in trig:
        h, mi = _hhmm(trig["daily"])
        days = trig.get("days") or list(range(7))
        lt = time.localtime(after)
        for d in range(8):                                  # (mktime normalises day overflow)
            t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + d, h, mi, 0, 0, 0, -1))
            if t > after and time.localtime(t).tm_wday in days:
                return t
    return None


def describe(trig):
    if "at" in trig:
        return "once at " + time.strftime("%Y-%m-%d %H:%M", time.localtime(trig["at"]))
    if "every" in trig:
        return f"every {trig['every']} minutes"
    if "daily" in trig:
        days = trig.get("days")
        return f"at {trig['daily']} " + ("every day" if not days else "on " + ", ".join(DAYS[d] for d in days))
    return f"when {EVENTS.get(trig['on'], trig['on'])}" if not trig["on"].startswith("badge:") else \
        f"when the badge's program sends {trig['on'][6:]!r}"


def _quiet(cfg, t):
    """Is t in the quiet hours ("23:00-07:00"; "" = none)?"""
    q = str(cfg.get("quiet") or "").strip()
    if not q:
        return False
    a, b = (_hhmm(x) for x in q.split("-", 1))
    lt = time.localtime(t)
    now, start, end = lt.tm_hour * 60 + lt.tm_min, a[0] * 60 + a[1], b[0] * 60 + b[1]
    return start <= now < end if start <= end else now >= start or now < end


# ---------------------------------------------------------------- the store
class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.items, self.next_id = [], 1
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self.items, self.next_id = list(d.get("items") or []), int(d.get("next_id") or 1)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            log.warning("standing instructions: cannot read %s: %s (starting empty)", self.path, e)
        now = _now()
        for it in self.items:                               # missed while the server was down
            if it.get("due") and it["due"] < now - GRACE:
                it["due"] = next_due(it["trigger"], now)
        self.items = [it for it in self.items if "on" in it["trigger"] or it.get("due")]

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"next_id": self.next_id, "items": self.items}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)



def store(ctx):
    if "standing" not in ctx:
        ctx["standing"] = Store(ctx["cfg"]["server"].get("standing_file") or "standing.json")
    return ctx["standing"]


def _view(it):
    out = {"id": it["id"], "say" if it.get("say") else "instruction": it["text"], "when": describe(it["trigger"])}
    if it.get("alarm"):
        out["alarm"] = True
    if it.get("words"):
        out["words"] = it["words"]
    if it.get("own"):
        out["by"] = "Jarvis (unasked)"
    if it.get("app"):
        out["app"] = it["app"] + (f", if {it['if']}" if it.get("if") else "")
    if it.get("due"):
        out["next"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(it["due"]))
    return out


def trigger_from(args, now):
    """The trigger the tool's arguments describe (exactly one of in_minutes, at, daily,
    every_minutes, on)."""
    given = [k for k in ("in_minutes", "at", "daily", "every_minutes", "on") if args.get(k) not in (None, "", [])]
    if len(given) != 1:
        raise ValueError("give exactly one of in_minutes, at, daily, every_minutes, on"
                         + (f" (got {', '.join(given)})" if given else ""))
    k = given[0]
    if k == "in_minutes":
        m = float(args[k])
        if not 0 < m <= 7 * 24 * 60:
            raise ValueError("in_minutes: more than 0, at most a week")
        return {"at": now + m * 60}
    if k == "at":
        return {"at": _at(args[k], now)}
    if k == "daily":
        _hhmm(args[k])
        trig = {"daily": "%02d:%02d" % _hhmm(args[k])}
        days = args.get("weekdays")
        if days:
            if isinstance(days, str):
                days = re.split(r"[\s,]+", days.strip())
            try:
                trig["days"] = sorted({DAYS.index(str(d).lower()[:3]) for d in days})
            except ValueError:
                raise ValueError(f"weekdays are {', '.join(DAYS)}")
        return trig
    if k == "every_minutes":
        m = int(float(args[k]))
        if m < MIN_EVERY:
            raise ValueError(f"every_minutes: at least {MIN_EVERY}")
        return {"every": m}
    ev = str(args[k]).strip()
    if ev not in EVENTS and not BADGE_EVENT.match(ev):
        raise ValueError(f"on: one of {', '.join(EVENTS)}, or badge:<name>")
    return {"on": ev}


# ---------------------------------------------------------------- tools
SPECS = {
    "standing_add": {
        "cap": None, "local": True,
        "description": "Save an instruction to carry out later or repeatedly (reminders, routines, briefings): "
                       "use exactly one of in_minutes, at, daily (+ weekdays), every_minutes or on. When it is "
                       "due you get it as a request and can use all your tools; or give say instead: the exact "
                       "words to say then, with no turn (a plain reminder). With app (a data app the user let "
                       "you read) it watches that app's saved values: if must hold when it is due, else nothing "
                       "happens; say may show them as {expressions}, e.g. app 'Water', if 'glasses < goal', "
                       "say '{glasses} of {goal} glasses so far today'. The badge keeps the timed ones too and "
                       "shows their words with a chime if you are out of reach then: beside an instruction that "
                       "reminds of something, give words. An alarm (wake me at 7, set an alarm) is alarm: true "
                       "with say: the badge sounds it until they touch it, even muted.",
        "parameters": {"type": "object", "properties": {
            "instruction": {"type": "string", "description": "what to do, as a request to Jarvis"},
            "say": {"type": "string", "description": "instead of instruction: the words to say, as they are"},
            "words": {"type": "string", "description": "beside instruction: the few words the badge shows if you "
                      "are out of reach then, in the user's language, as 'Call Mum'"},
            "alarm": {"type": "boolean", "description": "an alarm, not a reminder; say is what it shows"},
            "in_minutes": {"type": "number"},
            "at": {"type": "string", "description": "'HH:MM' or 'YYYY-MM-DD HH:MM'"},
            "daily": {"type": "string", "description": "'HH:MM'"},
            "weekdays": {"type": "array", "items": {"type": "string", "enum": DAYS}},
            "every_minutes": {"type": "number", "description": f"at least {MIN_EVERY}"},
            "on": {"type": "string", "description": "an event: " + ", ".join(EVENTS)
                   + " (gestures of the badge in the hand), or badge:<name> (the badge's script sends it)"},
            "app": {"type": "string", "description": "a Kept data app whose saved values it uses"},
            "if": {"type": "string", "description": "app: an expression of its names that must hold, as "
                   "'glasses < goal' or 'chores_done < chores_total'"},
            "own": {"type": "boolean", "description": "true when you set it yourself, unasked: a check-in to "
                    "follow up something ahead that matters to them (an interview, an exam, a hard talk), once "
                    f"after it (in_minutes or at; {OWN_MOST} pending at most); tell the user you will"}},
            },
    },
    "standing_list": {
        "cap": None, "local": True, "who": "free",
        "description": "List the standing instructions with their ids.",
        "parameters": {"type": "object", "properties": {}},
    },
    "standing_remove": {
        "cap": None, "local": True,
        "description": "Remove a standing instruction by its id.",
        "parameters": {"type": "object", "properties": {
            "id": {"type": "number"}}, "required": ["id"]},
    },
}


def tool(hv, name, args):
    """Run standing_add / standing_list / standing_remove; the result for the LLM."""
    ctx = hv.ctx
    st = store(ctx)
    if name == "standing_list":
        return {"ok": True, "instructions": [_view(it) for it in st.items]}
    from . import grants
    if not grants.kind().changes_standing:              # (the tool list already leaves them out)
        return {"ok": False, "error": "a standing instruction being carried out cannot change the instructions"}
    if name == "standing_remove":
        try:
            iid = int(args.get("id"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "id must be a number"}
        it = next((x for x in st.items if x["id"] == iid), None)
        if it is None:
            return {"ok": False, "error": f"no standing instruction {iid}"}
        st.items.remove(it)
        st.save()
        log.info("standing #%d removed (%s)", iid, it["text"][:60])
        return {"ok": True, "removed": _view(it)}
    if args.get("own") is True:
        if not grants.kind().wearer:
            return {"ok": False, "error": "a check-in of your own is set only in a turn the user started"}
        if not (args.get("in_minutes") or args.get("at")):
            return {"ok": False, "error": "a check-in of your own happens once: give in_minutes or at"}
        if args.get("say") or not args.get("instruction"):
            return {"ok": False, "error": "a check-in of your own is an instruction to you (you follow it up then, "
                                          "in your own words), never say: words said as they are"}
        if sum(1 for x in st.items if x.get("own")) >= OWN_MOST:
            return {"ok": False, "error": f"{OWN_MOST} check-ins of your own are pending already: no more"}
    extra = {"own": True} if args.get("own") is True else None
    if args.get("app"):
        return _add_watching(hv, st, args, extra)       # (it reads the app on the badge first)
    return _add(st, args, extra)


def _add(st, args, extra=None):
    """standing_add's own work: the instruction (or the words to say) kept with its trigger (and extra:
    app, if)."""
    if bool(args.get("instruction")) == bool(args.get("say")):
        return {"ok": False, "error": "give instruction (a request carried out when due) or say (words said as "
                                      "they are), one of them"}
    text = str(args.get("instruction") or args.get("say")).strip()[:1000]
    if not text:
        return {"ok": False, "error": "instruction is empty"}
    extra = {**(extra or {}), **({"say": True} if args.get("say") else {})}
    if args.get("alarm") is True:
        if not args.get("say") or args.get("app") or args.get("on"):
            return {"ok": False, "error": "an alarm is say (what the badge shows) and a time: no instruction, app or on"}
        extra["alarm"] = True
    words = " ".join(str(args.get("words") or "").split())
    if words and not extra.get("say"):
        extra["words"] = words[:200]
    if len(st.items) >= MAX_ITEMS:
        return {"ok": False, "error": f"{MAX_ITEMS} standing instructions at most; remove some first"}
    now = _now()
    try:
        trig = trigger_from(args, now)
    except (ValueError, TypeError) as e:
        return {"ok": False, "error": str(e)}
    same = next((x for x in st.items if x["trigger"] == trig and x["text"].strip().lower() == text.lower()
                 and bool(x.get("say")) == bool(extra.get("say"))
                 and bool(x.get("alarm")) == bool(extra.get("alarm"))), None)
    if same is not None:                                 # the same again: keep the one there is
        return {"ok": True, "already": _view(same)}
    it = {"id": st.next_id, "text": text, "trigger": trig, **extra,
          "due": next_due(trig, now), "created": time.strftime("%Y-%m-%d %H:%M"), "runs": 0, "last": None}
    st.next_id += 1
    st.items.append(it)
    st.save()
    log.info("standing #%d added: %s: %s", it["id"], describe(trig), text[:80])
    return {"ok": True, "added": _view(it)}


async def _add_watching(hv, st, args, extra=None):
    """standing_add with app: the app must be a data app the wearer let Jarvis read, and if and the
    words to say read only its names."""
    from .scripts import opening, screens
    state, title = await opening.state_by_title(hv, args["app"])
    if state is None:
        return title
    extra = {**(extra or {}), "app": title}
    try:
        if args.get("if"):
            extra["if"] = _known(screens, args["if"], state, "if")
        for src in re.findall(r"\{(.*?)\}", str(args.get("say") or "")):
            _known(screens, src, state, "the words")
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    return _add(st, args, extra)


def _known(screens, src, state, what):
    unknown = sorted(screens.expr_names(src, what) - set(state))
    if unknown:
        raise ValueError(f"{what}: {', '.join(unknown)} is not one of the app's names ({', '.join(sorted(state))})")
    return str(src).strip()


def watched(it, state):
    """What a due instruction watching an app (it["app"]) does with that app's state: None when its if
    does not hold (nothing happens), else its text: words to say filled from the state, or the request
    with the state after it (so the turn need not read the app)."""
    from .scripts import screens
    if it.get("if"):
        v = screens.evaluate(it["if"], state)
        if v is False or v is None:
            return None
    if it.get("say"):
        return screens.fill(it["text"], state)
    shown = ", ".join(f"{k} {screens.text_of(v)}" for k, v in sorted(state.items()))
    return f"{it['text']} ({it['app']} now: {shown})"


def status_line(hv):
    """For Jarvis's live status note: the standing instructions, short."""
    items = store(hv.ctx).items
    if not items:
        return ""
    shown = "; ".join(f"#{it['id']} {describe(it['trigger'])}{' (yours)' if it.get('own') else ''}: {it['text'][:60]}"
                      for it in items[:8])
    return f"standing instructions: {shown}" + (f" (+{len(items) - 8} more)" if len(items) > 8 else "")


# ---------------------------------------------------------------- running them
def badge(ctx):
    """The badge's connection, or None while it is offline."""
    open_ = [s for s in ctx["sessions"].values() if not s.ws.closed]
    return max(open_, key=lambda s: s.connected_at, default=None)


def _busy(sess):
    return sess.listening or (sess.turn_task is not None and not sess.turn_task.done())


# ---------------------------------------------------------------- kept on the badge
def shown_words(it):
    """What the badge shows of an instruction it rings itself; "" when only Jarvis can carry it out (no
    words given, words that need an app's values, a check-in of Jarvis's own)."""
    if it.get("app") or it.get("own") or not it.get("due"):
        return ""
    text = it["text"] if it.get("say") else it.get("words") or ""
    text = " ".join(text.split()).encode("utf-8")
    if len(text) > WORDS_BYTES:                          # (cut between characters)
        text = text[:WORDS_BYTES - 3].decode("utf-8", "ignore").rstrip().encode("utf-8") + "…".encode("utf-8")
    return text.decode("utf-8")


def for_badge(items, cfg, now):
    """The next times the badge keeps, soonest first: {id, at, ms, words, time, alarm?}. Every
    instruction's next time comes before any one's later times; none (but an alarm) in the quiet hours."""
    out = []
    for it in items:
        words = shown_words(it)
        due, nth = it.get("due"), 0
        while words and due and due < now + HORIZON and nth < ON_BADGE:
            if due > now - GRACE and (it.get("alarm") or not _quiet(cfg, due)):
                out.append((nth, due, {"id": it["id"], "at": int(due), "ms": round((due - now) * 1000), "words": words,
                                       "time": time.strftime("%H:%M", time.localtime(due)),
                                       **({"alarm": True} if it.get("alarm") else {})}))
            due, nth = next_due(it["trigger"], due), nth + 1
    out.sort(key=lambda x: x[:2])
    return [e for _, _, e in sorted(out[:ON_BADGE], key=lambda x: x[1])]


async def keep_on_badge(ctx, sess, took=None):
    """Send the badge its next times when they changed since this connection last got them (every hour
    too: later times come within reach). took: the keys of what it told it rang, so it forgets them."""
    st = store(ctx)
    cfg, now = ctx["cfg"].get("standing") or {}, _now()
    state = (int(now // 3600), str(cfg.get("quiet") or ""),
             tuple((it["id"], it.get("due"), shown_words(it), bool(it.get("alarm"))) for it in st.items))
    if took is None and getattr(sess, "standing_kept", None) == state:
        return
    if not sess.shell_up.is_set():                          # (it starts again: then)
        return
    sess.standing_kept = state
    await sess.send(P.SHELL_MSG, data={"reminders": for_badge(st.items, cfg, now), **({"took": took} if took else {})})


def on_shell(sess):
    """The shell started again: it gets its times again (on the next tick)."""
    sess.standing_kept = None


async def on_rang(ctx, sess, data):
    """The badge tells what it rang by itself ([{id, at}]; none: also told, once connected): those times
    are done here too, and it may forget them."""
    sess.standing_told = True
    st, took = store(ctx), []
    for e in data if isinstance(data, list) else []:
        if not isinstance(e, dict) or not all(type(e.get(k)) is int for k in ("id", "at")):
            continue
        took.append(f"{e['id']}@{e['at']}")
        it = next((x for x in st.items if x["id"] == e["id"]), None)
        log.info("standing #%d: the badge rang it itself (%s)", e["id"],
                 time.strftime("%H:%M", time.localtime(e["at"])))
        events.publish(ctx, "standing", {"id": e["id"], "why": "the badge rang it itself, showing its words"})
        if it is None or not it.get("due") or int(it["due"]) > e["at"]:
            continue
        it["runs"], it["last"] = it.get("runs", 0) + 1, _now()
        it["due"] = next_due(it["trigger"], max(it["due"], e["at"]))
        if it["due"] is None:
            st.items.remove(it)
    if took:
        st.save()
        await keep_on_badge(ctx, sess, took)


async def _ring(sess, it, due):
    """Jarvis could not say it (the model or the voice is out of reach): the badge rings its words."""
    words = shown_words({**it, "due": due})
    if words:
        log.warning("standing #%d could not be said: the badge rings it", it["id"])
        await sess.send(P.SHELL_MSG, data={"ring": {
            "words": words, "time": time.strftime("%H:%M", time.localtime(due)), "alarm": bool(it.get("alarm"))}})


def _ring_if_unsaid(ctx, sess, it, due):
    """Watch the turn that says a timed instruction: when it ends in an error with nothing heard, ring."""
    turn = sess.turn_task
    if turn is None:
        return

    async def watch():
        await asyncio.wait({turn})
        if turn.cancelled():                                 # (the wearer spoke over it: they are there)
            return
        if turn.exception() is not None:
            log.warning("standing #%d: %s", it["id"], turn.exception())
            unsaid = True
        else:
            m = turn.result()
            unsaid = isinstance(m, dict) and "error" in m and "first_audio_ms" not in m
        if unsaid and not sess.ws.closed:
            await _ring(sess, it, due)
    task = asyncio.create_task(watch())
    ctx.setdefault("standing_tasks", set()).add(task)
    task.add_done_callback(ctx["standing_tasks"].discard)


def _badge_first(ctx, it, now):
    """Whether a due instruction is the badge's for now: an alarm it is to ring, or one it may have rung
    before this connection and has not told yet."""
    sess = badge(ctx)
    if it.get("alarm"):
        return now - it["due"] < ALARM_WAIT or sess is None or now - sess.connected_at < RANG_WAIT
    return (sess is not None and bool(shown_words(it)) and it["due"] <= sess.connected_at
            and not getattr(sess, "standing_told", False) and now - sess.connected_at < RANG_WAIT)


def _hour_ok(ctx):
    runs = ctx.setdefault("standing_runs", collections.deque())
    now = _now()
    while runs and now - runs[0] > 3600:
        runs.popleft()
    return len(runs) < PER_HOUR


async def _run(ctx, it, why):
    """Start the turn for `it`. True when it started, or when it watches an app and has nothing to do
    (its if does not hold, or the app cannot be read: logged, and it waits for its next time)."""
    sess = badge(ctx)
    if sess is None or _busy(sess) or not _hour_ok(ctx):
        return False
    from .gateway import start_turn
    text = it["text"]
    if it.get("app"):
        from .badge import Badge
        from .scripts import opening
        state, said = await opening.state_by_title(Badge(ctx, sess), it["app"])
        if state is None:
            log.info("standing #%d: %s unreadable: %s", it["id"], it["app"], said.get("error") or said.get("say"))
            return True
        text = watched(it, state)
        if text is None:
            log.info("standing #%d (%s): %s does not hold: nothing to do", it["id"], why, it.get("if"))
            it["last"] = _now()
            return True
    ctx["standing_runs"].append(_now())
    it["runs"] = it.get("runs", 0) + 1
    it["last"] = _now()
    log.info("standing #%d (%s): %s", it["id"], why, it["text"][:80])
    ctx.setdefault("standing_events", collections.deque(maxlen=50)).appendleft(
        {"id": it["id"], "why": why, "t": time.strftime("%H:%M:%S"), "session": sess.id})
    events.publish(ctx, "standing", {"id": it["id"], "why": why})
    if it.get("say"):                                    # only words to say: say them, at once
        from .scripts import speak
        await sess.cancel_turn()
        sess.turn_task = asyncio.create_task(speak(sess, ctx, text))
    else:
        await start_turn(sess, ctx, text=(OWN_PREFIX if it.get("own") else PREFIX) + text, origin="standing")
    if why == "time" and it.get("due"):
        _ring_if_unsaid(ctx, sess, it, it["due"])
    return True


async def tick(ctx):
    """Run what is due. Called every TICK seconds by the loop (and directly by tests)."""
    st, cfg, now = store(ctx), ctx["cfg"].get("standing") or {}, _now()
    changed = False
    for it in list(st.items):
        due = it.get("due")
        if not due or due > now:
            continue
        if now - due > GRACE:                               # waited too long: skip this one
            log.info("standing #%d skipped: due %s, %s", it["id"], time.strftime("%H:%M", time.localtime(due)),
                     "left to the badge, which was away" if shown_words(it) else "the badge was not free")
            it["due"] = next_due(it["trigger"], now)
        elif _badge_first(ctx, it, now) or (_quiet(cfg, now) and not it.get("alarm")) or not await _run(ctx, it, "time"):
            continue                                        # try again next tick
        else:
            it["due"] = next_due(it["trigger"], now)
        if it["due"] is None and "on" not in it["trigger"]:
            st.items.remove(it)                             # a one-shot, done
        changed = True
    if changed:
        st.save()
    sess = badge(ctx)
    if sess is not None:
        await keep_on_badge(ctx, sess)


def _on_event(ctx, ev):
    """The event stream's subscriber (events.py): run the instructions waiting for this event."""
    name = ev["name"]
    if name not in EVENTS and not BADGE_EVENT.match(name):
        return                                              # (offline, standing runs: never triggers)
    if "standing" not in ctx and not Path(ctx["cfg"]["server"].get("standing_file") or "standing.json").exists():
        return
    st = store(ctx)
    for it in st.items:
        if it["trigger"].get("on") != name:
            continue
        gap = EVENT_GAP.get(name, DEFAULT_GAP)
        if it.get("last") and _now() - it["last"] < gap:
            continue
        task = asyncio.create_task(_event_run(ctx, it, name))
        ctx.setdefault("standing_tasks", set()).add(task)
        task.add_done_callback(ctx["standing_tasks"].discard)


async def _event_run(ctx, it, name):
    # The event may come just before the turn that caused it ends: wait up to 20 s for the badge to
    # be free.
    for _ in range(40):
        if it not in store(ctx).items:
            return
        if await _run(ctx, it, name):
            store(ctx).save()
            return
        await asyncio.sleep(0.5)


events.subscribe(_on_event)


async def loop(ctx):
    while True:
        try:
            for space in list(ctx["workspaces"].values()) if "workspaces" in ctx else [ctx]:
                await tick(space)
                from . import home, inbox, notice
                await inbox.tick(space)
                await home.tick(space, badge(space))
                await notice.tick(space, badge(space))
        except Exception:                                   # noqa: BLE001  (never let the loop die)
            log.exception("standing instructions: tick failed")
        await asyncio.sleep(TICK)


def setup(app, ctx_key):
    async def start(app):
        ctx = app[ctx_key]
        if "workspaces" not in ctx:
            store(ctx)
        ctx["standing_loop"] = asyncio.create_task(loop(ctx))

    async def stop(app):
        t = app[ctx_key].get("standing_loop")
        if t:
            t.cancel()

    async def api_standing(request):
        ctx = request["badge_ctx"]
        return web.json_response({"instructions": [dict(_view(it), runs=it.get("runs", 0))
                                                   for it in store(ctx).items],
                                  "recent": list(ctx.get("standing_events") or [])})

    app.on_startup.append(start)
    app.on_cleanup.append(stop)
    app.router.add_get("/api/standing", api_standing)
