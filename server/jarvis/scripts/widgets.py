"""badge_show and badge_ask: Jarvis's own cards, timers, lists and questions on the badge."""
import asyncio
import contextlib
import json
import logging
import re
import time
from pathlib import Path


from .. import protocol as P

log = logging.getLogger("jarvis.scripts")

# ---------------------------------------------------------------- badge_show: widgets on the badge
# Jarvis puts something on the badge at once, without writing a program: the system shell draws it
# (shell.lua, with ui.lua).
WIDGETS = ("card", "countdown", "counter", "list", "progress", "clear")
COLORS = ("white", "red", "green", "blue", "yellow", "orange", "cyan", "magenta", "purple", "pink", "gray")
# Generated from the actual font cmap/bitmaps, never a list of application labels.
# Keep this manifest paired with the kernel interface required above.
BADGE_GLYPHS = frozenset((Path(__file__).parent.with_name("data") / "badge_builtin16.txt").read_text(encoding="utf-8").rstrip("\n"))
_widget_ids = __import__("itertools").count(1)


def undrawable(text):
    return sorted({c for c in text if not (" " <= c <= "~") and c not in BADGE_GLYPHS})


def _num(args, key, lo, hi, default=None):
    v = args.get(key, default)
    if v is None:
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number")
    if not lo <= v <= hi:
        raise ValueError(f"{key} must be {lo}..{hi}")
    return int(v) if v == int(v) else v


def widget_of(args):
    """The widget badge_show's arguments describe (raises ValueError)."""
    kind = args.get("kind")
    if kind not in WIDGETS:
        raise ValueError(f"kind is one of {', '.join(WIDGETS)}")
    w = {"kind": kind}
    if kind == "clear":
        return w
    title = str(args.get("title") or "").strip()[:40]
    text = str(args.get("text") or "").strip()[:300]
    items = args.get("items") or []
    if isinstance(items, str):
        items = [i for i in re.split(r"[\n;]+", items) if i.strip()]
    items = [str(i).strip()[:40] for i in items][:8]
    bad = undrawable(title + text + "".join(items))
    if bad:
        raise ValueError(f"the badge's installed font cannot draw {''.join(bad[:12])}; "
                         "those characters need additional font coverage")
    for k, v in (("title", title), ("text", text)):
        if v:
            w[k] = v
    if items:
        w["items"] = items
    color = args.get("color")
    if color:
        if color not in COLORS:
            raise ValueError(f"color is one of {', '.join(COLORS)}")
        w["color"] = color
    if kind == "countdown":
        w["seconds"] = _num(args, "seconds", 1, 86400)
        if w["seconds"] is None:
            raise ValueError("a countdown needs seconds")
        say = str(args.get("say_at_end") or "").strip()[:200]
        if say:
            w["say"] = say
    if kind in ("counter", "progress"):
        w["value"] = _num(args, "value", -1e9, 1e9, 0)
    if kind == "progress":
        w["max"] = _num(args, "max", 1e-9, 1e9, 100)
    if kind == "card" and not (title or text):
        raise ValueError("a card needs a title or text")
    if kind == "list" and not items:
        raise ValueError("a list needs items")
    secs = _num(args, "for_seconds", 1, 86400)
    if secs:
        w["for_seconds"] = secs
    return w


# ---------------------------------------------------------------- badge_ask: ask, wait for the answers
ASK_WAIT = 180                      # seconds for all the answers


def _units(s):
    """How wide text is on the badge: a letter 1 (8 px), a Chinese character 2 (16 px)."""
    return sum(1 if ord(c) < 128 else 2 for c in s)


def questions_of(args):
    """badge_ask's questions, checked (raises ValueError)."""
    qs = args.get("questions")
    if not isinstance(qs, list) or not 1 <= len(qs) <= 4:
        raise ValueError("questions: a list of 1 to 4")
    out = []
    for q in qs:
        if not isinstance(q, dict):
            raise ValueError("each question is {question, options, recommended, multi_select}")
        text = str(q.get("question") or "").strip()
        opts = q.get("options")
        if isinstance(opts, str):
            opts = re.split(r"[\n;/,]+", opts)
        opts = [str(o).strip() for o in (opts if isinstance(opts, list) else []) if str(o).strip()]
        if not text or _units(text) > 36:
            raise ValueError(f"a question is 1 to 18 Chinese characters or 36 letters: {text!r}")
        if not 2 <= len(opts) <= 4 or len(set(opts)) != len(opts):
            raise ValueError(f"{text!r} needs 2 to 4 different options")
        long = [o for o in opts if _units(o) > 18]
        if long:
            raise ValueError(f"options are at most 9 Chinese characters or 18 letters: {long}")
        bad = undrawable(text + "".join(opts))
        if bad:
            raise ValueError(f"the badge's screen cannot draw {''.join(bad[:12])}: say it with other words")
        multi = q.get("multi_select") in (True, "true", "True")
        rec = q.get("recommended")
        out.append({"question": text, "options": opts, "multi": multi,
                    "rec": opts.index(rec) + 1 if rec in opts else None})
    return out


class Asking:
    """The questions badge_ask is waiting on: one page each on the badge; a tap on an option (the
    badge's "ask_answer") or what the wearer says or types instead answers the page showing."""

    def __init__(self, questions):
        self.questions, self.answers, self.widget_id = questions, [], None
        self.came = asyncio.Queue()

    def tapped(self, d):
        """ask_answer from the badge: taken when it is for the page showing and names its options."""
        q = self.questions[len(self.answers)] if len(self.answers) < len(self.questions) else None
        picked = d.get("picked")
        picked = [] if picked == {} else picked          # (an empty Lua table is an object in JSON)
        if (q and d.get("id") == self.widget_id and isinstance(picked, list) and all(p in q["options"] for p in picked)
                and (len(picked) == 1 or q["multi"]) and len(set(picked)) == len(picked)):
            self.came.put_nowait({"picked": picked})
        else:
            log.warning("badge_ask: an answer that is not for this question: %s", json.dumps(d, ensure_ascii=False)[:200])

    def said(self, text):
        if text.strip():
            self.came.put_nowait({"said": text.strip()})


async def ask(hv, args):
    """badge_ask: show the questions one at a time on the badge and wait for their answers."""
    sess = _home_node(hv)
    if sess is None:
        return {"ok": False, "error": "the badge is not connected"}
    try:
        qs = questions_of(args if isinstance(args, dict) else {})
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    zh = any(_units(c) == 2 for q in qs for c in q["question"])
    a = sess.asking = Asking(qs)
    end = time.monotonic() + ASK_WAIT
    try:
        while len(a.answers) < len(qs):
            q = qs[len(a.answers)]
            a.widget_id = next(_widget_ids)
            w = {"kind": "ask", "id": a.widget_id, "question": q["question"], "options": q["options"],
                 "multi": q["multi"], "hint": "按住说别的" if zh else "Hold to talk", "ok": "好" if zh else "OK"}
            if q["rec"]:
                w["rec"] = q["rec"]
            if len(qs) > 1:
                w["page"] = f"{len(a.answers) + 1}/{len(qs)}"
            await _shell_ready(sess)
            await sess.send(P.SHELL_MSG, data={"widget": w})
            sess.widget = dict(w, shown_at=time.time())
            if hasattr(hv, "sess"):                   # waiting for the wearer (after a spoken answer, too)
                await hv.sess.set_phase("idle")
            try:
                got = await asyncio.wait_for(a.came.get(), max(0.1, end - time.monotonic()))
            except TimeoutError:
                return {"ok": True, "answers": a.answers, "timeout": True,
                        "unanswered": [q["question"] for q in qs[len(a.answers):]],
                        "note": f"no answer for {ASK_WAIT // 60} minutes"}
            if got is None:
                return {"ok": True, "cancelled": True, "answers": a.answers,
                        "note": "The question was dismissed. Do not ask again."}
            a.answers.append({"question": q["question"], **got})
            log.info("badge: badge_ask answer %s", json.dumps(a.answers[-1], ensure_ascii=False))
        return {"ok": True, "answers": a.answers}
    finally:
        sess.asking = None
        if sess.widget and sess.widget.get("kind") == "ask":
            sess.widget = None
            with contextlib.suppress(Exception):
                await sess.send(P.SHELL_MSG, data={"widget": {"kind": "clear", "id": next(_widget_ids)}})


def _home_node(hv):
    return hv.sess


SHELL_WAIT = 5.0                    # a shell starting again (new libraries): this long for its shell_started


async def _shell_ready(sess):
    """Wait while the badge's shell starts again: a widget sent then would be lost."""
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(sess.shell_up.wait(), SHELL_WAIT)


async def show(hv, args):
    """badge_show: put a widget on the badge's screen (the system shell shows it), or clear it."""
    sess = _home_node(hv)
    if sess is None:
        return {"ok": False, "error": "the badge is not connected"}
    try:
        w = widget_of(args if isinstance(args, dict) else {})
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    w["id"] = next(_widget_ids)
    await _shell_ready(sess)
    await sess.send(P.SHELL_MSG, data={"widget": w})
    sess.widget = None if w["kind"] == "clear" else dict(w, shown_at=time.time())
    log.info("badge: badge_show %s", json.dumps(w, ensure_ascii=False)[:200])
    return {"ok": True, "shown": w["kind"]}


def widget_status(sess):
    """For the status note: what badge_show put on the screen, or ""."""
    w = sess.widget
    if not w or w["kind"] == "ask":                # (asked in the turn going on)
        return ""
    what = f"{w['kind']}" + (f" '{w['title']}'" if w.get("title") else "")
    if w["kind"] == "countdown":
        left = w["seconds"] - (time.time() - w["shown_at"])
        if w.get("done") or left <= 0:
            return f"the badge shows a finished {what}"
        return f"the badge shows a {what}, {int(left) // 60}:{int(left) % 60:02d} left"
    if w["kind"] in ("counter", "progress"):
        return f"the badge shows a {what} at {w['value']}" + (f" of {w['max']}" if w["kind"] == "progress" else "")
    return f"the badge shows a {what}"


def reshow(sess):
    """The shell started again (shell_started: it shows nothing yet): put the widget back."""
    w = sess.widget
    if not w:
        return
    again = {k: v for k, v in w.items() if k not in ("shown_at", "done")}
    if w["kind"] == "countdown":
        left = w["seconds"] - (time.time() - w["shown_at"])
        if left < 1 or w.get("done"):
            sess.widget = None
            return
        again.update(seconds=round(left), total=w["seconds"])
    task = asyncio.create_task(sess.send(P.SHELL_MSG, data={"widget": again}))
    sess.__dict__.setdefault("bg_tasks", set()).add(task)
    task.add_done_callback(sess.bg_tasks.discard)
