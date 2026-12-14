"""Tools Jarvis can call. Only tools whose capability (cap) the badge reported are offered (script:
it runs Lua scripts). The badge checks what it is sent again; this validation is only the first line."""
import datetime
import json
import math

from . import grants, memory, standing
from .scripts import templates
from . import protocol as P

PERMS = ["internet", "speak", "converse", "commands"]     # grants.PERMS

SPECS = {
    "badge_program": {
        "cap": "script",
        "description": "Create or update a badge app for drawings, animations, games, clocks or reactions "
                       "to touch, tilt or shaking. Takes 10 to 30 seconds. Use reset to return to the normal face.",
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
            "reset": {"type": "boolean", "description": "True only to stop the app and return Home."},
            "interaction": {"type": "string", "enum": ["static", "picker", "animated", "motion", "background"],
                            "description": "Choose the primary design: static includes buttons, picker previews items under a finger on boards and maps, animated uses frames, "
                                           "motion uses the badge sensor, background needs no screen."},
            "allow": {"type": "array", "items": {"type": "string", "enum": PERMS},
                      "description": "only if needed: internet, speak (Jarvis says its words), converse (it "
                                     "starts a conversation), commands (new voice commands)"}},
            "required": ["request", "action"]},
    },
    "badge_template": {
        "cap": "script",
        "description": "Put a ready-made app on the badge at once (about a second, nothing written): "
                       + templates.describe() + " Use it when one of these does everything the user asks for in a "
                       "lasting app (anything more, even one feature, is badge_program); badge_show is for a "
                       "card shown now; badge_program writes anything else.",
        "parameters": {"type": "object", "properties": {
            "request": {"type": "string", "description": "the user's words for the app"},
            "template": {"type": "string", "enum": list(templates.TEMPLATES)},
            "title": {"type": "string", "description": "its short title, in the user's language"},
            "language": {"type": "string", "enum": ["en", "zh"], "description": "its buttons' language: the user's"},
            "presets": {"type": "array", "items": {"type": "number"}, "description": "timer: minutes, 1 to 4"},
            "items": {"type": "array", "items": {"type": "string"}, "description": "checklist: up to 20"},
            "counters": {"type": "array", "items": {"type": "string"}, "description": "counter: 1 to 4 names"},
            "goal": {"type": "number", "description": "counter: an optional goal"},
            "daily": {"type": "boolean", "description": "counter: back to zero each day"},
            "cards": {"type": "array", "items": {"type": "array", "items": {"type": "string"}},
                      "description": "flashcards: [front, back] pairs, up to 50"}},
            "required": ["request", "template", "title"]},
    },
    "app_restore": {
        "cap": "script",
        "description": "Bring back an app Jarvis made that is no longer on the badge (deleted, or emptied from "
                       "Trash): it returns to Kept and opens. Without a title, list the apps Jarvis keeps copies "
                       "of, removed ones with the date, so you can tell the user what can come back.",
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string", "description": "The app's name as the user said it or as the list shows "
                                                       "it, e.g. 'medicine reminder' or '吃药提醒'. Omit to list."}}},
    },
    "app_open": {
        "cap": "script",
        "description": "Open an app the user already has in Kept, by its name (or words of it), e.g. 'open my "
                       "habits' or '打开喝水记录'. If several or none match, the result lists the apps: ask which.",
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string", "description": "The app's name as the user said it"}},
            "required": ["title"]},
    },
    "apps_list": {
        "cap": "script",
        "description": "The apps in Kept, most used first: how often and how recently the user opened each and "
                       "for how many minutes (counted while the badge is online). For 'what apps do I have', "
                       "'which do I use', or to suggest removing ones never or long not opened.",
        "parameters": {"type": "object", "properties": {}},
    },
    "app_remove": {
        "cap": "script",
        "description": "Move an app in Kept to Trash, by its name. Only when the user asked to remove it, or "
                       "agreed when you offered (apps_list shows apps never or long not opened): ask first. "
                       "It stays in Trash, with its data, until restored there or Trash is emptied.",
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string", "description": "The app's name as the user said it"}},
            "required": ["title"]},
    },
    "app_data": {
        "cap": "script",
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
        "cap": "script",
        "description": "List, grant or revoke what the badge's script may do through Jarvis. A grant waits "
                       "for the user's spoken yes.",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "grant", "revoke"]},
            "permissions": {"type": "array", "items": {"type": "string", "enum": PERMS}}},
            "required": ["action"]},
    },
    "badge_show": {
        "cap": "script",
        "description": "Show a card, countdown timer, counter, list or progress bar on the badge's screen at "
                       "once (clear removes it). Use it for a quick note, fact, joke or timer. Short text, "
                       "English or common Chinese.",
        "parameters": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": ["card", "countdown", "counter", "list", "progress", "clear"]},
            "title": {"type": "string"},
            "text": {"type": "string", "description": "card"},
            "items": {"type": "array", "items": {"type": "string"}, "description": "list: up to 6"},
            "seconds": {"type": "number", "description": "countdown"},
            "say_at_end": {"type": "string", "description": "countdown: what Jarvis says when it ends"},
            "value": {"type": "number", "description": "counter, progress"},
            "max": {"type": "number", "description": "progress (100)"},
            "color": {"type": "string", "enum": ["white", "red", "green", "blue", "yellow", "orange", "cyan",
                                                 "magenta", "purple", "pink", "gray"]},
            "for_seconds": {"type": "number", "description": "close it after this long"}},
            "required": ["kind"]},
    },
    "badge_ask": {
        "cap": "script",
        "description": "Ask the user 1 to 4 multiple-choice questions on the badge's screen and wait for the "
                       "answers (tapped or said). Say a short line like 'Have a look at the badge' first. Not "
                       "for permissions.",
        "parameters": {"type": "object", "properties": {
            "questions": {"type": "array", "items": {"type": "object", "properties": {
                "question": {"type": "string"},
                "options": {"type": "array", "items": {"type": "string"}, "description": "2 to 4"},
                "recommended": {"type": "string"},
                "multi_select": {"type": "boolean"}},
                "required": ["question", "options"]}}},
            "required": ["questions"]},
    },
    "status_get": {
        "cap": None, "local": True,
        "description": "Read the badge's status: battery and what it can do.",
        "parameters": {"type": "object", "properties": {}},
    },
    "time_now": {
        "cap": None, "local": True,
        "description": "Read the current date and time.",
        "parameters": {"type": "object", "properties": {}},
    },
    **standing.SPECS,               # standing_add / standing_list / standing_remove (standing.py)
    **memory.SPECS,                 # memory_remember / memory_recall / memory_forget (memory.py)
}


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


async def _jarvis_side(session, name, args):
    """The tools Jarvis carries out itself (on the Mac), or None for one the badge does."""
    from . import badge_tools, scripts             # (they import tools' users: imported here, not at the top)
    if name in standing.SPECS:
        return standing.tool(session, name, args)
    if name in memory.SPECS:
        return memory.tool(session, name, args)
    if name == "badge_show":
        return await scripts.show(session, args)
    if name == "badge_ask":
        return await scripts.ask(session, args)
    if name == "badge_permissions":
        return await badge_tools.permissions_tool(session, args)
    if name == "app_restore":
        from . import vault
        return await vault.restore(session, args.get("title") or "")
    if name in ("apps_list", "app_data", "app_remove") and not grants.wearer_turn():
        return {"ok": False, "error": "only in a turn the wearer started"}   # (the tool list leaves them out too)
    if name == "apps_list":
        from . import usage
        return await usage.apps_list(session)
    if name in ("app_remove", "app_data"):
        from .scripts import opening
        if name == "app_remove":
            return await opening.remove_by_title(session, args.get("title") or "")
        return await opening.data_by_title(session, args.get("title") or "", stop=args.get("stop") is True,
                                           allowed=args.get("allowed") is True)
    if name == "app_open":
        from .scripts import opening
        return await opening.open_by_title(session, args.get("title") or "")
    if name == "badge_template":
        params = {k: args[k] for k in ("presets", "items", "counters", "goal", "daily", "cards", "language") if k in args}
        return await templates.install(session, str(args["request"]), args["template"], str(args["title"]), params)
    if name == "badge_program":
        return await scripts.program(session, str(args["request"]), reset=bool(args.get("reset")),
                                    allow=args.get("allow") or (), action=args["action"],
                                    interaction=args.get("interaction", "static"), app_title=args.get("app_title"))
    return None


JARVIS_SIDE = {"badge_show", "badge_ask", "badge_permissions", "badge_program", "badge_template", "app_restore", "app_open", "apps_list",
               "app_remove", "app_data",
               *standing.SPECS, *memory.SPECS}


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
    if name == "status_get":
        return {"ok": True, **session.state, "parts_online": sorted(session.caps)}
    if name == "time_now":
        from .turn import zone
        return {"ok": True, "now": datetime.datetime.now().strftime("%Y-%m-%d %H:%M %A"), "zone": zone()}
    if name in JARVIS_SIDE:
        if not hasattr(session, "ctx"):
            return {"ok": False, "error": "not available here"}
        return await _jarvis_side(session, name, args)
    return {"ok": False, "error": f"no such tool: {name}"}
