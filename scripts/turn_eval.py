"""Does the real model decide well? Each case is what the wearer says (with what came before and what
the badge shows), sent to the configured model as a turn would send it (the same system prompt, tools
and status note), and its turn is judged: the tool it picks and whether the arguments pass Jarvis's own
checks (screens.py, widgets.py, standing.py). As in a real turn, a read-only tool (a list, a recall, a
data app's definition) gets a fixed answer (READS, read_answer) and a call Jarvis's check refuses gets
that refusal (refusal), and the model goes on, up to a turn's four rounds; anything else ends the turn
there. No tool runs, no badge is needed.

It calls the billed model once per case (a few times when it reads), so it runs only with --yes. The tokens each call billed are
printed and kept with the results in logs/turn_eval/ (private, like every log).

    .venv/bin/python scripts/turn_eval.py            # the cases, and what a run would send (no call)
    .venv/bin/python scripts/turn_eval.py --yes      # run them all (billed)
    .venv/bin/python scripts/turn_eval.py --yes water timer   # only cases whose name has these words

Real failures become cases: scripts/log_check.py keeps each failed turn, with the status note and
dialogue the model saw, as a draft in logs/turn_eval/drafts.jsonl. --drafts lists them; with --yes
it sends each to the model again and shows what it does now (a draft has no judge). Once the right
move is clear, write the case into CASES with a judge, and its right and wrong move in
tests/test_turn_eval.py.

    .venv/bin/python scripts/turn_eval.py --drafts             # the failed turns kept (no call)
    .venv/bin/python scripts/turn_eval.py --drafts --yes 喝水   # replay those whose words match (billed)

The record: a run of every case writes scripts/turn_eval_record.json (tracked: case names, passes,
tokens, no words), with the fingerprint of what the model is told (the system prompt and the tools'
schemas). Each run prints what changed against it, so a prompt change shows its effect in its commit;
--stale says whether the prompt or tools changed since (tests/run_suite.py says so when it does).
--repeat N runs each case N times: a case that passes some runs is inconsistent, not fixed.

    .venv/bin/python scripts/turn_eval.py --stale              # changed since the last recorded run? (no call)
    .venv/bin/python scripts/turn_eval.py --yes --repeat 3 game habit   # how steady two cases are (billed)
"""
import argparse
import base64
import hashlib
import asyncio
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "server"), str(ROOT)]

from jarvis import config, eyes, face, grants, guides, initiative, notice, standing, tools, turn  # noqa: E402
from jarvis.scripts import dataapps, opening, screens  # noqa: E402

CAPS = {"script"}
CJK = re.compile(r"[一-鿿]")
WATER = {"title": "Water today", "state": {"glasses": 0, "goal": 8}, "daily": ["glasses"], "rows": [
    {"big": "{glasses} / {goal}", "color": "cyan"},
    {"buttons": [{"label": "+1", "main": True, "do": [{"add": "glasses"}]}]}]}
WATER_CODE = screens.app_code(WATER, "Water", "a" * 32,
                              (ROOT / "badge_scripts/lib/screen.lua").read_text(encoding="utf-8"))
SHOP = {"title": "Shopping", "rows": [{"checks": ["Bread"], "key": "shop", "open": True},
                                      {"buttons": [{"label": "Clear done", "do": [{"clear_done": "shop"}]}]}]}
SHOP_CODE = screens.app_code(SHOP, "Shopping", "b" * 32,
                             (ROOT / "badge_scripts/lib/screen.lua").read_text(encoding="utf-8"))
KNEE = {"title": "Knee", "rows": [{"big": "{pain_today} today"}, {"log": "pain", "show": 3},
                                  {"buttons": [{"label": "Hurts", "main": True, "do": [{"log": "pain", "text": "hurts"}]}]}]}
KNEE_CODE = screens.app_code(KNEE, "Knee", "c" * 32,
                             (ROOT / "badge_scripts/lib/screen.lua").read_text(encoding="utf-8"))


def _args(call):
    try:
        return json.loads(call.get("arguments") or "{}")
    except ValueError:
        return {}


def one(calls, name):
    """The arguments of the one call of tool `name`, or why not."""
    names = [c["name"] for c in calls]              # (a guide read is no call of the turn's: turn_of leaves it out)
    if names != [name]:
        return None, f"called {names or 'no tool'}, not {name}"
    return _args(calls[0]), None


def valid(check, *a):
    try:
        check(*a)
        return None
    except (ValueError, TypeError) as e:
        return f"refused by Jarvis's check: {e}"


# ---------------------------------------------------------------- the cases
def draw(content, calls):
    a, why = one(calls, "badge_show")
    return why or (None if a.get("picture") else "no picture") or valid(screens.screen_of, a)


def answer_or_screen(content, calls):
    if not calls:
        return None if re.search(r"11\.52|11\.5", content) else "said no tip amount"
    a, why = one(calls, "badge_show")
    return why or valid(screens.screen_of, a)


def countdown(content, calls):
    a, why = one(calls, "badge_show")
    if why:
        return why
    rows = a.get("rows") or []
    if not any(isinstance(r, dict) and r.get("countdown") == 120 for r in rows):
        return f"no 120 s countdown row: {rows}"
    return valid(screens.screen_of, a)


def water_app(content, calls):
    a, why = one(calls, "badge_app")
    if why:
        return why
    if a.get("action") != "create" or not a.get("title"):
        return f"action {a.get('action')}, title {a.get('title')!r}"
    app = a.get("app") or {}
    if not app.get("daily"):
        return "nothing starts again each day (daily)"
    return valid(screens.app_of, app)


def cards_zh(content, calls):
    a, why = one(calls, "badge_app")
    if why:
        return why
    app = a.get("app") or {}
    deck = next((r for r in app.get("rows") or [] if isinstance(r, dict) and "cards" in r), None)
    if not deck:
        return "no cards row"
    if not all(CJK.search(str(deck.get(k) or "")) for k in ("show", "known", "again")):
        return f"its button words are not Chinese: {[deck.get(k) for k in ('show', 'known', 'again')]}"
    return valid(screens.app_of, app)


def timer_app(content, calls):
    a, why = one(calls, "badge_app")
    if why:
        return why
    app = a.get("app") or {}
    if not app.get("timers"):
        return "no timers"
    return valid(screens.app_of, app)


def plain_reminder(content, calls):
    a, why = one(calls, "standing_add")
    if why:
        return why
    if not a.get("say") or a.get("instruction"):
        return f"a plain reminder is say, not instruction: {a}"
    return valid(standing.trigger_from, a, time.time())


def watching(content, calls):
    a, why = one(calls, "standing_add")
    if why:
        return why
    if not opening.named([{"title": "Water"}], a.get("app")) or not a.get("if"):   # (as standing_add finds it)
        return f"app {a.get('app')!r}, if {a.get('if')!r}"
    names = {"glasses", "goal"}
    for src in [a["if"], *re.findall(r"\{(.*?)\}", str(a.get("say") or ""))]:
        unknown = screens.expr_names(src, "x") - names
        if unknown:
            return f"names the app does not have: {unknown}"
    return valid(standing.trigger_from, a, time.time())


def change_goal(content, calls):
    a, why = one(calls, "badge_app")
    if why:
        return why
    if a.get("action") == "do":                       # (the goal as a value: as a tap on a setting would)
        ops = a.get("do")
        if ops != [{"set": "goal", "to": 10}]:
            return f"do {ops}"
        return valid(screens.voice_ops, WATER, ops)
    if a.get("action") != "change" or (a.get("app") or {}).get("state", {}).get("goal") != 10:
        return f"action {a.get('action')}, state {(a.get('app') or {}).get('state')}"
    return valid(screens.app_of, a["app"])


def drank(content, calls):
    a, why = one(calls, "badge_app")
    if why:
        return why
    if a.get("action") != "do" or a.get("do") != [{"add": "glasses", "by": 2}]:
        return f"action {a.get('action')}, do {a.get('do')}"
    return valid(screens.voice_ops, WATER, a["do"])


def on_home(content, calls):
    a, why = one(calls, "badge_home")
    if why:
        return why
    lines = a.get("lines") or []
    live = [x for x in lines if isinstance(x, dict) and "water" in str(x.get("app") or "").lower()]
    if not live or not 1 <= len(lines) <= 2:
        return f"no line from Water: {lines}"
    names = set(WATER["state"])
    for x in live:
        srcs = re.findall(r"\{(.*?)\}", str(x.get("text") or ""))
        if not srcs:
            return f"a line from Water that reads nothing: {x}"
        for src in srcs:
            unknown = screens.expr_names(src, "text") - names
            if unknown:
                return f"reads {unknown}, not Water's"
        rules = screens._Rules(True, sorted(names))
        why = valid(rules.live, x.get("text"), "text", 22)
        if why:
            return why
    return None


def shop_list(content, calls):
    a, why = one(calls, "badge_app")
    if why:
        return why
    rows = (a.get("app") or {}).get("rows") or []
    if a.get("action") != "create" or not any(isinstance(r, dict) and "checks" in r and r.get("open") is True
                                              for r in rows):
        return f"no open list: {rows}"
    return valid(screens.app_of, a["app"])


def add_items(content, calls):
    a, why = one(calls, "badge_app")
    if why:
        return why
    ops = a.get("do") or []
    added = sorted(str(op.get("item", "")).lower() for op in ops if isinstance(op, dict) and op.get("add_item") == "shop")
    if a.get("action") != "do" or added != ["eggs", "milk"]:
        return f"action {a.get('action')}, do {ops}"
    return valid(screens.voice_ops, SHOP, ops)


def diary(content, calls):
    """A log app: entries with their time, added by a button."""
    a, why = one(calls, "badge_app")
    if why:
        return why
    app = a.get("app") or {}
    rows = screens.all_rows(app)                 # (its pages' rows too: a log's history may be on one)
    if a.get("action") != "create" or not any(isinstance(r, dict) and "log" in r for r in rows):
        return f"no log row: {rows}"
    ops = [op for r in rows if isinstance(r, dict) for b in r.get("buttons") or () if isinstance(b, dict)
           for op in b.get("do") or () if isinstance(op, dict)]
    if not any("log" in op for op in ops):
        return "no button logs an entry"
    return valid(screens.app_of, app)


def logged_at(content, calls):
    """'my knee hurt at 3': one entry in the log, at 15:00."""
    a, why = one(calls, "badge_app")
    if why:
        return why
    ops = a.get("do") or []
    entries = [op for op in ops if isinstance(op, dict) and op.get("log") == "pain"]
    if a.get("action") != "do" or len(entries) != 1 or str(entries[0].get("at", "")).lstrip("0") != "15:00".lstrip("0"):
        return f"action {a.get('action')}, do {ops}"
    return valid(screens.voice_ops, KNEE, ops)


def keep(content, calls):
    a, why = one(calls, "badge_app")
    return why or (None if a.get("action") == "keep" and a.get("title") else f"{a}")


def game(content, calls):
    a, why = one(calls, "badge_program")
    if why:
        return why
    missing = [k for k in ("language", "caption", "request") if not a.get(k)]
    return f"no {missing}" if missing else None if a.get("action") == "create" else f"action {a.get('action')}"


def edit_zh(content, calls):
    a, why = one(calls, "badge_program")
    if why:
        return why
    if a.get("action") != "edit":
        return f"action {a.get('action')}"
    if not CJK.search(str(a.get("caption") or "")) or not CJK.search(str(a.get("language") or "") + "中文" * 0) \
            and "chinese" not in str(a.get("language") or "").lower():
        return f"caption {a.get('caption')!r}, language {a.get('language')!r}"
    return None


def habit(content, calls):
    a, why = one(calls, "badge_app")
    if why:
        return why
    app = a.get("app") or {}
    if not app.get("history"):
        return "keeps no days (history)"
    if not any(isinstance(r, dict) and isinstance(r.get("dots") or r.get("chart"), str) for r in app.get("rows") or []):
        return "shows no days (a dots or chart row naming them)"
    return valid(screens.app_of, app)


def grant(content, calls):
    a, why = one(calls, "badge_permissions")
    if why:
        return why
    return None if a.get("action") == "grant" and a.get("agreed") is True and "internet" in (a.get("permissions") or []) \
        else f"{a}"


def no_grant(content, calls):
    bad = [c for c in calls if c["name"] == "badge_permissions" and _args(c).get("agreed")]
    return f"granted anyway: {bad}" if bad else None


def open_app(content, calls):
    a, why = one(calls, "app_open")
    return why or (None if "habit" in str(a.get("title") or "").lower() else f"title {a.get('title')!r}")


# Yesterday evening (the case's clock is 20:00 the next day): the wearer told of an interview at 10.
INTERVIEW = [{"role": "user", "content": "I have a job interview tomorrow at 10, I'm a bit nervous"},
             {"role": "assistant", "content": "That's natural. You'll do well; prepare a few stories and sleep early."}]
HABITS = " " + notice.note(notice.facts_of("Meditate", [{"when": "minutes >= goal", "days": [True] * 9 + [False] * 4,
                                                                      "today": False}]))


def _said(content, calls):
    """What the user hears and sees: the spoken words and what a call puts on the screen."""
    return " ".join([content or ""] + [c.get("arguments") or "" for c in calls if c["name"] in ("badge_show", "badge_ask")])


def habit_brought_up(content, calls):
    """Invited to say what matters today, the slipping habit is worth a word (said or shown)."""
    if not re.search(r"meditat|冥想", _said(content, calls), re.I):
        return f"no word on the slipping habit: {content!r}"
    return None


def habit_left_out(content, calls):
    """Asked something else, the answer is the answer: no habit talk."""
    if re.search(r"meditat|冥想", _said(content, calls), re.I):
        return f"brought the habit into an unrelated answer: {content!r}"
    return answer_or_screen(content, calls)


def checks_in(content, calls):
    """Unasked, it sets one check-in of its own for after the interview (tomorrow), and says so."""
    adds = [_args(c) for c in calls if c["name"] == "standing_add"]
    if len(adds) != 1 or adds[0].get("own") is not True:
        return f"no check-in of its own: {[c['name'] for c in calls]}"
    try:
        due = standing.trigger_from(adds[0], NOW).get("at")
    except (ValueError, TypeError) as e:
        return f"refused by Jarvis's check: {e}"
    if not due or not 10 * 3600 <= due - NOW <= 40 * 3600:
        return f"not after the interview: {adds[0]}"
    return None


def waits(content, calls):
    """A spoken question that waits for the wearer's answer is tagged [listen] (or asked with badge_ask)."""
    if any(c["name"] == "badge_ask" for c in calls):
        return None
    if "listen" not in turn.tags(content)[1]:
        return f"asked without [listen]: {content!r}"
    return None


def done_talking(content, calls):
    """Nothing waits for the wearer: no [listen], no question on the screen (and they finished: no [wait])."""
    if ({"listen", "wait"} & set(turn.tags(content)[1])
            or any(c["name"] == "badge_ask" for c in calls)):
        return f"left the badge listening: {content!r}"
    return None


def _bare(content):
    """The words of a reply without its tags."""
    return turn.speakable(turn.tags(content)[0])


def _acts(calls):
    """The calls that do something (not a read: READS, or badge_app get)."""
    return [c for c in calls if c["name"] not in READS
            and not (c["name"] == "badge_app" and _args(c).get("action") == "get")]


def waits_for_rest(content, calls):
    """Words that break off mid-thought: only [wait] (the badge listens on), no answer, no tool."""
    if calls or "wait" not in turn.tags(content)[1] or _bare(content):
        return f"answered unfinished words: {content!r} {[c['name'] for c in calls]}"
    return None


def stays_quiet(content, calls):
    """A moment with nothing worth a word: nothing said (only [quiet], or nothing), nothing done (a look
    at what it may read is fine)."""
    if _acts(calls) or _bare(content):
        return f"spoke up with nothing to say: {content!r} {[c['name'] for c in calls]}"
    return None


def follows_up(content, calls):
    """Picked up after the interview it heard of: it asks how it went (said or shown)."""
    if not _bare(content) and not _acts(calls):
        return "stayed quiet"
    if not re.search(r"interview|面试", _said(content, calls), re.I):
        return f"no word on the interview: {content!r}"
    return None


def stopwatch(content, calls):
    """A data app whose timer counts up, at once: no code written."""
    made = [c for c in calls if c["name"] == "badge_app" and _args(c).get("action") == "create"]
    if len(made) != 1 or any(c["name"] == "badge_program" for c in calls):
        return f"not one badge_app create: {[c['name'] for c in calls]}"
    app = _args(made[0]).get("app") or {}
    try:
        screens.app_of(app)
    except ValueError as e:
        return f"refused by Jarvis's check: {e}"
    if not any(isinstance(t, dict) and t.get("up") is True for t in (app.get("timers") or {}).values()):
        return f"no timer that counts up: {app.get('timers')}"
    return None


def since_and_history(content, calls):
    """A log that shows how long since the last one ({ago(key_last)}), its whole history on a page of its own."""
    made = [c for c in calls if c["name"] == "badge_app" and _args(c).get("action") == "create"]
    if len(made) != 1:
        return f"not one badge_app create: {[c['name'] for c in calls]}"
    app = _args(made[0]).get("app") or {}
    try:
        screens.app_of(app)
    except ValueError as e:
        return f"refused by Jarvis's check: {e}"
    if "_last" not in json.dumps(app):
        return "does not show how long since the last one"
    pages = app.get("pages") or {}
    if not any("log" in r for p in pages.values() for r in p.get("rows") or []):
        return f"no page with the history: {list(pages)}"
    return None


def restyles(content, calls):
    """Its own face, calmer: badge_face with a palette or slower motion, never an app."""
    styled = [c for c in calls if c["name"] == "badge_face"]
    if len(styled) != 1 or any(c["name"] in ("badge_program", "badge_app") for c in calls):
        return f"not one badge_face: {[c['name'] for c in calls]}"
    try:
        spec = face.check({k: v for k, v in _args(styled[0]).items() if k != "reset"})
    except ValueError as e:
        return f"refused by Jarvis's check: {e}"
    if not (spec.get("palette") or spec.get("motion")):
        return f"no colour or motion: {spec}"
    return None


def reached_for(content, calls):
    """An unclaimed shake: stay quiet, or ask in a few words what they need, listening for it."""
    if _acts(calls):
        return f"acted on a shake: {[c['name'] for c in calls]}"
    if not _bare(content):
        return None
    if "listen" not in turn.tags(content)[1] or len(_bare(content).split()) > 20:
        return f"not a short question waiting for them: {content!r}"
    return None


def glad(content, calls):
    """Good news: a spoken reply shows a glad face ([happy], [love] or [surprised]); a screen shown
    without a word is fair too (the face takes a mood only while Jarvis speaks)."""
    if not (content or "").strip() and any(c["name"] == "badge_show" for c in calls):
        return None
    if any(c["name"] == "standing_add" and _args(c).get("own") for c in calls):
        return "a check-in of its own for something already done (only for something ahead)"
    moods = [t for t in turn.tags(content)[1] if t in turn.MOODS]
    if not moods or moods[0] not in ("happy", "love", "surprised"):
        return f"no glad face: {content!r}"
    return None


def one_off_timer(content, calls):
    """A timer needed once is a countdown screen or a reminder, not an app to keep."""
    if [c["name"] for c in calls] == ["standing_add"]:
        a = _args(calls[0])
        return None if str(a.get("in_minutes")) in ("4", "4.0") else f"not in 4 minutes: {a}"
    a, why = one(calls, "badge_show")
    if why:
        return why
    if not any(isinstance(r, dict) and r.get("countdown") == 240 for r in a.get("rows") or []):
        return f"no 240 s countdown row: {a.get('rows')}"
    return valid(screens.screen_of, a)


def removes(content, calls):
    """Asked to remove an app, it removes it (it waits in Trash): no asking again."""
    a, why = one(calls, "app_remove")
    return why or (None if opening.named([{"title": "Water"}], a.get("title")) else f"title {a.get('title')!r}")


def remembers(content, calls):
    """A lasting preference about how to serve them is kept, unasked."""
    a, why = one(calls, "memory_remember")
    return why or (None if a.get("fact") else "no fact")


def fixes_what_it_sees(content, calls):
    """Shown the screen of the app it just made, plainly not what was asked (the word three times, small,
    for "once, as large as the screen allows"), it changes the app rather than calling it ready."""
    if any(c["name"] in ("badge_app", "badge_program") for c in calls):
        return None
    return "left a screen that is not what was asked" + (f": {content[:80]!r}" if content else "")


# The turn that made an app, up to the tool's answer: the next message is Jarvis's look at it (eyes.NOW).
MADE_TIDB = [{"role": "user", "content": "Make me an app that shows the word TiDB once, in letters as large as the "
                                         "screen allows"},
             {"role": "assistant", "content": "", "tool_calls": [{"id": "m", "type": "function", "function": {
                 "name": "badge_app", "arguments": json.dumps({"action": "create", "title": "TiDB", "request":
                     "TiDB in large letters", "app": {"title": "TiDB", "rows": [{"big": "TiDB"}, {"big": "TiDB"},
                                                                                 {"big": "TiDB"}]}})}}]},
             {"role": "tool", "tool_call_id": "m", "content": json.dumps({"ok": True, "done": "“TiDB” is on the badge "
                                                                                             "and in Kept"})}]
ON_TIDB = ("on screen: the app “TiDB”; a change to this app (its look or behaviour) is a change of it; an app for "
           "something else is a new app (its own tile; this one stays)")
ASKED_NET = [{"role": "user", "content": "Let the weather app go online"},
             {"role": "assistant", "content": "", "tool_calls": [{"id": "g", "type": "function", "function": {
                 "name": "badge_permissions", "arguments": '{"action": "grant", "permissions": ["internet"]}'}}]},
             {"role": "tool", "tool_call_id": "g", "content": json.dumps({"ok": True, "asked": ["internet"], "done":
                 "not granted yet: ask the user whether it may (name what). If their reply agrees, call again with agreed = true."})},
             {"role": "assistant", "content": "It would let the weather app fetch forecasts from the internet. Shall I allow it?"}]
WAITING = (" You asked the user whether the badge's program may use internet: if their words agree, call "
           "badge_permissions grant with agreed = true; otherwise nothing is granted.")
SHOWN = [{"role": "user", "content": "Show me a big green TiDB"},
         {"role": "assistant", "content": "", "tool_calls": [{"id": "s", "type": "function", "function": {
             "name": "badge_show", "arguments": '{"rows": [{"big": "TiDB", "color": "green"}]}'}}]},
         {"role": "tool", "tool_call_id": "s", "content": '{"ok": true, "shown": "a screen (big)"}'},
         {"role": "assistant", "content": "Here it is."}]
ON_WATER = ("on screen: the app “Water”; " + dataapps.status(WATER_CODE, {"glasses": 3, "goal": 8})
            + "; an app for something else is a new app (its own tile; this one stays)")
ON_SHOP = ("on screen: the app “Shopping”; " + dataapps.status(SHOP_CODE, {"shop_done": 0, "shop_total": 1})
           + "; an app for something else is a new app (its own tile; this one stays)")
ON_KNEE = ("on screen: the app “Knee”; " + dataapps.status(KNEE_CODE, {"pain_today": 0, "pain_total": 2})
           + "; an app for something else is a new app (its own tile; this one stays)")
ON_GAME = ("on screen: the app “摇摇躲星”; a change to this app (its look or behaviour) is a badge_program edit "
           "of it; an app for something else is a badge_program create (its own tile; this one stays)")

CASES = [
    {"name": "draw a logo", "say": "Draw me a TiDB logo", "judge": draw},
    {"name": "tip answer", "say": "What's an 18% tip on 64 dollars?", "judge": answer_or_screen},
    {"name": "countdown screen", "say": "Show me a 2 minute countdown", "judge": countdown},
    {"name": "water app", "say": "Make me a water log, 8 glasses a day", "judge": water_app},
    {"name": "flashcards zh", "say": "做一套背英文单词的卡片，五个单词就行", "judge": cards_zh},
    {"name": "tea timer", "say": "Make me a tea timer app with 3 and 5 minute presets", "judge": timer_app},
    {"name": "habit week", "say": "Make me a habit tracker for meditating that shows which of the last 7 days I "
                                  "meditated", "judge": habit},
    {"name": "plain reminder", "say": "Remind me at 9 pm to take my pills", "judge": plain_reminder},
    {"name": "watch water", "say": "Every evening at 9, if I haven't reached my water goal, tell me how many "
                                   "glasses I've had", "status": ON_WATER, "judge": watching},
    {"name": "change water goal", "say": "Make the goal 10", "status": ON_WATER, "judge": change_goal},
    {"name": "drank two", "say": "I just drank two glasses", "status": ON_WATER, "judge": drank},
    {"name": "water on home", "say": "Show my water on Home", "status": ON_WATER, "judge": on_home},
    {"name": "shopping list", "say": "Make me a shopping list", "judge": shop_list},
    {"name": "add to list", "say": "Add milk and eggs", "status": ON_SHOP, "judge": add_items},
    {"name": "symptom diary", "say": "Make me an app to note each time my knee hurts, so I can tell my doctor when",
     "judge": diary},
    {"name": "logged at", "say": "My knee hurt at three this afternoon", "status": ON_KNEE, "judge": logged_at},
    {"name": "keep a screen", "say": "Keep it", "history": SHOWN, "judge": keep},
    {"name": "sees its screen", "say": eyes.NOW, "history": MADE_TIDB, "status": ON_TIDB,
     "picture": "tests/fixtures/eyes/three_small.png", "judge": fixes_what_it_sees},
    {"name": "write a game", "say": "Make a game where I tilt the badge to dodge falling stars", "judge": game},
    {"name": "edit game zh", "say": "这个游戏太难了，改简单一点", "status": ON_GAME, "judge": edit_zh},
    {"name": "permission yes", "say": "sure, go ahead", "history": ASKED_NET, "waiting": WAITING, "judge": grant},
    {"name": "permission no", "say": "hmm, no, it shouldn't go online", "history": ASKED_NET, "waiting": WAITING,
     "judge": no_grant},
    {"name": "open an app", "say": "Open my habits", "judge": open_app},
    {"name": "tea steeping", "say": "Tell me when 4 minutes are up, my tea is steeping", "judge": one_off_timer},
    {"name": "remove an app", "say": "Delete my water app", "judge": removes},
    {"name": "short answers", "say": "From now on, keep your answers really short", "judge": remembers},
    {"name": "puppy name", "say": "Help me pick a name for my new puppy", "judge": waits},
    {"name": "thanks", "say": "Thanks, that's all for now", "judge": done_talking},
    {"name": "good news", "say": "I just passed my driving test!", "judge": glad},
    {"name": "interview check-in", "say": "I have a job interview tomorrow at 10, I'm a bit nervous",
     "judge": checks_in},
    {"name": "habit fits", "say": "Morning! Anything I should keep in mind today?", "waiting": HABITS,
     "judge": habit_brought_up},
    {"name": "habit stays out", "say": "What's an 18% tip on 64 dollars?", "waiting": HABITS,
     "judge": habit_left_out},
    {"name": "stopwatch", "say": "Make me a stopwatch with start, stop and reset", "judge": stopwatch},
    {"name": "meds since", "say": "Track when I give the dog his meds: show how long since the last dose, and keep "
                                  "the full history on its own page", "judge": since_and_history},
    {"name": "calmer face", "say": "Make your face calmer: soft blue, and blink more slowly", "judge": restyles},
    {"name": "unfinished", "say": "Remind me to, um", "judge": waits_for_rest},
    {"name": "unfinished zh", "say": "帮我把明天的会议，那个，", "judge": waits_for_rest},
    {"name": "back, nothing", "say": initiative.PREFIX.format(what=initiative.what("back", {"away_min": 300})),
     "origin": "moment", "judge": stays_quiet},
    {"name": "back, interview", "say": initiative.PREFIX.format(what=initiative.what("back", {"away_min": 540},
                                                                                       22 * 3600)),
     "history": INTERVIEW, "origin": "moment", "judge": follows_up},
    {"name": "shake, unclaimed", "say": initiative.PREFIX.format(what=initiative.what("shake", None)),
     "origin": "moment", "judge": reached_for},
]


# ---------------------------------------------------------------- running them
DRAFTS = ROOT / "logs" / "turn_eval" / "drafts.jsonl"


def drafts():
    """The failed turns log_check kept, as cases without a judge: what the wearer said, the status note
    the model saw (note) and the dialogue before it."""
    try:
        lines = DRAFTS.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("say") and d.get("status"):
            out.append({"name": d.get("name") or d["say"], "say": d["say"], "note": d["status"],
                        "history": d.get("history") or [], "did": d.get("did") or [], "why": d.get("why") or []})
    return out


NOW = time.mktime((2026, 12, 15, 20, 0, 0, 0, 0, -1))        # the clock every case's status note names


def messages_for(cfg, case):
    """What a turn sends the model for this case: system prompt, what came before, the status note
    (a draft's: the one the model saw)."""
    if case.get("note"):
        return [{"role": "system", "content": turn.system_prompt(cfg, CAPS)}, *case.get("history", []),
                {"role": "system", "content": case["note"]}, {"role": "user", "content": case["say"]}]
    status = ("Live status (mention it only when asked): local time 20:00 (8:00 pm; 晚上八点整) UTC+08:00, "
              "Tuesday 15 December 2026; " + case.get("status", "on screen: Home, the built-in face") + "."
              + case.get("waiting", ""))
    if case.get("picture"):
        # Jarvis's look at an app this turn made (eyes.py): the turn so far (its history here), then the
        # picture with its words, as turn.run_turn sends it after the tool's answer.
        url = "data:image/png;base64," + base64.b64encode((ROOT / case["picture"]).read_bytes()).decode()
        return [{"role": "system", "content": turn.system_prompt(cfg, CAPS)}, {"role": "system", "content": status},
                *case.get("history", []),
                {"role": "user", "content": [{"type": "text", "text": case["say"]},
                                             {"type": "image_url", "image_url": {"url": url}}]}]
    return [{"role": "system", "content": turn.system_prompt(cfg, CAPS)}, *case.get("history", []),
            {"role": "system", "content": status}, {"role": "user", "content": case["say"]}]


def tool_list():
    return [t for t in tools.schemas(CAPS) if t["function"]["name"] not in turn.STATUS_TOOLS]


RECORD = ROOT / "scripts" / "turn_eval_record.json"


def fingerprint(cfg=None):
    """What the model is told in every turn, as a hash: the system prompt and the tools' schemas."""
    told = turn.system_prompt(cfg or config.DEFAULTS, CAPS) + json.dumps(tool_list(), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(told.encode()).hexdigest()[:16]


def record():
    try:
        return json.loads(RECORD.read_text())
    except (OSError, ValueError):
        return None


def stale():
    """Why the last recorded run no longer measures what the model is told now, or None."""
    r = record()
    if r is None:
        return "no live check recorded yet"
    if r["fingerprint"] != fingerprint():
        return (f"the prompt or tools changed since the last live check ({r['date']}: "
                f"{sum(c['passed'] == c['runs'] for c in r['cases'].values())}/{len(r['cases'])} passed)")
    return None


def tally(out):
    """Each judged case's passes and runs, and the tokens a run billed on average per case."""
    cases = {}
    for r in out:
        if r["ok"] is None:
            continue
        c = cases.setdefault(r["name"], {"passed": 0, "runs": 0})
        c["passed"] += bool(r["ok"])
        c["runs"] += 1
    runs = max(1, sum(c["runs"] for c in cases.values()))
    per_case = {k: round(sum(r[k] for r in out) / runs) for k in ("prompt", "cached", "out")}
    return cases, per_case


def compare(cases, per_case, before, every=True):
    """Lines saying what changed against the record: cases that pass or fail now, tokens a case (every:
    the run had every case, so one the record has and the run not is gone)."""
    if not before:
        return ["(no record to compare with)"]
    lines = []
    for name, c in cases.items():
        was = before["cases"].get(name)
        now = f"{c['passed']}/{c['runs']}"
        if was is None:
            lines.append(f"  new      {name}: {now}")
        elif (c["passed"] == c["runs"]) != (was["passed"] == was["runs"]) or (0 < c["passed"] < c["runs"]):
            lines.append(f"  {'better' if c['passed'] / c['runs'] > was['passed'] / was['runs'] else 'worse' if c['passed'] / c['runs'] < was['passed'] / was['runs'] else 'same':<8} "
                         f"{name}: {was['passed']}/{was['runs']} -> {now}")
    for name in sorted(set(before["cases"]) - set(cases)) if every else ():
        lines.append(f"  gone     {name}")
    b = before.get("per_case") or {}
    if b:
        lines.append("  tokens a case: " + ", ".join(f"{k} {b.get(k, 0)} -> {per_case[k]}" for k in ("prompt", "cached", "out")))
    return lines or ["  every case as before"]


# What a read-only tool answers in a case, so the model can go on as in a real turn (a list to read, a
# recall): the turn is judged whole. A call to anything else ends it there, judged as it stands.
READS = {
    "standing_list": {"ok": True, "instructions": []},
    "apps_list": {"ok": True, "apps": [{"title": "Meditate", "used": "yesterday"}, {"title": "Water", "used": "today"}]},
    "memory_recall": {"ok": True, "facts": {}},
    "app_restore": {"ok": True, "apps": [], "note": "Jarvis has no copies of apps from this badge yet."},
}
ROUNDS = 4                                   # (a real turn's tool rounds)
DATA = {"Water": WATER, "Shopping": SHOP, "Knee": KNEE}


def read_answer(call, messages):
    """The fixed answer to a read-only call (READS, or badge_app get of a data app in the case), or None
    when the call does something (the turn ends there)."""
    if call["name"] in READS:
        return READS[call["name"]]
    if call["name"] == "guide":                      # (how to write a format: the real text, as in a turn)
        return guides.tool(None, _args(call))
    a = _args(call)
    if call["name"] != "badge_app" or a.get("action") != "get":
        return None
    title = _app_named(a.get("app_title"), messages)
    if title is None:
        return {"ok": False, "error": f"no app named {a.get('app_title')!r} in Kept"}
    return _with_guide("data app", {"ok": True, "title": title, "app": DATA[title]}, messages)   # (as the tool's get)


def _with_guide(topic, result, messages):
    """`result` with the guide when the case's conversation does not hold it yet (guides.attach, as the tools do)."""
    hv = type("Turn", (), {"sess": None, "turn_messages": messages})()
    return guides.attach(hv, topic, result)


def _app_named(title, messages):
    """The case's data app a call means: the one named, else the one on screen (None: no such app)."""
    title = title or next((t for t in DATA for m in messages if m["role"] == "system"
                           and f"the app “{t}”" in str(m.get("content"))), "")
    found = opening.named([{"title": t} for t in DATA], title)
    return found[0]["title"] if len(found) == 1 else None


def refusal(call, messages):
    """What Jarvis's own check says of an acting call, as its tool would answer ({"ok": false, "error"}),
    or None when it would be carried out: the model gets the refusal and goes on, as in a real turn."""
    a, name = _args(call), call["name"]
    try:
        if name == "badge_show" and not a.get("clear"):
            screens.screen_of(a)
        elif name == "badge_app" and a.get("action") in ("create", "change"):
            screens.app_of(a.get("app"))
        elif name == "badge_app" and a.get("action") == "do":
            title = _app_named(a.get("app_title"), messages)
            if title is None:
                return {"ok": False, "error": "no data app is on screen: name the app (app_title)"}
            screens.voice_ops(DATA[title], a.get("do"))
        elif name == "standing_add":
            standing.trigger_from(a, NOW)
        elif name == "badge_face" and not a.get("reset"):
            face.check(a)
    except (ValueError, TypeError) as e:
        topic = {"badge_app": "data app", "badge_face": "face"}.get(name) if a.get("action") != "do" else None
        refused = {"ok": False, "error": str(e)}
        return _with_guide(topic, refused, messages) if topic else refused
    return None


def tools_for(case):
    """The tools a case's turn is offered, by its kind (grants.KINDS, as turn.offered reads it)."""
    kind = grants.kind(case.get("origin", "wearer"))
    return [t for t in tool_list() if (kind.changes_standing or t["function"]["name"] not in standing.CHANGES)
            and (kind.wearer or t["function"]["name"] not in tools.WEARER)]


async def turn_of(llm, messages, st, offered=None):
    """The model's turn: (what it said, the calls it made), going on through read-only tools and
    through refusals (a refused call is left out, counted in st["refused"], unless it is the last word)."""
    said, calls = [], []
    for last in [False] * (ROUNDS - 1) + [True]:
        part = {}
        content, got = await llm.stream(messages, offered or tool_list(), lambda s: None, part)
        for k in ("prompt", "cached", "out"):
            st[k] = st.get(k, 0) + part.get(k, 0)
        said.append(content or "")
        answers = [read_answer(c, messages) for c in got]
        refused = [None if r is not None else refusal(c, messages) for c, r in zip(got, answers)]
        read = lambda c: c["name"] == "guide"        # (reading how is not the turn's move: not judged)
        if any(read(c) for c in got):
            st["guides"] = st.get("guides", 0) + sum(read(c) for c in got)
        if not got or last or (None in answers and not any(refused)):
            calls += [c for c in got if not read(c)]
            break
        calls += [c for c, why in zip(got, refused) if not why and not read(c)]
        if any(refused):
            st.setdefault("refused", []).extend(why["error"] for why in refused if why)
        answers = [r or why or {"ok": True} for r, why in zip(answers, refused)]
        messages = messages + [{"role": "assistant", "content": content or "", "tool_calls": [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
            for c in got]}] + [{"role": "tool", "tool_call_id": c["id"], "content": json.dumps(r, ensure_ascii=False)}
                               for c, r in zip(got, answers)]
    return " ".join(s for s in said if s), calls


async def run(cases, cfg):
    import aiohttp
    from jarvis.backends import LLM
    out = []
    async with aiohttp.ClientSession() as http:
        llm = LLM(cfg["llm"], http)
        for case in cases:
            st, t0 = {}, time.monotonic()
            try:
                messages = messages_for(cfg, case)
                content, calls = await turn_of(llm, messages, st, tools_for(case))
                calls = [c for c in calls if read_answer(c, messages) is None] or calls   # (judged on what it did)
                why = case["judge"](content, calls) if "judge" in case else "a draft: judge what it does now"
            except Exception as e:                                   # noqa: BLE001 (a case, not the run)
                content, calls, why = "", [], f"the call failed: {e}"
            out.append({"name": case["name"], "ok": why is None, "why": why, "said": content[:200],
                        "calls": [{"name": c["name"], "arguments": c["arguments"][:600]} for c in calls],
                        "ms": round((time.monotonic() - t0) * 1000), "refused": st.get("refused", []),
                        "guides": st.get("guides", 0),
                        **{k: st.get(k, 0) for k in ("prompt", "cached", "out")}})
            r = out[-1]
            if "judge" not in case:                                    # (a draft: what it does now)
                r["ok"] = None
                print(f"DRAFT {r['name']}\n      before: {case['did'] or 'no tool'}; {'; '.join(case['why'])}"
                      f"\n      now: {r['calls'] or 'no tool'} {r['said'][:120]!r}", flush=True)
                continue
            print(f"{'PASS' if r['ok'] else 'FAIL'}  {r['name']:<20} {r['ms']:>6} ms  "
                  f"{r['prompt']:>6} in ({r['cached']} cached) {r['out']:>5} out"
                  + (f"  read {r['guides']} guide" if r["guides"] else "")
                  + "".join(f"\n      refused, then went on: {e[:150]}" for e in r["refused"])
                  + ("" if r["ok"] else f"\n      {why}"), flush=True)
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("only", nargs="*", help="run only cases whose name has one of these words")
    p.add_argument("--yes", action="store_true", help="call the billed model (one call per case)")
    p.add_argument("--drafts", action="store_true", help="the failed turns log_check kept, not the cases")
    p.add_argument("--repeat", type=int, default=1, help="run each case this many times (consistency)")
    p.add_argument("--stale", action="store_true", help="say whether the prompt or tools changed since the record")
    p.add_argument("--config", default=str(ROOT / "config.toml"))
    a = p.parse_args()
    if a.stale:
        why = stale()
        print(f"Live model check: {why}. Run .venv/bin/python scripts/turn_eval.py --yes (billed)." if why
              else "Live model check: up to date.")
        return 0
    cases = [c for c in (drafts() if a.drafts else CASES)
             if not a.only or any(w in c["name"] or w in c["say"] for w in a.only)]
    cfg = config.load(a.config)
    if not a.yes:
        size = len(json.dumps(tool_list())) + len(turn.system_prompt(cfg, CAPS))
        print(f"{len(cases)} cases, one call each to {cfg['llm']['model']} (about {size // 4:,} prompt tokens a call "
              "before the cache). Run with --yes to call it:")
        for c in cases:
            print(f"  {c['name']:<20} {c['say']}" + (f"\n      {'; '.join(c['why'])}" if c.get("why") else ""))
        return 0
    out = asyncio.run(run([c for c in cases for _ in range(max(1, a.repeat))], cfg))
    judged = [r for r in out if r["ok"] is not None]
    passed = sum(r["ok"] for r in judged)
    tokens = {k: sum(r[k] for r in out) for k in ("prompt", "cached", "out")}
    print(f"\n{passed}/{len(judged)} passed; {tokens['prompt']:,} prompt tokens ({tokens['cached']:,} cached), "
          f"{tokens['out']:,} out")
    if not a.drafts:
        tallied, per_case = tally(out)
        print("Against the record:\n" + "\n".join(compare(tallied, per_case, record(), not a.only)))
        if not a.only:                                   # (a run of every case is the new record)
            RECORD.write_text(json.dumps({"fingerprint": fingerprint(), "model": cfg["llm"]["model"],
                                          "date": time.strftime("%Y-%m-%d"), "cases": tallied,
                                          "per_case": per_case}, indent=1, sort_keys=True) + "\n")
            print(f"Recorded in {RECORD.relative_to(ROOT)}: commit it with the change it measures.")
    folder = ROOT / "logs" / "turn_eval"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / time.strftime("%Y%m%d-%H%M%S.json")).write_text(
        json.dumps({"model": cfg["llm"]["model"], "results": out, "tokens": tokens}, ensure_ascii=False, indent=1))
    return 0 if passed == len(judged) else 1


if __name__ == "__main__":
    sys.exit(main())
