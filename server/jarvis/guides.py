"""Guides: how to write what a tool takes, read by the model when it decides to use that tool.

Every turn carries every tool's description, so a format only one tool needs, and only when it is used,
cost every turn its tokens: the data-app format was a quarter of all the tools' text, sent even to ask
the time. Such a format lives here. The tool's own description says what the tool is for and names its
guide; the model reads the guide (the `guide` tool, one step) before it first writes that format in a
conversation, and it then stays in the conversation's history. Code only keeps a mistake cheap: a call
the check refuses, or a read of an app to change, carries the guide along when the conversation does
not hold it yet (attach), so the next try is an informed one.

A new guide is an entry in GUIDES and its name in the tool's description; tests hold every name a
description gives to a guide here, and what a guide says to the checks that enforce it.
"""
from . import face

MARK = "GUIDE {topic}: "                      # how a guide starts: known() finds it in the conversation

DATA_APP = (MARK.format(topic="data app") + """what badge_app's app takes (create, change), as one JSON object.
Examples. A counter: {"title": "Water", "state": {"glasses": 0, "goal": 8}, "daily": ["glasses"], "rows": [{"ring": "glasses / goal", "text": "{glasses}/{goal}"}, {"buttons": [{"label": "+1", "main": true, "do": [{"add": "glasses"}]}]}]}. A timer: {"state": {"left": 180}, "timers": {"left": {"then": [{"sound": "alarm"}]}}, "rows": [{"big": "{clock(left)}"}, {"buttons": [{"label": "Start", "main": true, "do": [{"start": "left"}], "disabled": "left_running"}]}]}. Flashcards: {"rows": [{"note": "{deck_at}/{deck_total}"}, {"cards": [["apple", "苹果"]], "key": "deck", "show": "翻面", "known": "认识", "again": "再练"}]}. Or a drawing: {title, picture, bg}.
title: its name in Kept
state: every name the app keeps and its first value, a number or true/false; a timer is one of these (its seconds)
daily: names (and checklist or deck keys) that start again each day
history: {name: days}: names in state kept day by day (1 to 31 days), for a habit or a week: a row {"dots": "minutes >= goal"} shows on which days an expression held, {"chart": "minutes"} the days' values, today last; name_yesterday reads the last day
pages: {name: {title, rows}}: up to 4 more pages, for what does not fit or is a detail (a log's whole history, settings, a list's items): a button's {go: name} opens one; each page has a button {go: back} to the first
timers: {name: {then: [actions]}}: a number in state that counts its seconds down while it runs; {start: name}, {pause: name} run it; it is name_running while it runs, and does then at 0. {name: {up: true}} counts up instead, from where it is (a stopwatch: start at 0)
rows: as badge_show's (no countdown), plus {buttons: [{label, do: [actions], main: true, disabled: expression}]} (1 to 3), {checks: [items], key} (open: true for a list the user adds to, as shopping or to-do: items may start empty), {choices: [labels], set: name, values: [numbers], do: [actions]}, {cards: [[front, back]], key, show, known, again} (show, known, again: its buttons' words), {log: key, show: 1 to 8, today: true} (the newest entries of a log, each with the time it was added: for when things happened). A checklist's or deck's key gives expressions key_done, key_total (and a deck's key_at, key_known), a log's key_today, key_total and key_last (minutes since the newest, -1 for none; {ago(key_last)} shows '3 h'): read them, never set them. Any row takes if: an expression, shown only when it holds; texts show {expressions}; ring and bar take one. Actions: {add: name, by, min, max}, {set: name, to}, {toggle: name}, {reset: [names]}, {start: timer}, {pause: timer}, {clear_done: checklist key} (takes ticked items off an open list), {log: key, text} (an entry stamped with the time; text may show {expressions}), {unlog: key} (the newest off), {sound: tick|ok|win|chime|alarm}, {go: page or back}. Expressions: numbers, names, + - * / %, == != < <= > >=, and or not, min max floor round abs, clock(seconds) as m:ss, ago(minutes) as '5 min'. A page holds 224 px: the title 30, then each row and 8 between rows: a text line 22, buttons or choices 44, a big value 56, a ring 84, a log 22 for each entry it shows (title, a line, buttons and a log fit 4 entries).
picture: instead of rows: shapes, as badge_show's picture
bg: picture: the colour behind it""")


def _face():
    lines = [MARK.format(topic="face") + "what badge_face takes. Send the whole face each time; every part is optional."]
    lines += [f"{name}: {what}" for name, what in face.FORMAT.items()]
    return "\n".join(lines)


GUIDES = {"data app": DATA_APP, "face": _face()}

SPECS = {
    "guide": {
        "cap": "script", "who": "free",
        "description": "Read how to write what a tool takes, before you first write it in a conversation: "
                       "'data app' (badge_app's app: its rows, state, actions, timers, pages), 'face' "
                       "(badge_face's parts). One step; what it says stays with you for the conversation, so "
                       "do not read it twice.",
        "parameters": {"type": "object", "properties": {
            "topic": {"type": "string", "enum": list(GUIDES)}},
            "required": ["topic"]},
    },
}


def tool(hv, args):
    topic = str(args.get("topic") or "")
    if topic not in GUIDES:
        return {"ok": False, "error": "topic is one of: " + ", ".join(GUIDES)}
    return {"ok": True, "guide": GUIDES[topic]}


def known(hv, topic):
    """Whether this conversation already holds the guide (its history, or this turn so far)."""
    mark = MARK.format(topic=topic)
    messages = [*getattr(getattr(hv, "sess", None), "history", []), *getattr(hv, "turn_messages", [])]
    return any(m.get("role") == "tool" and mark in str(m.get("content") or "") for m in messages)


def attach(hv, topic, result):
    """`result` with the guide, when the conversation does not hold it yet: a refusal or a read the model
    will write from next."""
    if not known(hv, topic):
        result = dict(result, format=GUIDES[topic])
    return result
