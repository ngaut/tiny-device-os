"""Jarvis's screens (badge_show) and data apps (badge_app): what the model wants on the badge, as data
in ui.lua's own words, never code. A screen is a page of rows (a title, text, a big value, stats, a
list, a ring, a bar, a chart, dots, a countdown) or a picture (shapes on the whole round screen). A data
app is a screen with state: {expressions} in its texts, buttons, checklists and choices that change the
state, rows shown only if an expression holds, and names back to their start each day. Every field is
checked here; badge_scripts/lib/screen.lua draws them, in the shell for a screen and inside each data
app (app_code writes the library into the app), so the model changes an app by changing its data.
"""
import hashlib
import json
import math
import re
import time
from pathlib import Path

# The characters the badge's font draws: generated from the actual font cmap/bitmaps, never a list of
# application labels. Keep this manifest paired with the kernel interface.
BADGE_GLYPHS = frozenset((Path(__file__).parent.with_name("data") / "badge_builtin16.txt")
                         .read_text(encoding="utf-8").rstrip("\n"))


def undrawable(text):
    return sorted({c for c in text if not (" " <= c <= "~") and c not in BADGE_GLYPHS})


def units(s):
    """How wide text is on the badge: a letter 1 (8 px), a Chinese character 2 (16 px)."""
    return sum(1 if ord(c) < 128 else 2 for c in s)

# ---------------------------------------------------------------- colours
# The kernel's named colours (badge_script.c, COLORS): a screen's colours go to the badge as numbers.
RGB = {"white": 0xffffff, "red": 0xff3b30, "green": 0x34c759, "blue": 0x0a84ff, "yellow": 0xffd60a,
       "orange": 0xff9f0a, "cyan": 0x64d2ff, "magenta": 0xff2d92, "purple": 0xbf5af2, "pink": 0xff6b9a,
       "gray": 0x8e8e93, "black": 0x000000}


def color_of(v, what):
    """A colour the badge draws: a kernel name or "#rrggbb", as 0xrrggbb (raises ValueError)."""
    if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 0xffffff:
        return v                    # (already a number: a screen shown before, kept)
    if isinstance(v, str):
        v = v.strip().lower()
        if v in RGB:
            return RGB[v]
        if re.fullmatch(r"#[0-9a-f]{6}", v):
            return int(v[1:], 16)
    raise ValueError(f"{what}: a colour is {', '.join(RGB)} or \"#rrggbb\"")


def clip(text, most):
    """text shortened to at most `most` units, ending "..." when cut (for Jarvis's own words, never the model's)."""
    text = " ".join(str(text).split())
    if units(text) <= most:
        return text
    while text and units(text) > most - 3:
        text = text[:-1]
    return text.rstrip() + "..."


def _num(v, what, lo, hi):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi or v != v:
        raise ValueError(f"{what} is a number from {lo} to {hi}")
    return v


def _text(v, what, most, lines=False):
    """Text the badge can draw, at most `most` units (a letter 1, a Chinese character 2); lines: its
    line breaks are kept (a text or a note)."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        v = f"{v:g}"
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{what} needs text")
    v = "\n".join(" ".join(line.split()) for line in v.strip().splitlines()) if lines else " ".join(v.split())
    if units(v) > most:
        raise ValueError(f"{what} is too long ({units(v)} of {most}; a Chinese character counts 2): shorten it: {v[:40]!r}")
    bad = undrawable(v.replace("\n", ""))
    if bad:
        raise ValueError(f"{what}: the badge's font cannot draw {''.join(bad[:12])}: say it with other words")
    return v


# ---------------------------------------------------------------- pictures: shapes on the round screen
SHAPES = 80                         # shapes in a picture
POINTS = 1200                       # numbers in all its polys and paths together
SHAPE_FIELDS = {                    # type: {field: (lo, hi)}; color, fill, text and align are checked apart
    "circle": {"x": (-40, 400), "y": (-40, 400), "r": (1, 200), "width": (1, 40)},
    "rect": {"x": (-40, 400), "y": (-40, 400), "w": (1, 440), "h": (1, 440), "radius": (0, 220)},
    "line": {"x1": (-40, 400), "y1": (-40, 400), "x2": (-40, 400), "y2": (-40, 400), "width": (1, 40)},
    "arc": {"x": (-40, 400), "y": (-40, 400), "r": (1, 200), "from": (-720, 720), "to": (-720, 720), "width": (1, 40)},
    "poly": {}, "path": {"width": (1, 40)},
    "label": {"x": (-40, 400), "y": (-40, 400), "size": (8, 160)},
}
NEEDED = {"circle": ("x", "y", "r"), "rect": ("x", "y", "w", "h"), "line": ("x1", "y1", "x2", "y2"),
          "arc": ("x", "y", "r"), "poly": (), "path": (), "label": ("x", "y")}


def shapes_of(shapes):
    """A picture's shapes, checked and normalized for the badge (raises ValueError naming the shape)."""
    if not isinstance(shapes, list) or not 1 <= len(shapes) <= SHAPES:
        raise ValueError(f"a picture is a list of 1 to {SHAPES} shapes")
    out, points = [], 0
    for i, s in enumerate(shapes, 1):
        kind = s.get("type") if isinstance(s, dict) else None
        if kind not in SHAPE_FIELDS:
            raise ValueError(f"shape {i}: type is one of {', '.join(SHAPE_FIELDS)}")
        d = {"type": kind}
        takes = {"type", "color", *SHAPE_FIELDS[kind], *NEEDED[kind]} | (
            {"points"} if kind in ("poly", "path") else {"text", "align"} if kind == "label" else
            {"fill"} if kind == "circle" else set())
        extra = sorted(set(s) - takes)
        if extra:
            raise ValueError(f"shape {i} ({kind}) does not take {', '.join(extra)}: it takes {', '.join(sorted(takes))}")
        for key in NEEDED[kind]:
            if s.get(key) is None:
                raise ValueError(f"shape {i} ({kind}) needs {', '.join(NEEDED[kind])}")
        for key, (lo, hi) in SHAPE_FIELDS[kind].items():
            if s.get(key) is not None:
                d[key] = round(_num(s[key], f"shape {i} ({kind}): {key}", lo, hi))
        if kind in ("poly", "path"):
            p = s.get("points")
            least = 6 if kind == "poly" else 4
            if (not isinstance(p, list) or len(p) % 2 or not least <= len(p) <= 256
                    or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not -40 <= x <= 400 for x in p)):
                raise ValueError(f"shape {i} ({kind}): points is [x1, y1, x2, y2, ...], {least // 2} to 128 points "
                                 "from -40 to 400")
            d["points"] = [round(x) for x in p]
            points += len(p)
        if kind == "label":
            d["text"] = _text(s.get("text"), f"shape {i} (label)", 40)
            if s.get("align") is not None:
                if s["align"] not in ("left", "center", "right"):
                    raise ValueError(f"shape {i}: align is left, center or right")
                d["align"] = s["align"]
        if s.get("color") is not None:
            d["color"] = color_of(s["color"], f"shape {i}")
        if kind == "circle" and s.get("fill") is not None:
            d["fill"] = s["fill"] in (True, "true")
        out.append(d)
    if points > POINTS:
        raise ValueError(f"a picture's polys and paths have at most {POINTS // 2} points together")
    return out


# ---------------------------------------------------------------- expressions
# What screen.lua evaluates, the same grammar: numbers and true/false, + - * / %, == != < <= > >=, and
# or not, ( ), min max floor round abs, and the app's names.
_TOKEN = re.compile(r"\s*(?:(\d+\.?\d*)|([A-Za-z_]\w*)|(<=|>=|==|!=|[-+*/%<>(),]))")
FUNCS = {"min", "max", "floor", "round", "abs", "clock", "ago"}
LATER = {"ago"}                     # functions added after apps were kept: a state name may still be one
WORDS = {"and", "or", "not", "true", "false"}


def parse(src, what):
    """An expression as screen.lua compiles it, as a tree: ("num", v), ("name", n), ("call", f, args),
    ("neg", a), ("not", a) or (op, a, b). Raises ValueError where screen.lua could not read it."""
    toks, i = [], 0
    src = str(src)
    while i < len(src):
        if src[i:].strip() == "":
            break
        m = _TOKEN.match(src, i)
        if not m or m.end() == i:
            raise ValueError(f"{what}: cannot read {src!r} (numbers, names, + - * / %, comparisons, and or not, ( ))")
        toks.append(m.group(1) or m.group(2) or m.group(3))
        i = m.end()
    p = [0]

    def peek():
        return toks[p[0]] if p[0] < len(toks) else None

    def take(t):
        if peek() == t:
            p[0] += 1
            return True
        return False

    def atom():
        t = peek()
        if t is None:
            raise ValueError(f"{what}: {src!r} ends too soon")
        p[0] += 1
        if re.fullmatch(r"\d+\.?\d*", t):
            return ("num", float(t) if "." in t else int(t))
        if t in ("true", "false"):
            return ("num", t == "true")
        if t == "(":
            e = expr()
            if not take(")"):
                raise ValueError(f"{what}: a ( in {src!r} is not closed")
            return e
        if t in FUNCS and take("("):
            args = [expr()]
            while take(","):
                args.append(expr())
            if not take(")"):
                raise ValueError(f"{what}: {t}( in {src!r} is not closed")
            return ("call", t, args)
        if not re.fullmatch(r"[A-Za-z_]\w*", t) or t in WORDS:
            raise ValueError(f"{what}: unexpected {t!r} in {src!r}")
        return ("name", t)

    def unary():
        if take("-"):
            return ("neg", unary())
        if take("not"):
            return ("not", unary())
        return atom()

    def level(inner, ops):
        def f():
            a = inner()
            while peek() in ops:
                op = toks[p[0]]
                p[0] += 1
                a = (op, a, inner())
            return a
        return f

    prod = level(unary, {"*", "/", "%"})
    total = level(prod, {"+", "-"})

    def cmp():
        a = total()
        if peek() in ("==", "!=", "<", "<=", ">", ">="):
            op = toks[p[0]]
            p[0] += 1
            return (op, a, total())
        return a

    conj = level(cmp, {"and"})
    expr = level(conj, {"or"})
    tree = expr()
    if p[0] < len(toks):
        raise ValueError(f"{what}: unexpected {toks[p[0]]!r} in {src!r}")
    return tree


def _names(tree):
    if tree[0] == "name":
        return {tree[1]}
    if tree[0] == "num":
        return set()
    if tree[0] == "call":
        return set().union(*map(_names, tree[2]))
    return set().union(*map(_names, tree[1:]))


def expr_names(src, what):
    """The names an expression reads (raises ValueError when screen.lua could not read it)."""
    return _names(parse(src, what))


def _n(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else (1 if v is True else 0)


def _eq(a, b):
    return isinstance(a, bool) == isinstance(b, bool) and a == b


_ARITH = {"+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b,
          "/": lambda a, b: 0 if b == 0 else a / b, "%": lambda a, b: 0 if b == 0 else a % b}
_CMP = {"==": _eq, "!=": lambda a, b: not _eq(a, b), "<": lambda a, b: _n(a) < _n(b),
        "<=": lambda a, b: _n(a) <= _n(b), ">": lambda a, b: _n(a) > _n(b), ">=": lambda a, b: _n(a) >= _n(b)}
def _clock(x):
    s = max(0, math.ceil(x))
    return "%d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60) if s >= 3600 else "%d:%02d" % (s // 60, s % 60)


def _ago(m):
    """Minutes as how long ago, short: "5 min", "3 h", "2 d"; "-" for none (a log's key_last of -1)."""
    m = math.floor(m)
    if m < 0:
        return "-"
    return f"{m} min" if m < 60 else f"{m // 60} h" if m < 1440 else f"{m // 1440} d"


_FN = {"min": min, "max": max, "floor": math.floor, "abs": abs, "round": lambda x: math.floor(x + 0.5),
       "clock": _clock, "ago": _ago}


def evaluate(src, state):
    """An expression's value in `state`, as screen.lua's S.eval gives it (a number stays itself)."""
    tree = src if isinstance(src, tuple) else ("num", src) if not isinstance(src, str) else parse(src, "expression")
    kind = tree[0]
    if kind == "num":
        return tree[1]
    if kind == "name":
        v = state.get(tree[1])
        return 0 if v is None else v
    if kind == "call":
        return _FN[tree[1]](*(_n(evaluate(a, state)) for a in tree[2]))
    if kind == "neg":
        return -_n(evaluate(tree[1], state))
    if kind == "not":
        v = evaluate(tree[1], state)
        return v is False or v is None              # (Lua's not: 0 is true)
    a = evaluate(tree[1], state)
    if kind in ("and", "or"):                       # (Lua's: only false is false; they give an operand)
        falsy = a is False or a is None
        return (a if falsy else evaluate(tree[2], state)) if kind == "and" else (evaluate(tree[2], state) if falsy else a)
    b = evaluate(tree[2], state)
    return _CMP[kind](a, b) if kind in _CMP else _ARITH[kind](_n(a), _n(b))


def text_of(v):
    """A value as screen.lua's S.text writes it: whole numbers without a point, others to two places."""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if not isinstance(v, (int, float)):
        return str(v)
    if v == math.floor(v) and abs(v) < 1e15:
        return "%d" % v
    return ("%.2f" % v).rstrip("0").rstrip(".")


def fill(text, state):
    """text with each {expression} replaced by its value in state, as screen.lua's S.fmt does."""
    return re.sub(r"\{(.*?)\}", lambda m: text_of(evaluate(m.group(1), state)), text)


def state_of(app, data, today=None):
    """A data app's state as its expressions read it, from what it saved (the badge's data@: {key: text},
    decoded as screen.lua decodes it): its names, and key_done / key_total for each checklist. Saved on
    an earlier day than today ("YYYY-MM-DD", the Mac's by default) and not opened since, its daily names
    are read as they start, and the saved day as the last day kept: as screen.lua will on opening."""
    today = today or time.strftime("%Y-%m-%d")
    if data.get(".day") and data[".day"] != today and app.get("daily"):
        data = dict(data)
        kept = sorted(app.get("history") or {})
        if kept:                                     # (S.record: the day that ended joins the days kept)
            line = " ".join([data[".day"]] + [str(data.get(h, (app.get("state") or {}).get(h))).lower() for h in kept])
            data[".h"] = (str(data.get(".h") or "").strip() + "\n" + line).strip()
        opened = {r.get("key") for r in all_rows(app) if r.get("open") is True}
        for name in app["daily"]:
            if name in opened and data.get(name) is not None:     # (an open list: its items stay, none done)
                data[name] = "\n".join("-" + line[1:] for line in str(data[name]).split("\n") if line[1:])
            else:
                data.pop(name, None)
    st = {}
    for name, first in (app.get("state") or {}).items():
        v = data.get(name)
        if v in ("true", "false"):
            st[name] = v == "true"
        else:
            try:
                st[name] = int(v) if re.fullmatch(r"-?\d+", str(v)) else float(v)
            except (TypeError, ValueError):
                st[name] = first
    for r in all_rows(app):
        if isinstance(r, dict) and "checks" in r and isinstance(r.get("key"), str) and r.get("open") is True:
            raw = data.get(r["key"])                   # ("+milk" done, "-eggs" to do; nothing saved: its seeds)
            marks = ([line[0] for line in str(raw).split("\n") if line[:1] in ("+", "-") and line[1:]]
                     if raw is not None else ["-"] * len(r["checks"]))
            st[r["key"] + "_done"], st[r["key"] + "_total"] = marks.count("+"), len(marks)
        elif isinstance(r, dict) and "checks" in r and isinstance(r.get("key"), str):
            done = set(str(data.get(r["key"]) or "").split("\n"))
            st[r["key"] + "_done"] = sum(1 for item in r["checks"] if item in done)
            st[r["key"] + "_total"] = len(r["checks"])
        if isinstance(r, dict) and "cards" in r and isinstance(r.get("key"), str):
            m = re.match(r"(\d+),(\d+),[01]\|", str(data.get(r["key"]) or ""))
            total = len(r["cards"])
            at, known = (int(m.group(1)), int(m.group(2))) if m else (1, 0)
            st.update({r["key"] + "_at": min(at, total), r["key"] + "_total": total, r["key"] + "_known": known,
                       r["key"] + "_done": at > total})
        if isinstance(r, dict) and isinstance(r.get("log"), str):     # ("YYYY-MM-DD HH:MM text" a line)
            lines = [line for line in str(data.get(r["log"]) or "").split("\n") if line.strip()]
            days = [line[:10] for line in lines]
            st[r["log"] + "_today"], st[r["log"] + "_total"] = days.count(today), len(days)
            if r["log"] + "_last" not in (app.get("state") or {}):       # (an older app's own name wins)
                st[r["log"] + "_last"] = _minutes_since(lines)
    for t in app.get("timers") or {}:
        st[t + "_running"] = False                  # (a timer waits while its app is closed)
    names = sorted(app.get("history") or {})
    last = (str(data.get(".h") or "").strip().split("\n") or [""])[-1].split()[1:]
    for i, h in enumerate(names):                    # (screen.lua's .h: "YYYY-MM-DD v1 v2 ...", sorted names)
        v = last[i] if i < len(last) else None
        st[h + "_yesterday"] = (v == "true" if v in ("true", "false") else
                                (float(v) if v and re.fullmatch(r"-?\d+(\.\d+)?", v) else (app.get("state") or {}).get(h)))
        if isinstance(st[h + "_yesterday"], float) and st[h + "_yesterday"].is_integer():
            st[h + "_yesterday"] = int(st[h + "_yesterday"])
    return st


def _minutes_since(lines):
    """A log's key_last: whole minutes since its newest stamped entry (its lines, oldest first), -1 for none."""
    for line in reversed(lines):
        try:
            t = time.mktime(time.strptime(line[:16], "%Y-%m-%d %H:%M"))
        except ValueError:
            continue
        return max(0, int((time.time() - t) // 60))
    return -1


def _decoded(v, first=None):
    if v in ("true", "false"):
        return v == "true"
    try:
        n = float(v)
    except (TypeError, ValueError):
        return first
    return int(n) if n.is_integer() else n


def runs(app, data, today=None):
    """How each habit has gone, for Jarvis to notice (notice.py): for each dots row of days ({dots:
    "minutes >= goal"}), whether it held on each day before today back to the first day kept (oldest
    first, up to yesterday), and whether it holds today so far (None: today not begun). A day the app
    was not opened is a day its daily names stayed at their start. [{when, days, today}]."""
    today = today or time.strftime("%Y-%m-%d")
    history, state = app.get("history") or {}, app.get("state") or {}
    whens = [r["dots"] for r in all_rows(app) if isinstance(r.get("dots"), str)]
    if not history or not whens:
        return []
    names, kept = sorted(history), {}
    for line in str(data.get(".h") or "").split("\n"):
        parts = line.split()
        if parts and re.fullmatch(r"\d{4}-\d{2}-\d{2}", parts[0]):
            kept[parts[0]] = {n: _decoded(v, state.get(n)) for n, v in zip(names, parts[1:])}
    now = state_of(app, data, today)
    if data.get(".day") and data[".day"] != today:           # (the saved day ended: it is a day kept)
        kept[data[".day"]] = {n: _decoded(data.get(n), state.get(n)) for n in names}
    if not kept:
        return []
    first, daily = min(kept), set(app.get("daily") or ())
    days, day = [], time.strptime(today, "%Y-%m-%d")
    t = time.mktime(day) - 43200                             # (noon the day before: safe across clock changes)
    while len(days) < max(history.values()):
        d = time.strftime("%Y-%m-%d", time.localtime(t))
        if d < first:
            break
        days.append(d)
        t -= 86400
    out = []
    for when in whens:
        held = []
        for d in days:                                       # (yesterday first)
            values = kept.get(d) or {n: state[n] for n in names if n in daily and n in state}
            v = evaluate(when, {**now, **values})
            held.append(v is not False and v is not None)
        if not held:
            continue
        v = evaluate(when, now) if data.get(".day") == today else None
        out.append({"when": when, "days": held[::-1], "today": None if v is None else (v is not False)})
    return out


def log_entries(app, data, most=6):
    """A data app's logs, for the status note: {"key (newest)": "12-14 09:29 coffee; ..."}, the newest
    `most` entries of each, oldest first (from the badge's data@: "YYYY-MM-DD HH:MM text" a line)."""
    out = {}
    for key in dict.fromkeys(r["log"] for r in all_rows(app) if isinstance(r.get("log"), str)):
        lines = [line[5:] if line[:1].isdigit() else line for line in str(data.get(key) or "").split("\n") if line.strip()]
        if lines:
            out[f"{key} (newest)"] = "; ".join(lines[-most:])
    return out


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
