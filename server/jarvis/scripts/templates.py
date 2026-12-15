"""App templates: ready-made apps with behaviour a data app (badge_app) cannot yet express, a timer and
flashcards, between Jarvis's data apps and a program the model writes (badge_program). A template is a finished app (<scripts_dir>/templates/<name>.lua) whose
`local P = {} -- PARAMS` line Jarvis replaces with the parameters the model chose; it installs at once
as an ordinary Kept app, passes the badge's check like every app, and needs no permission. Later edits
go through badge_program like any app's (its intent keeps the request and the parameters).

TEMPLATES says what each takes; render() checks the parameters and returns the app's code.
"""
import json
import re
import secrets
from pathlib import Path

from .screens import lua as _lua

TITLE = 40          # characters

# name: (what it is for, the parameters it takes and how they are checked)
TEMPLATES = {
    "timer": ("A countdown timer with up to four presets in minutes, start, pause, reset and an alarm.",
              {"presets": ("numbers", 1, 4, 1, 600)}),
    "flashcards": ("Up to 50 cards: the front, tap to see the back, then Known or Again.",
                   {"cards": ("pairs", 1, 50, 120)}),
}


def describe():
    """One line per template, for the tool's description."""
    return " ".join(f"{name}: {what}" for name, (what, _) in TEMPLATES.items())


def _text(v, limit, what):
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{what} must be text")
    v = " ".join(v.split())
    if len(v) > limit:
        raise ValueError(f"{what} is at most {limit} characters")
    return v


def check(name, params):
    """The template's parameters, checked and normalized; ValueError says what is wrong."""
    if name not in TEMPLATES:
        raise ValueError(f"template is one of {', '.join(TEMPLATES)}")
    params = params if isinstance(params, dict) else {}
    out = {"language": "zh" if params.get("language") == "zh" else "en"}   # the labels: English or Chinese
    for key, rule in TEMPLATES[name][1].items():
        kind, v = rule[0], params.get(key)
        lo, hi = rule[1], rule[2]
        if not isinstance(v, list) or not lo <= len(v) <= hi:
            raise ValueError(f"{key} is a list of {lo} to {hi}")
        if kind == "numbers":
            if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not rule[3] <= x <= rule[4] for x in v):
                raise ValueError(f"{key}: whole numbers from {rule[3]} to {rule[4]}")
            out[key] = [int(x) for x in v]
        elif kind == "pairs":
            pairs = []
            for x in v:
                if not isinstance(x, (list, tuple)) or len(x) != 2:
                    raise ValueError(f"each of {key} is [front, back]")
                pairs.append([_text(x[0], rule[3], "a front"), _text(x[1], rule[3], "a back")])
            out[key] = pairs
    return out


def render(folder, name, title, params, app_id=None):
    """The template `name` filled with `params`, as a Jarvis app titled `title`: its code."""
    params = check(name, params)
    title = _text(title, TITLE, "title")
    source = (Path(folder) / f"{name}.lua").read_text(encoding="utf-8")
    line = re.search(r"^local P = \{\} -- PARAMS.*$", source, re.M)
    if not line:
        raise ValueError(f"template {name} has no PARAMS line")
    filled = source[:line.start()] + f"local P = {_lua(dict(title=title, **params))}" + source[line.end():]
    return f"-- jarvis-app {app_id or secrets.token_hex(16)} {title}\n" + filled


def as_words(request, name, params):
    """The ask an app from a template keeps as its intent (vault.py): the request and what filled it."""
    return f"{request} (template {name}: {json.dumps(params, ensure_ascii=False)})"


async def install(hv, request, name, title, params):
    """badge_template: the app from template `name` installed on the badge as a new Kept app, at once."""
    from .. import vault
    from . import install as inst, writer
    try:
        code = render(Path(inst._dir(hv.ctx)) / "templates", name, title, params)   # (it checks them)
        params = check(name, params)
    except (ValueError, OSError) as e:
        return {"ok": False, "error": str(e)}
    why = inst.check(code) or writer.lint(code, set(), writer.program_libraries(hv.ctx))
    if why:
        return {"ok": False, "error": f"template {name}: {why}"}
    a = await writer.aim(hv, "create")
    if isinstance(a, dict):
        return a
    err = await writer.place(a, code)
    if err:
        return {"ok": False, "error": inst.brief(err), "retryable": err not in (writer.LOCAL_APP_ACTIVE, inst.APP_CHANGED)}
    vault.remember_ask(hv.ctx, code, "create", as_words(request, name, params), "static", set())
    return {"ok": True, "done": f"“{title}” is on the badge and in Kept"}
