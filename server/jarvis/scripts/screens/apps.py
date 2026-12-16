"""Data apps: the model's definition checked (app_of), the wearer's words as its actions (voice_ops), and
its code (app_code, definition_of): screen.lua carried in each app.
"""
import hashlib
import json
import re

from .text import _text
from .expressions import FUNCS, LATER, WORDS
from .rows import APP_ROWS, BACK, GAP, LOG_BYTES, LOG_TEXT, NAME, PAGES, ROOM, _Rules, _head, _ops, all_rows, derived, item_of, row_of

def voice_ops(app, ops):
    """The actions Jarvis runs on a data app for the wearer's words ("I drank two glasses"), checked
    against that app (its definition, as definition_of gives it): a button's actions, {check: key, item,
    to} to mark a checklist item done (to: false undoes it), an open list's add_item and remove_item, or
    a log's {log: key, text, at: "HH:MM"} and {unlog: key, text}, the text the wearer's own words.
    Raises ValueError saying what to fix."""
    state = app.get("state") or {}
    rows = all_rows(app)
    items = {r.get("key"): [str(x) for x in r["checks"]] for r in rows if isinstance(r.get("checks"), list)}
    opened = {r.get("key") for r in rows if isinstance(r.get("checks"), list) and r.get("open") is True}
    decks = [r.get("key") for r in rows if "cards" in r]
    logs = {r.get("log") for r in rows if "log" in r}
    numbers = [n for n, v in state.items() if not isinstance(v, bool)]
    rules = _Rules(True, numbers, [n for n, v in state.items() if isinstance(v, bool)], items, decks,
                   app.get("timers") or {}, app.get("history") or {}, logs)
    if app.get("picture") is not None:
        raise ValueError("that app is a drawing: it has nothing to change")
    if not isinstance(ops, list) or not 1 <= len(ops) <= 8:
        raise ValueError("do is a list of 1 to 8 actions")
    out = []
    for j, op in enumerate(ops, 1):
        verb = next((v for v in ("add_item", "remove_item") if isinstance(op, dict) and v in op), None)
        if verb:                                     # (an open list's items: the user's own words)
            w, key = f"action {j}", op.get(verb)
            if key not in opened:
                raise ValueError(f"{w}: {verb} names an open list's key ({', '.join(sorted(opened)) or 'the app has none: a checklist with open: true'})")
            if set(op) - {verb, "item"}:
                raise ValueError(f"{w} is {{{verb}, item}}")
            out.append({verb: key, "item": item_of(op.get("item"), f"{w} item")})
        elif isinstance(op, dict) and ("log" in op or "unlog" in op):     # (an entry in the user's words)
            w, verb = f"action {j}", "log" if "log" in op else "unlog"
            key = op.get(verb)
            if key not in logs:
                raise ValueError(f"{w}: {verb} names a log's key ({', '.join(sorted(logs)) or 'the app has none'})")
            extra = sorted(set(op) - {verb, "text"} - ({"at"} if verb == "log" else set()))
            if extra:
                raise ValueError(f"{w} is {{log, text, at}} or {{unlog, text}}: it does not take {', '.join(extra)}")
            d = {verb: key}
            if op.get("text") is not None:
                d["text"] = _text(str(op["text"]).replace("{", "(").replace("}", ")"), f"{w} text", LOG_TEXT)
            if verb == "log" and op.get("at") is not None:
                at = str(op["at"]).strip()
                m = re.fullmatch(r"(\d{1,2}):(\d{2})", at)
                if not m or int(m[1]) > 23 or int(m[2]) > 59:
                    raise ValueError(f"{w}: at is the time today it happened, \"HH:MM\" (24 hours), or left out for now")
                d["at"] = f"{int(m[1]):02d}:{m[2]}"
            out.append(d)
        elif isinstance(op, dict) and "check" in op:
            w, key = f"action {j}", op.get("check")
            if key not in items:
                raise ValueError(f"{w}: check names a checklist's key ({', '.join(sorted(items)) or 'the app has none'})")
            if key in opened:
                op = dict(op, item=item_of(op.get("item"), f"{w} item"))
            elif op.get("item") not in items[key]:
                raise ValueError(f"{w}: item is one of {key}'s items, as written: {', '.join(items[key])}")
            extra = sorted(set(op) - {"check", "item", "to"})
            if extra or not isinstance(op.get("to", True), bool):
                raise ValueError(f"{w} is {{check, item, to}}: to is true (done, the default) or false")
            out.append({"check": key, "item": op["item"], "to": op.get("to", True)})
        elif isinstance(op, dict) and "go" in op:
            raise ValueError(f"action {j}: go is the wearer's (a button's), not something they did")
        else:
            out += _ops([op], f"action {j}", rules)
    return out


def app_of(args):
    """A data app's definition, checked and normalized (raises ValueError saying what to change)."""
    if not isinstance(args, dict):
        raise ValueError("an app is an object: {title, state, daily, rows} or {title, picture}")
    a = _head(args, {"state", "daily", "timers", "history", "pages"})
    state = args.get("state") or {}
    if not isinstance(state, dict) or len(state) > 16:
        raise ValueError("state is an object of up to 16 names, each a number or true/false: {\"count\": 0}")
    for name, v in state.items():
        if not NAME.fullmatch(name) or name in WORDS | (FUNCS - LATER):
            raise ValueError(f"state: {name!r} is not a name (a-z, 0-9 and _, starting with a letter)")
        if not isinstance(v, (bool, int, float)) or v != v or (not isinstance(v, bool) and abs(v) > 1e9):
            raise ValueError(f"state: {name} starts as a number or true/false")
    rows = args.get("rows") if "picture" not in a else []
    if "picture" not in a and (not isinstance(rows, list) or not 1 <= len(rows) <= APP_ROWS):
        raise ValueError(f"rows is a list of 1 to {APP_ROWS} rows")
    pages = args.get("pages") or {}
    if pages and "picture" in a:
        raise ValueError("a drawing has no pages")
    if (not isinstance(pages, dict) or len(pages) > PAGES
            or any(not isinstance(n, str) or not NAME.fullmatch(n) or n == BACK for n in pages)
            or any(not isinstance(p, dict) or set(p) - {"title", "rows"} or not isinstance(p.get("rows"), list)
                   or not 1 <= len(p["rows"]) <= APP_ROWS for p in pages.values())):
        raise ValueError(f"pages: {{name: {{title, rows}}}}, up to {PAGES} pages besides the first, each 1 to "
                         f"{APP_ROWS} rows; a button's {{go: name}} opens one, {{go: {BACK}}} returns")
    lists, decks, logs = [], [], []
    for i, r in enumerate(rows + [r for p in pages.values() for r in p["rows"]], 1):
        kind = next((k for k in ("checks", "cards", "log") if isinstance(r, dict) and k in r), None)
        if kind == "log":                            # (its key is the row's value: two rows may show one log)
            key = r["log"]
            if not isinstance(key, str) or not NAME.fullmatch(key) or key in state or key in lists + decks:
                raise ValueError(f"row {i} (log): log is its key (a-z, 0-9 and _), apart from state names; the "
                                 "app reads key_today and key_total, and {log: key, text} adds an entry")
            if key not in logs:
                logs.append(key)
        elif kind:
            key = r.get("key")
            if not isinstance(key, str) or not NAME.fullmatch(key) or key in state or key in lists + decks + logs:
                raise ValueError(f"row {i} ({kind}): key names it (a-z, 0-9 and _), apart from state names; the "
                                 "app reads " + ("key_done and key_total" if kind == "checks"
                                                 else "key_at, key_total, key_known and key_done"))
            (lists if kind == "checks" else decks).append(key)
    numbers = [n for n, v in state.items() if not isinstance(v, bool)]
    timers = args.get("timers") or {}
    if not isinstance(timers, dict) or any(t not in numbers for t in timers):
        raise ValueError("timers: {name: {then: [actions]}} (counts its seconds down while it runs, then does "
                         "then at 0) or {name: {up: true}} (counts up: a stopwatch), each name a number in state; "
                         "{start: name} and {pause: name} run it; clock(name) shows it")
    history = args.get("history") or {}
    if (not isinstance(history, dict) or any(h not in state for h in history)
            or any(isinstance(d, bool) or not isinstance(d, int) or not 1 <= d <= 31 for d in history.values())):
        raise ValueError("history: {name: days}: names in state to keep day by day, 1 to 31 days each (a chart or "
                         "dots row then shows them; name_yesterday reads the last day)")
    rules = _Rules(True, numbers, [n for n, v in state.items() if isinstance(v, bool)], lists, decks, timers, history,
                   logs, pages)
    # (a log's key_last came later: an app that kept a state name of that form keeps it, and reads its own)
    clash = derived(lists, decks, timers, history, logs) & set(state) - {f"{k}_last" for k in logs}
    if clash:
        raise ValueError(f"state: {', '.join(sorted(clash))} is a checklist's, deck's, timer's or log's own name")
    if history:
        a["history"] = dict(history)
    if timers:
        a["timers"] = {}
        for t, spec in timers.items():
            if not isinstance(spec, dict) or set(spec) - {"then", "up"} or spec.get("up") not in (None, True, False):
                raise ValueError(f"timers: {t} is {{then: [actions]}} (what happens when it reaches 0) or {{up: true}} "
                                 "(it counts up)")
            if spec.get("up") is True:
                if spec.get("then"):
                    raise ValueError(f"timers: {t} counts up: it never reaches 0, so it has no then")
                a["timers"][t] = {"up": True}
            else:
                a["timers"][t] = {"then": _ops(spec["then"], f"timer {t} then", rules)} if spec.get("then") else {}
    if "title" in a:
        a["title"] = rules.live(args["title"], "title", 22)
    if state:
        a["state"] = dict(state)
    daily = args.get("daily") or []
    if not isinstance(daily, list) or any(d not in set(state) | set(lists) | set(decks) for d in daily):
        raise ValueError("daily is a list of state names, checklist and deck keys to start again each day")
    if daily:
        a["daily"] = list(daily)
    if "picture" in a:
        return a
    a["rows"] = _page_rows(rows, "title" in a, rules, "")
    if pages:
        a["pages"] = {}
        for name, p in pages.items():
            page = {"title": rules.live(p["title"], f"page {name} title", 22)} if p.get("title") is not None else {}
            page["rows"] = _page_rows(p["rows"], "title" in page, rules, f"page {name}: ")
            if not any(op.get("go") == BACK for r in page["rows"] if r["k"] == "buttons"
                       for b in r["items"] for op in b["do"]):
                raise ValueError(f"page {name}: it needs a button that goes back ({{go: {BACK}}}), in the user's words")
            a["pages"][name] = page
        unused = sorted(set(pages) - {op.get("go") for r in all_rows(a) if r["k"] == "buttons"
                                      for b in r["items"] for op in b["do"]})
        if unused:
            raise ValueError(f"no button opens page {', '.join(unused)}: add one ({{go: name}}) or leave it out")
    kept = sum(len(n) + 12 for n in state) + sum(sum(len(x.encode()) + 1 for x in r["items"]) + len(r["key"]) + 3
                                                 for r in all_rows(a) if r["k"] == "checks") \
        + max(history.values(), default=0) * (11 + 12 * len(history)) + sum(LOG_BYTES + len(k) + 3 for k in logs)
    if kept > 3500:
        raise ValueError(f"its state is too big to keep on the badge ({kept} of 3500 bytes): fewer or shorter items")
    return a


def _page_rows(rows, titled, rules, where):
    """One page's rows, checked, and that they fit it (where: which page, for the error)."""
    # Its height: every row always shown, and the tallest group of rows shown under one condition (rows
    # under different conditions stand in for each other; a deck's cards show only until it is done).
    # One screen, unless a checklist pages it (a long list pages itself).
    out, used, groups = [], (22 + GAP if titled else 0), {}
    for i, r in enumerate(rows, 1):
        row, h = row_of(r, i, rules)
        out.append(row)
        when = " ".join(row["if"].split()) if "if" in row else f"not {row['key']}_done" if row["k"] == "cards" else None
        if when:
            groups[when] = groups.get(when, 0) + h + GAP
        else:
            used += h + GAP
    used += max(groups.values(), default=0) - GAP
    room = 3 * ROOM if any(row["k"] == "checks" for row in out) else ROOM     # (a checklist on this page pages it)
    for row in reversed(out):            # a log shows as many of its newest entries as fit (at least one)
        if used > room and row["k"] == "log" and "if" not in row:
            cut = min(row["show"] - 1, -(-(used - room) // 22))
            row["show"] -= cut
            used -= cut * 22
    if used > room:
        raise ValueError(f"{where}too much for one screen (about {used} px of {room}): leave rows out, make them "
                         "shorter (a ring takes 84 px, a big value 56, buttons or two choices 44, a text line 22) "
                         "or put some on a page of their own (pages)")
    return out


def countdown(s):
    """The screen's countdown row, or None."""
    return next((r for r in s.get("rows") or () if r["k"] == "countdown"), None)


def describe(s):
    """A few words for the status note: what the screen shows (its title and kinds of rows, never their words)."""
    if "picture" in s:
        return "a picture" + (f" '{s['title']}'" if s.get("title") else "")
    return ("a screen" + (f" '{s['title']}'" if s.get("title") else "")
            + f" ({', '.join(r['k'] for r in s['rows'])})")


# ---------------------------------------------------------------- data apps: their code
LUA_WORDS = {"and", "break", "do", "else", "elseif", "end", "false", "for", "function", "goto", "if", "in",
             "local", "nil", "not", "or", "repeat", "return", "then", "true", "until", "while"}


def lua(v):
    """A JSON-like value as a Lua literal (strings escaped, so the model's words cannot become code)."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return '"' + "".join(c if c.isprintable() and c not in '"\\' else f"\\{ord(c):03d}" if ord(c) < 256
                             else c for c in v) + '"'
    if isinstance(v, list):
        return "{" + ", ".join(lua(x) for x in v) + "}"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k} = {lua(x)}" if re.fullmatch(r"[A-Za-z_]\w*", k) and k not in LUA_WORDS
                               else f"[{lua(k)}] = {lua(x)}" for k, x in v.items()) + "}"
    raise ValueError(f"cannot write {type(v).__name__} as Lua")


MARK = "-- data-app "               # the line that carries a data app's definition, as JSON


def app_code(app, title, app_id, library, before=None):
    """The Lua of a data app titled `title`, from the app as the model wrote it (checked here: ValueError
    says what to change): its data line keeps the model's own words, for it to read and change; the badge
    runs app_of's form of it with library (screen.lua's source). before: the app it changes, whose names
    with a new first value start afresh once (what else it saved stays)."""
    if isinstance(app, dict) and any(isinstance(r, dict) and "countdown" in r for r in app.get("rows") or ()):
        raise ValueError("a countdown is kept as a timer app: use the timer template")
    defn = app_of(app)
    data = json.dumps(app, ensure_ascii=False, separators=(",", ":"))
    old = (before or {}).get("state") or {} if isinstance(before, dict) else {}
    fresh = sorted(n for n, v in (defn.get("state") or {}).items() if before is not None and old.get(n) != v)
    since = {"version": hashlib.sha256(data.encode()).hexdigest()[:12], "fresh": fresh}
    return (f"-- jarvis-app {app_id} {title}\n{MARK}{data}\n"
            f"-- {title}: a data app (badge_app changes its data; screen.lua below draws it and keeps its state)\n"
            f"local Screen = (function(...)\n{library.rstrip()}\nend)()\n"
            f"Screen.app({lua(defn)}, {lua(since)})\n")


def definition_of(code):
    """A data app as the model wrote it, read back from its code, or None (not a data app, or no longer
    one: its code was changed apart from its data)."""
    line = next((ln for ln in (code or "").split("\n")[:3] if ln.startswith(MARK)), None)
    if not line:
        return None
    try:
        app = json.loads(line[len(MARK):])
        tail = code.rsplit("\nScreen.app(", 1)[1]
        return app if tail.startswith(lua(app_of(app)) + ", ") and tail.endswith(")\n") else None
    except (ValueError, IndexError):
        return None
