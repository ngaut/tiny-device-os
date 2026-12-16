"""Pages: rows of ui.lua (screen.lua's S.page): each row kind and the fields it takes, a data app's
actions, and badge_show's screen.
"""
import math
import re

from .text import _num, _text, color_of, units
from .pictures import shapes_of
from .expressions import expr_names

# ---------------------------------------------------------------- pages: rows of ui.lua
ROWS = 8                            # rows on a screen
APP_ROWS = 14                       # rows in a data app (some shown only if their expression holds)
ROOM = 224                          # px a page has for its rows (ui.zones: the page box in the square)
GAP = 8                             # between rows (layout.lua)
LINE = 20                           # units of text a line holds (196 px at 18 px; a Chinese character 2)
LIST = 8                            # items in a list row
TEXT = 180                          # units in a text row: 9 lines, and one to spare (the most it shows is 10)
SHOWN = "0000"                      # what an {expression} is counted as, when a text's room is reckoned
# Each row kind and the fields it takes besides its own. A screen's rows; then a data app's own.
TAKES = {"text": {"color"}, "note": {"color"}, "big": {"color"}, "stat": {"value"}, "list": set(),
         "ring": {"text", "color"}, "bar": {"color"}, "chart": {"labels", "line"}, "dots": set(),
         "countdown": {"say_at_end", "color"}}
APP_TAKES = {"buttons": set(), "checks": {"key", "open"}, "choices": {"set", "values", "do"},
             "cards": {"key", "show", "known", "again"}, "log": {"show", "today", "color"}}
KINDS = (*TAKES, *APP_TAKES)
SOUNDS = ("tick", "ok", "win", "chime", "beep", "error", "lose", "alarm")
NAME = re.compile(r"[a-z][a-z0-9_]{0,23}")


PAGES = 4                           # pages a data app has besides its first
BACK = "back"                       # {go: back}: to the app's first page


def all_rows(app):
    """Every row of a data app (as the model wrote it, or app_of's form): its first page's, then its other
    pages' (pages: {name: {title, rows}})."""
    pages = app.get("pages") if isinstance(app, dict) else None
    rows = [r for r in (app.get("rows") or []) if isinstance(r, dict)] if isinstance(app, dict) else []
    for page in (pages.values() if isinstance(pages, dict) else ()):
        rows += [r for r in (page.get("rows") or []) if isinstance(r, dict)] if isinstance(page, dict) else []
    return rows


def derived(lists=(), decks=(), timers=(), histories=(), logs=()):
    """The names an app's expressions read beside its state (screen.lua's derive)."""
    return ({f"{k}_{x}" for k in lists for x in ("done", "total")}
            | {f"{k}_{x}" for k in decks for x in ("at", "total", "known", "done")}
            | {f"{t}_running" for t in timers} | {f"{h}_yesterday" for h in histories}
            | {f"{k}_{x}" for k in logs for x in ("today", "total", "last")})


class _Rules:
    """What rows may hold: a screen's (no state), or a data app's (its names: what its expressions read)."""

    def __init__(self, app=False, numbers=(), flags=(), lists=(), decks=(), timers=(), histories=(), logs=(), pages=()):
        self.app, self.numbers, self.flags, self.lists = app, set(numbers), set(flags), set(lists)
        self.decks, self.timers, self.histories, self.logs = set(decks), set(timers), set(histories), set(logs)
        self.pages = set(pages)

    @property
    def names(self):
        return self.numbers | self.flags | derived(self.lists, self.decks, self.timers, self.histories, self.logs)

    def expr(self, src, what):
        if isinstance(src, bool) or isinstance(src, (int, float)):
            return src
        if not isinstance(src, str) or not src.strip():
            raise ValueError(f"{what}: a number or an expression")
        unknown = sorted(expr_names(src, what) - self.names)
        if unknown:
            raise ValueError(f"{what}: {', '.join(unknown)} is not one of this app's names "
                             f"({', '.join(sorted(self.names)) or 'it has none'})")
        return src.strip()

    def live(self, v, what, most, lines=False):
        """A text that may show {expressions} (a data app's only), at most `most` units shown."""
        v = _text(v, what, 4 * most + 200, lines)
        shown = v
        if self.app:
            for src in re.findall(r"\{(.*?)\}", v):
                self.expr(src, what)
            shown = re.sub(r"\{.*?\}", SHOWN, v)
        if units(shown) > most:
            raise ValueError(f"{what} is too long ({units(shown)} of {most}; a Chinese character counts 2, an "
                             f"expression {len(SHOWN)}): shorten it: {v[:40]!r}")
        return v


def _lines(text, per):
    return sum(max(1, math.ceil(units(line) / per)) for line in text.split("\n"))


LOG_TEXT = 20                       # units in a log entry's text (one line beside its time)


def _ops(ops, what, rules):
    """A button's actions: add (by, min, max), set (to), toggle, reset, start, pause, clear_done, log
    (text), unlog, sound, go (a page of the app, or back to its first)."""
    if not isinstance(ops, list) or not 1 <= len(ops) <= 8:
        raise ValueError(f"{what}: do is a list of 1 to 8 actions")
    out = []
    for j, op in enumerate(ops, 1):
        w = f"{what} action {j}"
        verbs = [k for k in ("add", "set", "toggle", "reset", "start", "pause", "clear_done", "log", "unlog", "sound",
                             "go") if isinstance(op, dict) and k in op]
        if len(verbs) != 1:
            raise ValueError(f"{w} is one of {{add, by, min, max}}, {{set, to}}, {{toggle}}, {{reset: [names]}}, "
                             "{start: timer}, {pause: timer}, {clear_done: checklist}, {log: key, text}, "
                             "{unlog: key}, {sound}, {go: page}")
        verb = verbs[0]
        extra = sorted(set(op) - {verb} - ({"by", "min", "max"} if verb == "add" else {"to"} if verb == "set"
                                           else {"text"} if verb == "log" else set()))
        if extra:
            raise ValueError(f"{w} ({verb}) does not take {', '.join(extra)}")
        v, d = op[verb], {verb: op[verb]}
        if verb == "add":
            if v not in rules.numbers:
                raise ValueError(f"{w}: add names a number in state ({', '.join(sorted(rules.numbers)) or 'none'})")
            d["by"] = rules.expr(op.get("by", 1), w)
            for k in ("min", "max"):
                if op.get(k) is not None:
                    d[k] = _num(op[k], f"{w} {k}", -1e9, 1e9)
        elif verb == "set":
            if v not in rules.numbers | rules.flags:
                raise ValueError(f"{w}: set names a name in state ({', '.join(sorted(rules.numbers | rules.flags)) or 'none'})")
            if "to" not in op:
                raise ValueError(f"{w}: set needs to")
            d["to"] = rules.expr(op["to"], w)
        elif verb == "toggle":
            if v not in rules.flags:
                raise ValueError(f"{w}: toggle names a true/false in state ({', '.join(sorted(rules.flags)) or 'none'})")
        elif verb == "reset":
            v = [v] if isinstance(v, str) else v
            if not isinstance(v, list) or not v or any(x not in rules.numbers | rules.flags | rules.lists | rules.decks
                                                       | rules.logs for x in v):
                raise ValueError(f"{w}: reset is a list of state names, checklist, deck and log keys")
            d["reset"] = v
        elif verb == "clear_done":
            if v not in rules.lists:
                raise ValueError(f"{w}: clear_done names a checklist's key ({', '.join(sorted(rules.lists)) or 'the app has none'})")
        elif verb in ("log", "unlog"):
            if v not in rules.logs:
                raise ValueError(f"{w}: {verb} names a log row's key ({', '.join(sorted(rules.logs)) or 'the app has none'})")
            if op.get("text") is not None:
                d["text"] = rules.live(op["text"], f"{w} text", LOG_TEXT)
        elif verb == "go":
            if v != BACK and v not in rules.pages:
                raise ValueError(f"{w}: go names one of the app's pages ({', '.join(sorted(rules.pages)) or 'it has none'}) "
                                 f"or {BACK} (its first page)")
        elif verb in ("start", "pause"):
            if v not in rules.timers:
                raise ValueError(f"{w}: {verb} names a timer ({', '.join(sorted(rules.timers)) or 'the app has none'})")
        elif v not in SOUNDS:
            raise ValueError(f"{w}: sound is one of {', '.join(SOUNDS)}")
        out.append(d)
    return out


def row_of(r, i, rules):
    """One row: {"k": kind, ...} for the badge and its height in px (raises ValueError naming the row)."""
    if isinstance(r, str):
        r = {"text": r}             # (a row given as plain text)
    if not isinstance(r, dict):
        raise ValueError(f"row {i} is an object like {{\"text\": \"...\"}}")
    kinds = [k for k in (KINDS if rules.app else TAKES) if k in r]
    if "ring" in kinds and "text" in kinds:
        kinds.remove("text")        # (a ring's text is what it shows inside)
    if len(kinds) != 1:
        raise ValueError(f"row {i} has one of {', '.join(KINDS if rules.app else TAKES)}")
    k, v, what = kinds[0], r[kinds[0]], f"row {i} ({kinds[0]})"
    takes = (TAKES[k] if k in TAKES else APP_TAKES[k]) | ({"if"} if rules.app else set())
    extra = sorted(set(r) - {k} - takes)
    if extra:
        raise ValueError(f"{what} does not take {', '.join(extra)}: it takes {', '.join(sorted(takes)) or 'nothing more'}")
    out = {"k": k}
    if "if" in r:
        out["if"] = rules.expr(r["if"], f"{what} if")
    if r.get("color") is not None:
        out["color"] = color_of(r["color"], what)
    if k in ("text", "note"):
        out["text"] = rules.live(v, what, TEXT if k == "text" else 72, lines=True)
        n = _lines(re.sub(r"\{.*?\}", SHOWN, out["text"]), LINE if k == "text" else 24) + 1   # (a line to spare)
        out["lines"] = min(n, 10)
        return out, (n - 1) * (22 if k == "text" else 20) - 4
    if k == "big":
        out["text"] = rules.live(v, what, 14)
        return out, 56
    if k == "stat":
        out["label"] = rules.live(v, what, 16)
        out["value"] = rules.live(r.get("value"), f"{what} value", 12)
        shown = units(re.sub(r"\{.*?\}", SHOWN, out["label"] + out["value"]))
        if shown > 22:
            raise ValueError(f"{what}: the label and value together are at most 22 letters (11 Chinese)")
        return out, 22
    if k == "list":
        if not isinstance(v, list) or not 1 <= len(v) <= LIST:
            raise ValueError(f"{what} is a list of 1 to {LIST} items")
        out["items"] = [rules.live(x, f"{what} item {j}", 22) for j, x in enumerate(v, 1)]
        return out, len(v) * 22 - 4
    if k in ("ring", "bar"):
        f = rules.expr(v, what) if rules.app else v
        out["fraction"] = f if isinstance(f, str) else _num(f, f"{what}: how full, from 0 to 1,", 0, 1)
        if k == "ring" and r.get("text") is not None:
            out["text"] = rules.live(r["text"], f"{what} text", 10)
        return out, 84 if k == "ring" else 10
    if k == "chart" and isinstance(v, str) and rules.app:           # the days a name keeps (history), today last
        if v not in rules.histories:
            raise ValueError(f"{what}: a chart of days names a name the app keeps in history "
                             f"({', '.join(sorted(rules.histories)) or 'it keeps none'})")
        if r.get("labels") is not None:
            raise ValueError(f"{what}: a chart of days labels itself (the day of the month)")
        out["history"] = v
        if r.get("line") is True:
            out["kind"] = "line"
        return out, 70
    if k == "dots" and isinstance(v, str) and rules.app:            # each day kept, and today: does it hold?
        if not rules.histories:
            raise ValueError(f"{what}: dots of days need history (the names the app keeps day by day)")
        out["when"] = rules.expr(v, what)
        return out, 20
    if k == "chart":
        if not isinstance(v, list) or not 2 <= len(v) <= 31:
            raise ValueError(f"{what} is a list of 2 to 31 numbers")
        out["values"] = [_num(x, f"{what}: each value", -1e9, 1e9) for x in v]
        labels = r.get("labels")
        if labels is not None:
            if not isinstance(labels, list) or len(labels) != len(v):
                raise ValueError(f"{what}: labels has one short label for each value")
            out["labels"] = [_text(x, f"{what} label", 6) for x in labels]
        if r.get("line") is True:
            out["kind"] = "line"
        return out, 70
    if k == "dots":
        if not isinstance(v, list) or not 1 <= len(v) <= 14 or any(not isinstance(x, bool) for x in v):
            raise ValueError(f"{what} is a list of 1 to 14 true or false (done or not)")
        out["marks"] = v
        return out, 20
    if k == "countdown":
        if rules.app:
            raise ValueError(f"{what}: a countdown is shown with badge_show, or kept as the timer template")
        out["seconds"] = round(_num(v, f"{what}: seconds", 1, 86400))
        if r.get("say_at_end") is not None:
            out["say"] = _text(r["say_at_end"], f"{what} say_at_end", 200)
        return out, 84
    if k == "buttons":
        if not isinstance(v, list) or not 1 <= len(v) <= 3:
            raise ValueError(f"{what} is a list of 1 to 3 buttons")
        items = []
        for j, b in enumerate(v, 1):
            w = f"{what} button {j}"
            if not isinstance(b, dict) or set(b) - {"label", "do", "main", "disabled"} or "label" not in b or "do" not in b:
                raise ValueError(f"{w} is {{label, do: [actions], main: true for the main one, disabled: an "
                                 "expression, true when it would do nothing}}")
            item = {"label": rules.live(b["label"], f"{w} label", 12 if len(v) < 3 else 8), "do": _ops(b["do"], w, rules)}
            if b.get("main") is True:
                item["main"] = True
            if b.get("disabled") is not None:
                item["disabled"] = rules.expr(b["disabled"], f"{w} disabled")
            items.append(item)
        out["items"] = items
        return out, 44
    if k == "checks":
        is_open = r.get("open") is True                # (an open list: the wearer adds items, badge_app do)
        if r.get("open") not in (None, True, False):
            raise ValueError(f"{what}: open is true (the user adds and removes items) or left out")
        if not isinstance(v, list) or not (0 if is_open else 1) <= len(v) <= 20:
            raise ValueError(f"{what} is a list of {'0' if is_open else '1'} to 20 items")
        out["items"] = [item_of(x, f"{what} item {j}") for j, x in enumerate(v, 1)]
        if len(set(out["items"])) != len(out["items"]):
            raise ValueError(f"{what}: each item once")
        out["key"] = r.get("key")
        if is_open:
            out["open"] = True
        return out, (3 if is_open else min(3, len(v))) * 44
    if k == "log":                  # the newest entries of a log, each with its time
        out["key"] = v
        show = r.get("show", 3)
        out["show"] = round(_num(show, f"{what}: show, how many entries it shows,", 1, 8))
        if r.get("today") not in (None, True, False):
            raise ValueError(f"{what}: today is true (only today's entries) or left out")
        if r.get("today") is True:
            out["today"] = True
        return out, out["show"] * 22 - 4
    if k == "cards":                # a deck: the model's cards and its own words for the buttons
        if not isinstance(v, list) or not 1 <= len(v) <= 50 or any(not isinstance(c, list) or len(c) != 2 for c in v):
            raise ValueError(f"{what} is a list of 1 to 50 cards, each [front, back]")
        out["items"] = [[_text(c[0], f"{what} card {j} front", 60), _text(c[1], f"{what} card {j} back", 60)]
                        for j, c in enumerate(v, 1)]
        out["key"] = r.get("key")
        for b in ("show", "known", "again"):
            out[b] = _text(r.get(b), f"{what} {b}: its button's words, in the user's language", 12)
        lines = max(min(4, math.ceil(units(face) / 16)) for card in out["items"] for face in card)   # (22 px text)
        return out, lines * 26 + GAP + 44
    # choices: set (a number in state) to the value of the one tapped (then do)
    if not isinstance(v, list) or not 2 <= len(v) <= 8:
        raise ValueError(f"{what} is a list of 2 to 8 labels")
    out["items"] = [_text(x, f"{what} label {j}", 14) for j, x in enumerate(v, 1)]
    if r.get("set") not in rules.numbers:
        raise ValueError(f"{what}: set names the number in state the choice sets ({', '.join(sorted(rules.numbers)) or 'none'})")
    out["set"] = r["set"]
    values = r.get("values", list(range(1, len(v) + 1)))
    if not isinstance(values, list) or len(values) != len(v):
        raise ValueError(f"{what}: values has one number for each label")
    out["values"] = [_num(x, f"{what} value", -1e9, 1e9) for x in values]
    if r.get("do") is not None:
        out["do"] = _ops(r["do"], what, rules)
    return out, 44 * math.ceil(len(v) / 2)


def screen_of(args):
    """The screen badge_show's arguments describe, checked and normalized (raises ValueError)."""
    if not isinstance(args, dict):
        raise ValueError("badge_show takes an object")
    s = _head(args, {"for_seconds", "clear"})
    if args.get("for_seconds") is not None:
        s["for_seconds"] = round(_num(args["for_seconds"], "for_seconds", 1, 86400))
    if "picture" in s:
        return s
    rows = args["rows"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= ROWS:
        raise ValueError(f"rows is a list of 1 to {ROWS} rows")
    rules, out, used = _Rules(), [], (22 + GAP if "title" in s else 0)
    for i, r in enumerate(rows, 1):
        row, h = row_of(r, i, rules)
        out.append(row)
        used += h + (GAP if i > 1 else 0)
    if sum(1 for r in out if r["k"] == "countdown") > 1:
        raise ValueError("a screen has one countdown")
    if used > ROOM:
        raise ValueError(f"too much for one screen (about {used} px of {ROOM}): shorten the texts or leave rows "
                         "out, or say the rest")
    s["rows"] = out
    return s


def _head(args, more):
    """What a screen and a data app share: title, color, and rows or a picture (with bg)."""
    picture, rows = args.get("picture"), args.get("rows")
    takes = {"title"} | more | ({"picture", "bg"} if picture is not None else {"rows", "color"})
    extra = sorted(set(args) - takes)
    if extra:
        raise ValueError(f"a {'picture' if picture is not None else 'page of rows'} does not take "
                         f"{', '.join(extra)}: it takes {', '.join(sorted(takes - {'clear'}))}")
    if (picture is None) == (rows is None):
        raise ValueError("it has rows (a page) or picture (a drawing on the whole screen), not both")
    s = {}
    if args.get("title") is not None:
        s["title"] = _text(args["title"], "title", 22)
    if args.get("color") is not None:
        s["color"] = color_of(args["color"], "color")
    if picture is not None:
        s["picture"] = shapes_of(picture)
        if args.get("bg") is not None:
            s["bg"] = color_of(args["bg"], "bg")
    return s


LIST_MOST = 30                      # items an open list holds (screen.lua S.LIST_MOST)
LOG_MOST, LOG_BYTES = 40, 1000      # entries a log keeps, in bytes (screen.lua S.LOG_MOST, S.LOG_BYTES)


def item_of(v, what):
    """A checklist's item: one line, up to 28 units, drawable."""
    return _text(v, what, 28)
