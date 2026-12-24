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
    - more for the running program (badge_permissions grant): Jarvis asks; the model judges whether
      the wearer's answer agrees and grants (allow()), held to having asked and to a later turn the
      wearer started;
    - the admin API (local only): everything, unless the request names less.
A program Jarvis has no record of may do nothing.
The wearer can take any of it back (badge_permissions).

What Jarvis may read of an app (its own saved data, app_data): nothing until the wearer agrees,
per app. Jarvis asks, and the model judges the wearer's answer (allow_read()); code holds it to
having asked about that app, and to the wearer's next turn, never the turn it asked in, so it cannot
ask and agree for them at once. "Stop reading it" takes it back. Only in a turn the wearer started.
Kept in grants.json under "readable", by the app's id (a Jarvis app, every version) or its digest.

Stored in server.grants_file (grants.json): programs by the SHA-256 of their code (a new program
starts from its own grant). Enforced here on the Mac (scripts._do, tools.execute,
turn.run_turn): everything a program can reach beyond the badge goes through Jarvis.
"""
import contextvars
import dataclasses
import hashlib
import json
import logging
import time
from pathlib import Path

log = logging.getLogger("jarvis.grants")

PERMS = ("internet", "speak", "converse", "commands")
# Which turns may use which tool is each tool's own "who" (tools.py): tools.FREE also in a turn a
# program started; tools.WEARER only in a turn the wearer started (what Jarvis keeps of the user, and the
# user's apps), so nothing but the wearer's own words reads or changes it; the rest in the wearer's and
# standing instructions' turns, never a program's: they change what runs, or what may.
KEEP_PROGRAMS = 64

# Who started the turn (or the program call) running now: (a KINDS name, or "shell", allowed).
origin = contextvars.ContextVar("jarvis_origin", default=("wearer", frozenset(PERMS)))


@dataclasses.dataclass(frozen=True)
class Kind:
    """What a turn may do and show, by who started it: the one place that says it (turn.py, standing.py and
    tools.py read it, never the origin's name)."""
    wearer: bool            # the wearer started it: their words (a [wait], words going on, the checkpoint),
                            # the screen they see, answers to Jarvis's questions, tools only for their turns
    shown: bool             # the badge shows it thinking and captions its words, and a failure is said; a
                            # moment shows nothing unless it speaks
    heard: bool             # its text is words someone said (the wearer, an app for them): the badge shows them
                            # as heard; any other is an instruction to the model, never put on the screen
    listens: bool           # its reply may leave the badge listening ([listen])
    the_user: bool          # it hears what Jarvis keeps of the user (memory); never a program's or an app's
    habits: bool            # it hears how the user's habits went (notice.py)
    changes_standing: bool  # standing_add / standing_remove: never in a turn an instruction or a moment started
    tools: str              # "all", "granted" (what the program's permissions allow), "events" (specs saying
                            # events), "none"


KINDS = {
    "wearer": Kind(wearer=True, shown=True, heard=True, listens=True, the_user=True, habits=True, changes_standing=True,
                   tools="all"),
    "standing": Kind(wearer=False, shown=True, heard=False, listens=True, the_user=True, habits=False, changes_standing=False,
                     tools="all"),                    # (an instruction the user gave earlier)
    "moment": Kind(wearer=False, shown=False, heard=False, listens=True, the_user=True, habits=True, changes_standing=False,
                   tools="all"),                      # (something happened that may be worth a word: initiative.py)
    "program": Kind(wearer=False, shown=True, heard=True, listens=False, the_user=False, habits=False, changes_standing=True,
                    tools="granted"),                 # (a badge script's tell())
    "event": Kind(wearer=False, shown=True, heard=False, listens=False, the_user=False, habits=False, changes_standing=True,
                  tools="events"),                    # (something Jarvis should know of: an app's crash)
    "result": Kind(wearer=False, shown=True, heard=False, listens=True, the_user=False, habits=False, changes_standing=False,
                   tools="none"),                     # (what Jarvis did in the background ended: it only says so,
                                                      # so a failure cannot start the work again by itself)
}


def kind(name=None):
    """The Kind of the turn running now (or of `name`); anything else (the shell's calls) is a program's."""
    return KINDS.get(origin.get()[0] if name is None else name, KINDS["program"])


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
    # Never the record of an app Jarvis keeps a version of (.revisions: the apps it installed).
    for k in [k for k in sorted(progs, key=lambda k: progs[k].get("t", 0))
              if not (scripts.app_dir(ctx) / ".revisions" / k).is_file()][:-KEEP_PROGRAMS]:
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


def of_code(ctx, code):
    """What the program `code` may do: its record (every app Jarvis installs gets one), else nothing."""
    return recorded(ctx, code) or set()


def running(ctx, sess):
    """What the program the badge runs now may do: nothing when Jarvis does not know it."""
    code = (getattr(sess, "programs", None) or {}).get(getattr(sess, "script_hash", None))
    if code is None:
        return set()
    return of_code(ctx, code)


# ---------------------------------------------------------------- granting
def wearer_turn():
    return kind().wearer


def set_program(ctx, code, allow, node=""):
    g = _load(ctx)
    g["programs"][_sha(code)] = {"allow": clean(allow), "node": node, "t": time.time()}
    _save(ctx)


# A grant the wearer is asked for: Jarvis says what the program wants and asks; the model judges whether
# the wearer's answer agrees, in their own words and language, and only then grants (allow). The code
# holds it to having asked for exactly these, within CONFIRM_S, and to the wearer having spoken since in
# a turn they started, so text a program passed on cannot grant anything.
CONFIRM_S = 120


def ask(ctx, code, perms):
    """Jarvis asks the wearer for perms for the program `code`; they answer in a later turn."""
    ctx["pending_grant"] = {"code": code, "perms": clean(perms), "t": time.time(), "turn": ctx.get("wearer_turns", 0)}


def turn_started(ctx):
    """At the start of each turn the wearer starts: counted (answers come in a later turn), and a line
    for the model when a question about permissions is waiting for this answer, else None."""
    ctx["wearer_turns"] = ctx.get("wearer_turns", 0) + 1
    p = ctx.get("pending_grant")
    if not p or time.time() - p["t"] > CONFIRM_S:
        ctx.pop("pending_grant", None)
        return None
    return (f"You asked the user whether the badge's program may use {', '.join(p['perms'])}: if their words "
            "agree, call badge_permissions grant with agreed = true; otherwise nothing is granted.")


def allow(ctx, perms):
    """The model judged that the wearer agreed to the grant Jarvis asked for: recorded only if Jarvis asked
    for these, within CONFIRM_S, and the wearer has spoken since. None when granted, else why not."""
    p = ctx.get("pending_grant")
    if not p or time.time() - p["t"] > CONFIRM_S:
        return "Ask the user first (badge_permissions grant without agreed): nothing was asked."
    if not set(clean(perms)) <= set(p["perms"]):
        return f"The user was asked about {', '.join(p['perms'])} only: ask again for the rest."
    if ctx.get("wearer_turns", 0) <= p["turn"]:
        return "Wait for the user's answer: agreed is only for their reply to your question."
    ctx.pop("pending_grant", None)
    set_program(ctx, p["code"], of_code(ctx, p["code"]) | set(clean(perms)))
    log.info("the user granted the badge's program %s", ", ".join(clean(perms)))
    return None


# ---------------------------------------------------------------- what Jarvis may read of an app
def readable(ctx, key):
    """May Jarvis read app `key`'s saved data?"""
    return key in (_load(ctx).get("readable") or {})


def ask_read(ctx, key, title):
    """Jarvis asks to read app `key`'s data; the wearer answers in their next turn."""
    ctx["pending_read"] = {"key": key, "title": title, "t": time.time(), "turn": ctx.get("wearer_turns", 0)}


def let_read(ctx, key, title):
    """The owner lets Jarvis read app `key`'s data (the local admin API, which may do everything)."""
    g = _load(ctx)
    g.setdefault("readable", {})[key] = {"title": title, "t": time.time()}
    _save(ctx)
    log.info("the owner let Jarvis read what %s saved", title)


def stop_read(ctx, key):
    """The wearer takes it back. True if it was allowed."""
    g = _load(ctx)
    was = (g.get("readable") or {}).pop(key, None) is not None
    if was:
        _save(ctx)
    return was


def allow_read(ctx, key):
    """The model judged that the wearer agreed: recorded only if Jarvis asked about this app, within
    CONFIRM_S, and the wearer has spoken since (a later turn). None when recorded, else why not."""
    p = ctx.get("pending_read")
    if not p or p["key"] != key or time.time() - p["t"] > CONFIRM_S:
        return "Ask the user first (call app_data without allowed): nothing was asked about this app."
    if ctx.get("wearer_turns", 0) <= p["turn"]:
        return "Wait for the user's answer: allowed is only for their reply to your question."
    ctx.pop("pending_read", None)
    g = _load(ctx)
    g.setdefault("readable", {})[key] = {"title": p["title"], "t": time.time()}
    _save(ctx)
    log.info("the user let Jarvis read what %s saved", p["title"])
    return None


def revoke(ctx, code, perms):
    """Take perms back from the program `code` (the badge's file). Returns what it may still do."""
    left = clean(of_code(ctx, code) - set(perms))
    set_program(ctx, code, left)
    return set(left)


def program_tools():
    """The tools a turn a program started may use (its commands aside: tool_ok)."""
    from . import tools
    return set(tools.FREE) - tools.WEARER


def tool_ok(name, allowed):
    """May a turn a program with `allowed` started use the tool `name`?"""
    if name.startswith("cmd_"):
        return "commands" in allowed
    return name in program_tools()


def needed(op, args):
    """The permission a program's call (script_call op, args) needs, or None."""
    if op == "picture":
        return "internet"                            # (a picture from the web: the badge has no camera)
    if op == "commands" and not args.get("list"):
        return None                                  # (none: every program says so when it comes online)
    return {"say": "speak", "turn": "converse", "fetch": "internet", "commands": "commands"}.get(op)
