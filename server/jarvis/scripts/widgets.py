"""badge_show and badge_ask: Jarvis's own screens and questions on the badge (the screens' rows and
pictures are checked in screens.py)."""
import asyncio
import contextlib
import json
import logging
import re
import time

from .. import protocol as P
from .screens import undrawable, units as _units, screen_of, countdown, describe  # noqa: F401 (re-exported)

log = logging.getLogger("jarvis.scripts")
_widget_ids = __import__("itertools").count(1)

# ---------------------------------------------------------------- badge_ask: ask, wait for the answers
ASK_WAIT = 180                      # seconds for all the answers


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


# The words on a question's screen besides the question: the model's, in the user's language.
WORDS = {"cancel": "its Cancel button", "sent": "shown once the answer is sent", "failed": "shown when sending "
         "failed, to tap again", "ok": "multi_select: the button that sends the choices", "any": "multi_select: "
         "that any number may be chosen"}


def words_of(words, multi):
    """badge_ask's words for its screen, checked (raises ValueError naming what is missing)."""
    words = words if isinstance(words, dict) else {}
    need = [k for k in WORDS if k not in ("ok", "any") or multi]
    missing = [k for k in need if not str(words.get(k) or "").strip()]
    if missing:
        raise ValueError("words: give the screen's words in the user's language: "
                         + "; ".join(f"{k} ({WORDS[k]})" for k in missing))
    out = {}
    for k in need:
        v = " ".join(str(words[k]).split())
        if _units(v) > (14 if k in ("cancel", "ok") else 26):
            raise ValueError(f"words: {k} is too long for the badge: {v!r}")
        bad = undrawable(v)
        if bad:
            raise ValueError(f"words: the badge's screen cannot draw {''.join(bad[:12])}")
        out[k] = v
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
        said = words_of(args.get("words"), any(q["multi"] for q in qs))
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    a = sess.asking = Asking(qs)
    end = time.monotonic() + ASK_WAIT
    try:
        while len(a.answers) < len(qs):
            q = qs[len(a.answers)]
            a.widget_id = next(_widget_ids)
            w = {"kind": "ask", "id": a.widget_id, "question": q["question"], "options": q["options"],
                 "multi": q["multi"], **said}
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


async def show(hv, args, keep=True):
    """badge_show: put a screen on the badge (the system shell shows it), or clear it. keep: it is the
    screen "keep it" keeps (False for Jarvis's own notes, as repair's)."""
    sess = _home_node(hv)
    if sess is None:
        return {"ok": False, "error": "the badge is not connected"}
    args = args if isinstance(args, dict) else {}
    if args.get("clear") is True:
        w = {"kind": "clear"}
    else:
        try:
            w = {"kind": "screen", **screen_of(args)}
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        c = countdown(w)
        if c:                          # (the shell's timer counts it: widgets.lua)
            w["seconds"] = c["seconds"]
            if c.get("say"):
                w["say"] = c["say"]
    w["id"] = next(_widget_ids)
    await _shell_ready(sess)
    await sess.send(P.SHELL_MSG, data={"widget": w})
    sess.widget = None if w["kind"] == "clear" else dict(w, shown_at=time.time())
    if keep and w["kind"] == "screen" and getattr(hv, "ctx", None) is not None:
        # What "keep it" keeps (badge_app keep), after it is tapped away or the badge reconnects.
        hv.ctx["screen"] = {k: v for k, v in args.items() if k != "for_seconds"}     # (checked again then)
    log.info("badge: badge_show %s", json.dumps(w, ensure_ascii=False)[:200])
    return {"ok": True, "shown": "cleared" if w["kind"] == "clear" else describe(w)}


def widget_status(sess):
    """For the status note: what badge_show put on the screen, or ""."""
    w = sess.widget
    if not w or w["kind"] == "ask":                # (asked in the turn going on)
        return ""
    what = describe(w)
    if "seconds" in w:
        left = w["seconds"] - (time.time() - w["shown_at"])
        if w.get("done") or left <= 0:
            return f"the badge shows {what}, its countdown finished"
        return f"the badge shows {what}, {int(left) // 60}:{int(left) % 60:02d} left"
    return f"the badge shows {what}"


def reshow(sess):
    """The shell started again (shell_started: it shows nothing yet): put the widget back."""
    w = sess.widget
    if not w:
        return
    again = {k: v for k, v in w.items() if k not in ("shown_at", "done")}
    if "seconds" in w:
        left = w["seconds"] - (time.time() - w["shown_at"])
        if left < 1 or w.get("done"):
            sess.widget = None
            return
        again.update(seconds=round(left), total=w.get("total", w["seconds"]))
    task = asyncio.create_task(sess.send(P.SHELL_MSG, data={"widget": again}))
    sess.__dict__.setdefault("bg_tasks", set()).add(task)
    task.add_done_callback(sess.bg_tasks.discard)
