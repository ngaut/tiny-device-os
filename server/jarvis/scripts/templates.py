"""App templates: the step of the ladder between Jarvis's cards (badge_show) and a program the model
writes (badge_program). A template is a finished app (<scripts_dir>/templates/<name>.lua) whose
`local P = {} -- PARAMS` line Jarvis replaces with the parameters the model chose; it installs at once
as an ordinary Kept app, passes the badge's check like every app, and needs no permission. Later edits
go through badge_program like any app's (its intent keeps the request and the parameters).

TEMPLATES says what each takes; render() checks the parameters and returns the app's code.
"""
import json
import re
import secrets
from pathlib import Path

TITLE = 40          # characters

# name: (what it is for, the parameters it takes and how they are checked)
TEMPLATES = {
    "timer": ("A countdown timer with up to four presets in minutes, start, pause, reset and an alarm.",
              {"presets": ("numbers", 1, 4, 1, 600)}),
    "checklist": ("A checklist of up to 20 items to tick off, kept on the badge, with Start over.",
                  {"items": ("texts", 1, 20, 60)}),
    "counter": ("One to four named counts with +1 and -1, kept on the badge, an optional goal, and "
                "optionally back to zero each day (daily).",
                {"counters": ("texts", 1, 4, 16), "goal": ("number?", 1, 100000), "daily": ("bool?",)}),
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
        if kind == "bool?":
            if v is None:
                continue
            if not isinstance(v, bool):
                raise ValueError(f"{key} is true or false")
            out[key] = v
            continue
        if kind == "number?":
            if v is None:
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not rule[1] <= v <= rule[2]:
                raise ValueError(f"{key} is a number from {rule[1]} to {rule[2]}")
            out[key] = int(v)
            continue
        lo, hi = rule[1], rule[2]
        if not isinstance(v, list) or not lo <= len(v) <= hi:
            raise ValueError(f"{key} is a list of {lo} to {hi}")
        if kind == "numbers":
            if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not rule[3] <= x <= rule[4] for x in v):
                raise ValueError(f"{key}: whole numbers from {rule[3]} to {rule[4]}")
            out[key] = [int(x) for x in v]
        elif kind == "texts":
            out[key] = [_text(x, rule[3], f"each of {key}") for x in v]
        elif kind == "pairs":
            pairs = []
            for x in v:
                if not isinstance(x, (list, tuple)) or len(x) != 2:
                    raise ValueError(f"each of {key} is [front, back]")
                pairs.append([_text(x[0], rule[3], "a front"), _text(x[1], rule[3], "a back")])
            out[key] = pairs
    return out


def _lua(v):
    """A JSON-like value as a Lua literal (strings escaped, so a parameter cannot become code)."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return '"' + "".join(c if c.isprintable() and c not in '"\\' else f"\\{ord(c):03d}" if ord(c) < 256
                             else c for c in v) + '"'
    if isinstance(v, list):
        return "{" + ", ".join(_lua(x) for x in v) + "}"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k} = {_lua(x)}" for k, x in v.items()) + "}"
    raise ValueError(f"cannot write {type(v).__name__} as Lua")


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
    from .. import grants, vault
    from . import install as inst, writer
    ctx, sess = hv.ctx, writer._target(hv)
    if sess is None or getattr(sess, "script_hash", None) is None:
        return {"ok": False, "error": "no badge that runs apps is online"}
    await inst.settled(sess)
    blocked = writer.program_blocked(sess, True)
    if blocked:
        return {"ok": False, "error": blocked, "retryable": False}
    try:
        params = check(name, params)
        code = render(Path(inst._dir(ctx)) / "templates", name, title, params)
    except (ValueError, OSError) as e:
        return {"ok": False, "error": str(e)}
    why = inst.check(code) or writer.lint(code, set(), writer.program_libraries(ctx))
    if why:
        return {"ok": False, "error": f"template {name}: {why}"}
    inst.remember_revision(ctx, code)
    grants.set_program(ctx, code, set(), "badge")
    target = (sess.script_hash, getattr(sess, "script_note", None))
    err = await inst.try_on(sess, ctx, code, target=target, command="new@" + (target[0] or ""))
    if err:
        return {"ok": False, "error": inst.brief(err)}
    vault.remember_ask(ctx, code, "create", as_words(request, name, params), "static", set())
    return {"ok": True, "done": f"“{title}” is on the badge and in Kept"}
