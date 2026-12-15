"""badge_home: the lines Jarvis puts on the badge's Home, above the face. The model composes them for
the wearer (the day's water, the next reminder, a word for the morning): plain words, or words with
{expressions} read from a data app the wearer let Jarvis read ("{glasses}/{goal} glasses").

Jarvis fills them on the Mac, with no model turn (screens.fill over opening.state_by_title), and sends
the result to the shell, which keeps it in its own store and shows it offline and after a restart. A
line from an app is filled again when the wearer comes back Home from an app (they may have tapped in
it), when the shell starts again, and at the day's change (its daily names start again). A line whose
app cannot be read now is left out. Sending never wakes the screen: the shell shows it the next time
Home shows.
"""
import asyncio
import json
import logging
import os
import re
import time
from pathlib import Path

from . import protocol as P

log = logging.getLogger("jarvis.home")

LINES = 2                           # lines on Home (gestures.lua G.HOME_LINES)
UNITS = 22                          # in each (20 px, 220 px wide; a Chinese character 2, an {expression} 4)

SPECS = {
    "badge_home": {
        "cap": "script", "who": "wearer",
        "description": "Set what the badge's Home shows above the face, for the user, until changed: up to 2 "
                       "short lines, plain ('Pills at 9 pm') or live from a data app the user let you read "
                       "(app: its name; {expressions} read its names, as '{glasses}/{goal} glasses'), filled "
                       "again whenever it changes. For what they want to see at a glance. clear: true empties it.",
        "parameters": {"type": "object", "properties": {
            "lines": {"type": "array", "description": "1 or 2 lines, the first larger", "items": {
                "type": "object", "properties": {
                    "text": {"type": "string", "description": "up to 22 letters or 11 Chinese characters, an "
                             "{expression} counting 4"},
                    "app": {"type": "string", "description": "the data app whose names the text reads"},
                    "color": {"type": "string", "description": "white (the default), cyan, green, yellow, "
                              "orange, red, blue, purple, pink, gray or #rrggbb"}},
                "required": ["text"]}},
            "clear": {"type": "boolean"}}},
    },
}


class Home:
    """The lines (each {text, rgb, app?}), kept in a JSON file beside standing.json."""

    def __init__(self, path):
        self.path = Path(path)
        try:
            self.lines = json.loads(self.path.read_text(encoding="utf-8")).get("lines") or []
        except (OSError, ValueError):
            self.lines = []
        self.day = None                 # the day it was last filled on (its daily names start again after)

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"lines": self.lines}, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)


def store(ctx):
    if "home" not in ctx:
        ctx["home"] = Home(ctx["cfg"]["server"].get("home_file") or "home.json")
    return ctx["home"]


async def tool(hv, args):
    """badge_home: check the lines (each app's names, its consent), keep them, and show them."""
    from .scripts import opening, screens
    h = store(hv.ctx)
    if args.get("clear") is True:
        h.lines = []
    else:
        lines = args.get("lines")
        if not isinstance(lines, list) or not 1 <= len(lines) <= LINES:
            return {"ok": False, "error": f"lines is a list of 1 to {LINES} lines (or clear: true)"}
        out = []
        for i, line in enumerate(lines, 1):
            what = f"line {i}"
            if not isinstance(line, dict):
                return {"ok": False, "error": f"{what} is {{text, app, color}}"}
            names = re.findall(r"\{(.*?)\}", str(line.get("text") or ""))
            state, title = {}, None
            if line.get("app"):
                state, title = await opening.state_by_title(hv, line["app"])
                if state is None:
                    return title                                 # (which app, or ask to read it first)
            elif names:
                return {"ok": False, "error": f"{what}: an {{expression}} reads an app's names: give app"}
            try:
                for src in names:
                    unknown = sorted(screens.expr_names(src, what) - set(state))
                    if unknown:
                        raise ValueError(f"{what}: {', '.join(unknown)} is not one of {title}'s names "
                                         f"({', '.join(sorted(state))})")
                rules = screens._Rules(True, [n for n, v in state.items() if not isinstance(v, bool)],
                                       [n for n, v in state.items() if isinstance(v, bool)])
                text = rules.live(line.get("text"), f"{what} text", UNITS)      # (an {expression} counts 4)
                rgb = screens.color_of(line.get("color") or "white", f"{what} color")
            except ValueError as e:
                return {"ok": False, "error": str(e)}
            out.append({"text": text, "rgb": rgb, **({"app": title} if title else {})})
        h.lines = out
    h.save()
    shown = await refresh(hv.ctx, getattr(hv, "sess", None))
    if not h.lines:
        return {"ok": True, "done": "Home shows only the face now"}
    return {"ok": True, "done": "Home shows: " + " / ".join(shown) if shown is not None else
            "kept: the badge shows it when it is back online"}


async def refresh(ctx, sess):
    """Fill the lines and send them to the shell: the texts shown, or None when the badge is offline."""
    if sess is None or getattr(sess, "ws", None) is not None and sess.ws.closed:
        return None
    from .badge import Badge
    from .scripts import opening, screens
    h, out = store(ctx), []
    for line in h.lines:
        text = line["text"]
        if line.get("app"):
            state, said = await opening.state_by_title(Badge(ctx, sess), line["app"])
            if state is None:
                log.info("home: %s unreadable: %s", line["app"], said.get("error") or said.get("say"))
                continue
            text = screens.fill(text, state)
        out.append({"text": text, "rgb": line["rgb"]})
    h.day = time.strftime("%Y-%m-%d")
    await sess.send(P.SHELL_MSG, data={"home": out})
    return [x["text"] for x in out]


def _watches(ctx):
    return any(line.get("app") for line in store(ctx).lines)


def later(ctx, sess, why):
    """Fill again, in its own task, when what an app line reads may have changed (why: for the log)."""
    if not _watches(ctx):
        return

    async def run():
        try:
            await refresh(ctx, sess)
        except Exception:                                    # noqa: BLE001  (Home never breaks a session)
            log.exception("home: refresh (%s) failed", why)
    task = asyncio.create_task(run())
    ctx.setdefault("home_tasks", set()).add(task)
    task.add_done_callback(ctx["home_tasks"].discard)


async def tick(ctx, sess):
    """The day changed since the lines were filled: an app's daily names start again (the loop calls this)."""
    h = store(ctx)
    if sess is not None and _watches(ctx) and h.day and h.day != time.strftime("%Y-%m-%d"):
        await refresh(ctx, sess)


def status_line(hv):
    """For the live status note: what Home shows, as Jarvis set it."""
    lines = store(hv.ctx).lines
    if not lines:
        return ""
    return "Home shows (badge_home): " + " / ".join(
        line["text"] + (f" (from {line['app']})" if line.get("app") else "") for line in lines)
