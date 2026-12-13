"""What the badge's Lua scripts may do through Jarvis: permissions, granted by the user.

A script (one Jarvis wrote, or one sent through the admin API) gets nothing that reaches beyond the
badge unless it was granted. Four permissions:

    internet    fetch(), picture(<url>)
    speak       say(): Jarvis's voice says the program's words
    converse    tell(): a conversation turn, which may use only the tools the program's own
                permissions allow (never programs, permissions or standing instructions)
    commands    command(): new voice commands for Jarvis

Free: what stays on the badge (screen, sound, touch, motion, timers), ask() (the local model,
no tools), send(), status(), clock(), and remember() / recall(), the apps' shared memory (memory.py,
namespace apps; never what Jarvis keeps of the user).

Who grants:
    - a program Jarvis writes: what the wearer asked for (badge_program's allow, taken only in a
      turn the wearer started, not one a program or a standing instruction started), on top of what
      the program it replaces had;
    - more for the running program (badge_permissions grant): Jarvis asks, and the wearer's next
      words grant it only if they are a plain yes (confirm(); decided here, not by the model);
    - the admin API (local only): everything, unless the request names less;
    - a program file edited by hand on the Mac (badge_scripts/badge.lua, a program
      Jarvis has no record of): everything, as the Mac is the owner's. This also covers programs
      from before permissions existed.
The wearer can take any of it back (badge_permissions).

Stored in server.grants_file (grants.json): programs by the SHA-256 of their code (a new program
starts from its own grant). Enforced here on the Mac (scripts._do, tools.execute,
turn.run_turn): everything a program can reach beyond the badge goes through Jarvis.
"""
import contextvars
import hashlib
import json
import logging
import re
import time
from pathlib import Path

log = logging.getLogger("jarvis.grants")

PERMS = ("internet", "speak", "converse", "commands")
PERM_TOOLS = {}                       # (tools a permission opens to a script's own turns: none now)
FREE_TOOLS = {"status_get", "time_now", "badge_show", "badge_ask", "standing_list"}
# Never in a turn a program started: they change what runs, or what may.
ADMIN_TOOLS = {"badge_program", "app_restore", "badge_permissions", "standing_add", "standing_remove"}
# Only in a turn the wearer started (not a program's, not a standing instruction's): what Jarvis
# keeps of the user (memory.py), so nothing but the wearer's own words reads or changes it.
WEARER_TOOLS = {"memory_remember", "memory_recall", "memory_forget"}
KEEP_PROGRAMS = 64

# Who started the turn (or the program call) running now: ("wearer" | "standing" | "program", allowed).
origin = contextvars.ContextVar("jarvis_origin", default=("wearer", frozenset(PERMS)))


def _path(ctx):
    return Path(ctx["cfg"]["server"].get("grants_file") or "grants.json")


def _load(ctx):
    if "grants" in ctx:
        return ctx["grants"]
    p = _path(ctx)
    try:
        g = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(g, dict):
            raise ValueError
    except FileNotFoundError:
        g = None
    except (OSError, ValueError):
        log.warning("%s is not readable: no program has any permission until it is fixed or removed", p)
        g = {"programs": {}, "broken": True}
    if g is None:
        g = {"programs": {}}
    g.setdefault("programs", {})
    ctx["grants"] = g
    return g


def _save(ctx):
    g = ctx["grants"]
    if g.get("broken"):
        return                                       # (never over a file we could not read)
    progs = g["programs"]
    from . import scripts
    current = {_sha(scripts.wanted(ctx))}            # never the record of the program the badge has now
    for k in [k for k in sorted(progs, key=lambda k: progs[k].get("t", 0)) if k not in current
              and not (scripts.path_for(ctx).parent / ".revisions" / k).is_file()][:-KEEP_PROGRAMS]:
        progs.pop(k)
    p = _path(ctx)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(g, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(p)


def _sha(code):
    return hashlib.sha256((code or "").encode()).hexdigest()


def clean(perms):
    """Known permissions only, in order."""
    want = set(perms or [])
    return [p for p in PERMS if p in want]


# ---------------------------------------------------------------- what a program may do
def recorded(ctx, code):
    """What the program `code` was granted: its record; None if it has none."""
    if not code:
        return set()
    return of_digest(ctx, _sha(code))


def of_digest(ctx, digest):
    """What the program whose code has SHA-256 `digest` was granted; None if it has no record."""
    rec = _load(ctx)["programs"].get(digest)
    return set(rec.get("allow", [])) if rec is not None else None


def of_code(ctx, code, owner_file=None):
    """What the program `code` may do. owner_file: the badge's program file on the Mac; that file,
    with no record, is the owner's own: everything (not while grants.json is unreadable: then its
    records are unknown, and a restricted program would get everything)."""
    got = recorded(ctx, code)
    if got is not None:
        return got
    from .scripts import APP_HEADER
    if APP_HEADER.match(code):
        return set()  # Generated revisions require an explicit grant record.
    owners = owner_file is not None and code == owner_file and not _load(ctx).get("broken")
    return set(PERMS) if owners else set()


def running(ctx, sess):
    """What the program the badge runs now may do: nothing when Jarvis does not know it."""
    code = (getattr(sess, "programs", None) or {}).get(getattr(sess, "script_hash", None))
    if code is None:
        return set()
    from . import scripts
    return of_code(ctx, code, scripts.wanted(ctx))


# ---------------------------------------------------------------- granting
def wearer_turn():
    return origin.get()[0] == "wearer"


def set_program(ctx, code, allow, node=""):
    g = _load(ctx)
    g["programs"][_sha(code)] = {"allow": clean(allow), "node": node, "t": time.time()}
    _save(ctx)


# A grant the wearer is asked to confirm: Jarvis says what the program wants, and only
# the wearer's next words, if they are a plain yes, grant it. Decided here, not by the model, so
# text a program passed on cannot talk Jarvis into granting.
_YES_WORD = (r"(yes|yeah|yep|sure|ok|okay|go ahead|do it|allow it|allow|fine|是|是的|对|好|好的|好吧|可以|行|同意|"
             r"允许|没问题|嗯|给它|给吧)")
YES = re.compile(rf"\s*{_YES_WORD}([\s,.!。！，~]*{_YES_WORD})?[\s,.!。！，~]*(please|jarvis|贾维斯|吧|呀|的)?[\s.!。！]*", re.I)
CONFIRM_S = 120


def ask(ctx, code, perms):
    """Ask the user for perms for the program `code`: until their next words."""
    ctx["pending_grant"] = {"code": code, "perms": clean(perms), "t": time.time()}


def confirm(ctx, text):
    """At the start of the wearer's turn: grant what was asked if their words are a yes. A line for
    the model about it, or None when nothing was pending."""
    p = ctx.pop("pending_grant", None)
    if not p or time.time() - p["t"] > CONFIRM_S:
        return None
    who = "the badge's program"
    if not YES.fullmatch(text or ""):
        return f"The user did not grant {who} {', '.join(p['perms'])} (no plain yes): nothing was granted."
    set_program(ctx, p["code"], of_code(ctx, p["code"], p["code"]) | set(p["perms"]))
    log.info("the user granted %s %s", who, ", ".join(p["perms"]))
    return f"The user just said yes: {who} may now use {', '.join(p['perms'])}."


def revoke(ctx, code, perms):
    """Take perms back from the program `code` (the badge's file). Returns what it may still do."""
    left = clean(of_code(ctx, code, code) - set(perms))
    set_program(ctx, code, left)
    return set(left)


def tools_for(allowed):
    """The tools a turn a program started may use (its commands aside: tool_ok)."""
    out = set(FREE_TOOLS)
    for p in allowed:
        out |= PERM_TOOLS.get(p, set())
    return out - ADMIN_TOOLS - WEARER_TOOLS


def tool_ok(name, allowed):
    """May a turn a program with `allowed` started use the tool `name`?"""
    if name.startswith("cmd_"):
        return "commands" in allowed
    return name in tools_for(allowed)


def needed(op, args):
    """The permission a program's call (script_call op, args) needs, or None."""
    if op == "tool":
        name = str(args.get("name", ""))
        return next((p for p, t in PERM_TOOLS.items() if name in t), None)
    if op == "picture":
        return "internet"                            # (a picture from the web: the badge has no camera)
    if op == "commands" and not args.get("list"):
        return None                                  # (none: every program says so when it comes online)
    return {"say": "speak", "turn": "converse", "fetch": "internet", "commands": "commands"}.get(op)
