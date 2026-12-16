"""Tools Jarvis can call. Only tools whose capability (cap) the badge reported are offered (script:
it runs Lua scripts). The badge checks what it is sent again; this validation is only the first line."""
import datetime
import inspect
import json
import math

from . import face, grants, home, memory, standing

PERMS = ["internet", "speak", "converse", "commands"]     # grants.PERMS


# ---------------------------------------------------------------- what each tool runs
# (the modules they call import tools' users: imported in the call, not at the top)
async def _program(s, a):
    from . import scripts
    return await scripts.program(s, str(a["request"]), reset=bool(a.get("reset")), allow=a.get("allow") or (),
                                 action=a["action"], interaction=a.get("interaction", "static"),
                                 app_title=a.get("app_title"), language=a.get("language") or getattr(s, "language", None),
                                 caption=a.get("caption"))


async def _app(s, a):
    from .scripts import dataapps
    return await dataapps.tool(s, a)


async def _restore(s, a):
    from . import vault
    return await vault.restore(s, a.get("title") or "", a.get("caption") or "")


async def _open(s, a):
    from .scripts import opening
    return await opening.open_by_title(s, a.get("title") or "")


async def _apps(s, a):
    from . import usage
    return await usage.apps_list(s)


async def _remove(s, a):
    from .scripts import opening
    return await opening.remove_by_title(s, a.get("title") or "")


async def _data(s, a):
    from .scripts import opening
    return await opening.data_by_title(s, a.get("title") or "", stop=a.get("stop") is True,
                                       allowed=a.get("allowed") is True)


async def _permissions(s, a):
    from . import badge_tools
    return await badge_tools.permissions_tool(s, a)


async def _show(s, a):
    from . import scripts
    return await scripts.show(s, a)


async def _ask(s, a):
    from . import scripts
    return await scripts.ask(s, a)


async def _status(s, a):
    return {"ok": True, **s.state, "parts_online": sorted(s.caps)}


async def _time(s, a):
    from .turn import zone
    return {"ok": True, "now": datetime.datetime.now().strftime("%Y-%m-%d %H:%M %A"), "zone": zone()}


# ---------------------------------------------------------------- the tools
# Each tool in one place: what the model reads (description, parameters), what it needs of the badge
# (cap; local: it runs without a badge workspace), who may use it (who: "free" also in a turn a program
# started; "wearer" only in a turn the wearer started; otherwise the wearer's and standing instructions'
# turns), fast (its own words suffice: no second model round when it succeeds), events (also in a turn an
# event on the badge started, as an app's crash: scripts/repair.py), and run(session, args).
SPECS = {
    "badge_program": {
        "cap": "script", "run": _program, "events": True,
        "description": "Write a badge app as code, for behaviour data cannot give: games, animation, clocks, "
                       "reactions to touch, tilt or shaking. Takes 10 to 30 seconds: call it at once, without a "
                       "word first (the badge shows that it is writing), and speak once, with the result. An app "
                       "that counts, tracks, times or shows a drawing is badge_app. Use reset to return to the "
                       "normal face.",
        "parameters": {"type": "object", "properties": {
            "request": {"type": "string", "description": "Describe the app fully in the user's terms: what it shows, how things "
                                                         "look and move, what taps do, and every detail the user gave in this "
                                                         "conversation. In this description call yourself 'Jarvis' and the wearer "
                                                         "'the user'; the app's own words never call the wearer 'user'"},
            "action": {"type": "string", "enum": ["create", "edit", "undo", "rebuild"],
                       "description": "create: a new app, its own tile in Kept, the open one stays (any request for "
                                      "an app with another purpose, even while one is open); edit: change the app open "
                                      "when the wearer started speaking (its look or behaviour, as 'make it bigger'); "
                                      "undo: put that app back as it was before its last change; rebuild: write that "
                                      "app again from everything the user asked of it, not from its code (it stopped "
                                      "working after an update, or the user wants it made afresh)."},
            "app_title": {"type": "string", "description": "For an edit to a named app, use its Kept title. Omit for this app."},
            "language": {"type": "string", "description": "the language the user speaks, which every word on the "
                         "app's screen is in (e.g. English, 简体中文, 繁體中文)"},
            "caption": {"type": "string", "description": "what the badge shows while you write it, a few words in "
                        "the user's language (e.g. 'Writing your tilt game', '正在改大字体')"},
            "reset": {"type": "boolean", "description": "True only to stop the app and return Home."},
            "interaction": {"type": "string", "enum": ["static", "picker", "animated", "motion", "background"],
                            "description": "Choose the primary design: static includes buttons, picker previews items under a finger on boards and maps, animated uses frames, "
                                           "motion uses the badge sensor, background needs no screen."},
            "allow": {"type": "array", "items": {"type": "string", "enum": PERMS},
                      "description": "only if needed: internet, speak (Jarvis says its words), converse (it "
                                     "starts a conversation), commands (new voice commands)"}},
            "required": ["request", "action"]},
    },
    "badge_app": {
        "cap": "script", "run": _app,
        "description": "Make or change an app at once (about a second, no code written), as data: pages of "
                       "rows with state that taps change, kept on the badge. For apps that count, track, tick "
                       "off, time, quiz, choose or work something out: a counter, a checklist, a water or habit "
                       "log, a diary of when things happened and how long ago (coffee, pills, symptoms, feeding), "
                       "a timer, flashcards, a score keeper, a tip calculator. change sends the whole app again, keeping its name and "
                       "what it saved (get reads an app that is not on screen); keep makes the screen badge_show "
                       "showed an app. do records what the user says they did in one of these apps, as their "
                       "taps would ('I drank two glasses', 'mark stretching done', 'start the tea timer'): it opens "
                       "the app if needed. Games, animation and motion are badge_program.",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["create", "change", "get", "keep", "do"]},
            "request": {"type": "string", "description": "the user's words for it"},
            "title": {"type": "string", "description": "create, keep: its short name in Kept, in the user's language"},
            "app_title": {"type": "string", "description": "change, get, do: a Kept app's name; omit for the app on screen"},
            "do": {"type": "array", "items": {"type": "object"}, "description":
                   "do: the actions, as a button's (names from the app's state): [{\"add\": \"glasses\", \"by\": 2}], "
                   "[{\"set\": \"goal\", \"to\": 10}], [{\"toggle\": \"done\"}], [{\"start\": \"left\"}], or "
                   "[{\"check\": \"morning\", \"item\": \"Stretch\"}] (a checklist item done; \"to\": false undoes it), "
                   "[{\"add_item\": \"shop\", \"item\": \"Milk\"}] or remove_item (an open list's items, in the "
                   "user's words), [{\"log\": \"cups\", \"text\": \"espresso\", \"at\": \"08:30\"}] (an entry in "
                   "a log: text is what happened, in the user's words; when they said when, it goes in at as HH:MM, "
                   "never in text; else it is now) or [{\"unlog\": \"cups\"}] "
                   "(takes the newest off; with text, the newest of that text)"},
            "app": {"type": "object", "description":
                    "create, change: the app as data. Examples. A counter: {\"title\": \"Water\", \"state\": "
                    "{\"glasses\": 0, \"goal\": 8}, \"daily\": [\"glasses\"], \"rows\": [{\"ring\": \"glasses / "
                    "goal\", \"text\": \"{glasses}/{goal}\"}, {\"buttons\": [{\"label\": \"+1\", \"main\": true, "
                    "\"do\": [{\"add\": \"glasses\"}]}]}]}. A timer: {\"state\": {\"left\": 180}, \"timers\": "
                    "{\"left\": {\"then\": [{\"sound\": \"alarm\"}]}}, \"rows\": [{\"big\": \"{clock(left)}\"}, "
                    "{\"buttons\": [{\"label\": \"Start\", \"main\": true, \"do\": [{\"start\": \"left\"}], "
                    "\"disabled\": \"left_running\"}]}]}. Flashcards: {\"rows\": [{\"note\": \"{deck_at}/"
                    "{deck_total}\"}, {\"cards\": [[\"apple\", \"苹果\"]], \"key\": \"deck\", \"show\": \"翻面\", "
                    "\"known\": \"认识\", \"again\": \"再练\"}]}. Or a drawing: {title, picture, bg}.",
                    "properties": {
                        "title": {"type": "string"},
                        "state": {"type": "object", "description": "every name the app keeps and its first value, a "
                                  "number or true/false; a timer is one of these (its seconds)"},
                        "daily": {"type": "array", "items": {"type": "string"}, "description": "names (and checklist or "
                                  "deck keys) that start again each day"},
                        "history": {"type": "object", "description": "{name: days}: names in state kept day by day "
                                    "(1 to 31 days), for a habit or a week: a row {\"dots\": \"minutes >= goal\"} shows "
                                    "on which days an expression held, {\"chart\": \"minutes\"} the days' values, today "
                                    "last; name_yesterday reads the last day"},
                        "pages": {"type": "object", "description": "{name: {title, rows}}: up to 4 more pages, for "
                                  "what does not fit or is a detail (a log's whole history, settings, a list's items): "
                                  "a button's {go: name} opens one; each page has a button {go: back} to the first"},
                        "timers": {"type": "object", "description": "{name: {then: [actions]}}: a number in state that "
                                   "counts its seconds down while it runs; {start: name}, {pause: name} run it; it is "
                                   "name_running while it runs, and does then at 0. {name: {up: true}} counts up "
                                   "instead, from where it is (a stopwatch: start at 0)"},
                        "rows": {"type": "array", "items": {"type": "object"}, "description":
                                 "as badge_show's (no countdown), plus {buttons: [{label, do: [actions], main: true, "
                                 "disabled: expression}]} (1 to 3), {checks: [items], key} (open: true for a list the "
                                 "user adds to, as shopping or to-do: items may start empty), {choices: [labels], set: "
                                 "name, values: [numbers], do: [actions]}, {cards: [[front, back]], key, show, known, "
                                 "again} (show, known, again: its buttons' words), {log: key, show: 1 to 8, today: true} (the "
                                 "newest entries of a log, each with the time it was added: for when things happened). "
                                 "A checklist's or deck's key gives expressions key_done, key_total (and a deck's "
                                 "key_at, key_known), a log's key_today, key_total and key_last (minutes since the newest, "
                                 "-1 for none; {ago(key_last)} shows '3 h'): read them, never set them. Any row takes if: an expression, shown only when it holds; texts show "
                                 "{expressions}; ring and bar take one. Actions: {add: name, by, min, max}, {set: name, "
                                 "to}, {toggle: name}, {reset: [names]}, {start: timer}, {pause: timer}, {clear_done: "
                                 "checklist key} (takes ticked items off an open list), {log: key, text} (an entry "
                                 "stamped with the time; text may show {expressions}), {unlog: key} (the newest off), {sound: "
                                 "tick|ok|win|chime|alarm}, {go: page or back}. Expressions: numbers, names, + - * / %, == != < <= > >=, "
                                 "and or not, min max floor round abs, clock(seconds) as m:ss, ago(minutes) as '5 min'. A page holds 224 px: the "
                                 "title 30, then each row and 8 between rows: a text line 22, buttons or choices 44, a "
                                 "big value 56, a ring 84, a log 22 for each entry it shows (title, a line, buttons and "
                                 "a log fit 4 entries)."},
                        "picture": {"type": "array", "items": {"type": "object"}, "description": "instead of rows: "
                                    "shapes, as badge_show's picture"},
                        "bg": {"type": "string"}}}},
            "required": ["action"]},
    },
    "app_restore": {
        "cap": "script", "run": _restore,
        "description": "Bring back an app Jarvis made that is no longer on the badge (deleted, or emptied from "
                       "Trash): it returns to Kept and opens. Without a title, list the apps Jarvis keeps copies "
                       "of, removed ones with the date, so you can tell the user what can come back.",
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string", "description": "The app's name as the user said it or as the list shows "
                                                       "it, e.g. 'medicine reminder' or '吃药提醒'. Omit to list."},
            "caption": {"type": "string", "description": "with a title: what the badge shows while it comes back, a "
                        "few words in the user's language"}}},
    },
    "app_open": {
        "cap": "script", "run": _open,
        "description": "Open an app the user already has in Kept, by its name (or words of it), e.g. 'open my "
                       "habits' or '打开喝水记录'. If several or none match, the result lists the apps: ask which.",
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string", "description": "The app's name as the user said it"}},
            "required": ["title"]},
    },
    "apps_list": {
        "cap": "script", "who": "wearer", "run": _apps,
        "description": "The apps in Kept, most used first: how often and how recently the user opened each and "
                       "for how many minutes (counted while the badge is online). For 'what apps do I have', "
                       "'which do I use', or to suggest removing ones never or long not opened.",
        "parameters": {"type": "object", "properties": {}},
    },
    "app_remove": {
        "cap": "script", "who": "wearer", "run": _remove,
        "description": "Move an app in Kept to Trash, by its name. Only when the user asked to remove it, or "
                       "agreed when you offered it (apps_list shows apps never or long not opened). "
                       "It stays in Trash, with its data, until restored there or Trash is emptied.",
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string", "description": "The app's name as the user said it"}},
            "required": ["title"]},
    },
    "app_data": {
        "cap": "script", "who": "wearer", "run": _data,
        "description": "What an app in Kept has saved on the badge (its own store, key: value), by its name. "
                       "Use it to answer from the user's own records, e.g. 'did I drink water today?' from the "
                       "habits app, 'what was my best score?' from a game. The first time for an app the user "
                       "must agree: the result says to ask; when their reply agrees, call again with allowed = "
                       "true. stop = true when the user says to stop reading that app.",
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string", "description": "The app's name as the user said it"},
            "stop": {"type": "boolean", "description": "The user takes back Jarvis reading this app's data"},
            "allowed": {"type": "boolean", "description": "Only when the user's reply to your question agreed "
                        "to you reading this app's data"}},
            "required": ["title"]},
    },
    "badge_permissions": {
        "cap": "script", "run": _permissions,
        "description": "List, grant or revoke what the badge's script may do through Jarvis. A grant asks "
                       "first: say what it would let the app do and ask; when the user's reply agrees (in "
                       "any words), call grant again with agreed = true.",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "grant", "revoke"]},
            "permissions": {"type": "array", "items": {"type": "string", "enum": PERMS}},
            "agreed": {"type": "boolean", "description": "grant: only when the user's reply to your question "
                       "agreed"}},
            "required": ["action"]},
    },
    "badge_show": {
        "cap": "script", "who": "free", "fast": True, "events": True, "run": _show,
        "description": "Put a screen on the badge at once (no app is written); it stays until tapped ('keep "
                       "it' then makes it an app: badge_app keep). Compose "
                       "it for the answer: a page of rows, top to bottom, or a picture drawn on the whole "
                       "round screen (a drawing, a logo, big words, a face). clear: true removes it. Short "
                       "text, English or common Chinese; a refusal says what to shorten. A colour is white, "
                       "red, green, blue, yellow, orange, cyan, magenta, purple, pink, gray, black or #rrggbb.",
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string", "description": "at most 22 letters or 11 Chinese characters"},
            "rows": {"type": "array", "description":
                     "a page, up to 8 rows, each one of: {text} (up to 200 letters), {note} (small, dim), "
                     "{big} (a large value, up to 14 letters), {stat, value} (a label and its value), "
                     "{list: [items]} (up to 8, 22 letters each), {ring: 0..1, text} (a progress ring; its "
                     "text up to 10 letters, as '62%' or '{glasses}/{goal}'), "
                     "{bar: 0..1}, {chart: [numbers], labels, line: true}, {dots: [true, false, ...]} "
                     "(done or not), {countdown: seconds, say_at_end} (the badge counts down and chimes, "
                     "then you say say_at_end). text, note, big, ring, bar and countdown take color.",
                     "items": {"type": "object"}},
            "picture": {"type": "array", "description":
                        "instead of rows: up to 80 shapes drawn in order on the round 360 x 360 screen, "
                        "centre 180,180; keep them within 160 of the centre. Types and fields: circle {x, y, "
                        "r, fill, width}, rect {x, y, w, h, radius}, line {x1, y1, x2, y2, width}, arc {x, y, "
                        "r, from, to (degrees clockwise from 12), width}, poly {points: [x1, y1, x2, y2, ...] "
                        "filled}, path {points, width}, label {x, y (its top), text, size (8 to 160 px), "
                        "align: left, center or right}; each takes color.",
                        "items": {"type": "object", "properties": {
                            "type": {"type": "string", "enum": ["circle", "rect", "line", "arc", "poly", "path", "label"]}},
                            "required": ["type"]}},
            "bg": {"type": "string", "description": "picture: the screen's colour behind it"},
            "color": {"type": "string", "description": "rows: the title's colour"},
            "for_seconds": {"type": "number", "description": "close it after this long"},
            "clear": {"type": "boolean", "description": "true: take the screen away"}}},
    },
    "badge_ask": {
        "cap": "script", "who": "free", "events": True, "run": _ask,
        "description": "Ask the user 1 to 4 multiple-choice questions on the badge's screen and wait for the "
                       "answers (tapped or said). Say a short line like 'Have a look at the badge' first. Not "
                       "for permissions.",
        "parameters": {"type": "object", "properties": {
            "questions": {"type": "array", "items": {"type": "object", "properties": {
                "question": {"type": "string"},
                "options": {"type": "array", "items": {"type": "string"}, "description": "2 to 4"},
                "recommended": {"type": "string"},
                "multi_select": {"type": "boolean"}},
                "required": ["question", "options"]}},
            "words": {"type": "object", "description": "the screen's other words, in the user's language: cancel "
                      "(its Cancel button), sent (once the answer is sent), failed (when sending failed, to tap "
                      "again); with multi_select also ok (the button that sends the choices) and any (that any "
                      "number may be chosen)"}},
            "required": ["questions", "words"]},
    },
    "status_get": {
        "cap": None, "local": True, "who": "free", "run": _status,
        "description": "Read the badge's status: battery and what it can do.",
        "parameters": {"type": "object", "properties": {}},
    },
    "time_now": {
        "cap": None, "local": True, "who": "free", "run": _time,
        "description": "Read the current date and time.",
        "parameters": {"type": "object", "properties": {}},
    },
    # standing_add / standing_list / standing_remove (standing.py) and memory_remember / memory_recall /
    # memory_forget (memory.py): their modules hold their specs and run them by name.
    **{n: dict(spec, run=lambda s, a, n=n: standing.tool(s, n, a)) for n, spec in standing.SPECS.items()},
    **{n: dict(spec, run=lambda s, a, n=n: memory.tool(s, n, a)) for n, spec in memory.SPECS.items()},
    **{n: dict(spec, run=lambda s, a: home.tool(s, a)) for n, spec in home.SPECS.items()},     # (home.py)
    **{n: dict(spec, run=lambda s, a: face.tool(s, a)) for n, spec in face.SPECS.items()},     # (face.py)
}
FREE = frozenset(n for n, spec in SPECS.items() if spec.get("who") == "free")     # also a program's own turns
WEARER = frozenset(n for n, spec in SPECS.items() if spec.get("who") == "wearer")  # only the wearer's turns
FAST = frozenset(n for n, spec in SPECS.items() if spec.get("fast"))
EVENT = frozenset(n for n, spec in SPECS.items() if spec.get("events"))           # a badge event's turns


def schemas(caps):
    out = []
    for name, s in SPECS.items():
        if s["cap"] and s["cap"] not in caps:
            continue
        out.append({"type": "function", "function": {
            "name": name, "description": s["description"], "parameters": s["parameters"]}})
    return out


def _check(name, args):
    props = SPECS[name]["parameters"]["properties"]
    for k in SPECS[name]["parameters"].get("required", []):
        if k not in args:
            raise ValueError(f"missing argument {k}")
    clean = {}
    for k, v in args.items():
        p = props.get(k)
        if p is None:
            continue
        if p["type"] == "boolean":
            if isinstance(v, str) and v.lower() in ("true", "false"):
                v = v.lower() == "true"
            if not isinstance(v, bool):
                raise ValueError(f"{k} must be true or false")
        if p["type"] == "number":
            v = float(v)
            if not math.isfinite(v):
                raise ValueError(f"{k} must be a finite number")
            if ("minimum" in p and v < p["minimum"]) or ("maximum" in p and v > p["maximum"]):
                raise ValueError(f"{k}={v} is outside {p.get('minimum')}..{p.get('maximum')}")
        if p["type"] == "array" and p.get("items", {}).get("type", "string") != "string":
            if not isinstance(v, list):                # (its items: the tool checks them)
                raise ValueError(f"{k} must be a list")
        elif p["type"] == "array":
            if isinstance(v, str):                     # (models sometimes send one word for a list)
                v = [x.strip() for x in v.split(",") if x.strip()]
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise ValueError(f"{k} must be a list of words")
            bad = [x for x in v if "enum" in p.get("items", {}) and x not in p["items"]["enum"]]
            if bad:
                raise ValueError(f"{k}: {bad} are not among {p['items']['enum']}")
        if "enum" in p and v not in p["enum"]:
            raise ValueError(f"{k}={v} is not one of {p['enum']}")
        clean[k] = v
    return clean


def _parse(arguments):
    args = json.loads(arguments) if isinstance(arguments, str) and arguments.strip() else (arguments or {})
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    return args


async def execute(session, name, arguments):
    """Return the result handed back to the LLM (a dict). Errors are dicts too, so Jarvis can say them."""
    who, allowed = grants.origin.get()
    if who == "program" and not grants.tool_ok(name, allowed):
        return {"ok": False, "error": f"a conversation the badge program started may not use {name}"}
    if name.startswith("cmd_") and hasattr(session, "ctx"):        # a command of the badge's script
        from . import scripts
        try:
            args = _parse(arguments)
        except (ValueError, json.JSONDecodeError):
            args = {}
        return await scripts.invoke(session, name, args)
    if name not in SPECS:
        return {"ok": False, "error": f"no such tool: {name}"}
    spec = SPECS[name]
    if spec["cap"] and spec["cap"] not in session.caps:
        return {"ok": False, "error": "the badge cannot do that"}
    try:
        args = _check(name, _parse(arguments))
    except (ValueError, TypeError, json.JSONDecodeError) as e:
        return {"ok": False, "error": str(e)}
    return await run(session, name, args)


async def run(session, name, args):
    """Carry out tool `name` with checked `args` (execute's last step; the admin API's routes call it)."""
    spec = SPECS[name]
    if not spec.get("local") and not hasattr(session, "ctx"):
        return {"ok": False, "error": "not available here"}
    if spec.get("who") == "wearer" and not grants.wearer_turn():
        return {"ok": False, "error": "only in a turn the wearer started"}   # (the tool list leaves them out too)
    result = spec["run"](session, args)
    return await result if inspect.isawaitable(result) else result
