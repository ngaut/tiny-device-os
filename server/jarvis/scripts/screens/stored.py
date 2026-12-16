"""A data app's stored state as its expressions read it (screen.lua's derive), how its habits went, and
its logs' newest entries: worked out on the Mac from the badge's data.
"""
import re
import time

from .expressions import evaluate
from .rows import all_rows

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
