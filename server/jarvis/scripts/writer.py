"""Writing apps: lint, where an app goes (aim, place), and the writer: an agent that tries its versions on the
badge within a budget (program starts it in the background: making.py), languages, permissions."""
import asyncio
import contextlib
import json
import logging
import re
import secrets
import time


from .. import conversation
from .. import grants
from .. import vault
from .. import protocol as P
from ..lua_source import compact
from .widgets import undrawable

log = logging.getLogger("jarvis.scripts")
from . import install
from . import prompts
from . import tape
from .install import APP_CHANGED, APP_HEADER, APP_UI, SYSTEM_UI

# Requests that need a permission (grants.PERMS), as the writer may write them; and use().
_NEEDS = (
    ("commands", re.compile(r"\bcommands\s*="), "commands"),
    ("speak", re.compile(r"\bfx\.say\s*\("), "fx.say()"),
    ("converse", re.compile(r"\bfx\.tell\s*\("), "fx.tell()"),
    ("internet", re.compile(r"\bfx\.(fetch|picture)\s*\("), "fx.fetch() / fx.picture()"),
)
_USE = re.compile(r"\buse\s*\(?\s*['\"]([^'\"]*)['\"]")
# The runtime is not a global in an app: these names called bare would fail. What to write instead.
_RUNTIME = {name: f"fx.{name}(..., 'name') in update" for name in ("ask", "clock", "recall", "fetch", "picture", "jarvis")}
_RUNTIME.update({name: f"fx.{name}(...) in update" for name in ("say", "tell", "status", "remember", "send", "show")})
_RUNTIME.update({"on": "update(s, e, fx), which gets every event", "every": "tick(s) returning milliseconds",
                 "after": "fx.after(ms, 'name') in update", "cancel": "tick(s) returning nil",
                 "draw": "view returning the screen", "command": "commands = {name = 'what it does'}",
                 "touch": "drag = true on a group or canvas, and its 'drag' events"})
_BARE = re.compile(r"(?<![\w.:])(" + "|".join(_RUNTIME) + r")\s*\(")

# Lua string literals: '...', "..." and [[...]] (any level): (single, double, level, long).
_STRING = re.compile(r"'((?:\\.|[^'\\\n])*)'|\"((?:\\.|[^\"\\\n])*)\"|\[(=*)\[(.*?)\]\3\]", re.S)


def _undrawable_text(code):
    """Characters in the program's strings that the badge's font draws as an empty box (escapes and
    control bytes aside)."""
    shown = "".join(m[0] or m[1] or m[3] for m in _STRING.findall(code))
    return [c for c in undrawable(shown) if ord(c) >= 0xa0]


def lint(code, allowed, libraries):
    """Why an app the LLM wrote should not go to the badge, or None. The badge's check judges how it
    runs and looks; this catches before sending what is plain from the text: not an app in the model,
    a runtime call it cannot make, a library the badge lacks, a request it has no permission for,
    a letter the font lacks. Comments are left out; strings are not."""
    src = "\n".join(line.split("--", 1)[0] for line in code.split("\n"))
    missing = _undrawable_text(code)
    if missing:
        return (f"The badge's font has no {''.join(missing[:8])}: each shows as an empty box. Write text "
                "with letters, digits, punctuation and Chinese only, and draw any icon with shapes.")
    if not re.search(r"\bui\.app\s*[{(]", src):
        return ("Write the app as ui.app{init = ..., view = ..., update = ..., tick = ...} with local ui = use 'ui': "
                "there is no other way to put an app on the badge.")
    bare = _BARE.search(_STRING.sub('""', src))           # (a call, not words in a string: "{clock(left)}")
    if bare:
        return f"{bare[1]}() is not available to an app: use {_RUNTIME[bare[1]]}."
    for name in re.findall(r"\bgfx\s*\.\s*(\w+)\s*\(", src):
        if name not in P.LUA_GFX:
            return f"gfx.{name} does not exist. Inside a canvas's draw use gfx.rect, gfx.circle, gfx.line, gfx.arc, gfx.text."
    for name in _USE.findall(src):
        if name == "store":
            return "store is built in, not a library: remove use 'store' and call store.get and store.set directly."
        if name in SYSTEM_UI and name not in APP_UI:
            return f"use '{name}' is not allowed: it is part of the badge's system UI, not for apps. Remove that line."
        if name not in libraries:
            return (f"there is no library {name!r} on the badge; the libraries are "
                    f"{', '.join(sorted(libraries))}. Remove that use() line.")
    for perm, pattern, what in _NEEDS:
        if perm not in allowed and pattern.search(src):
            return f"this app has no permission for {what}: remove it and show on the screen what it would have done."
    # A drag reaches update only from a group or canvas with drag = true: handled without one, it never
    # comes (a draggable level bubble that could not be dragged, 2026-12-13).
    if _DRAG_EVENT.search(src) and not _DRAG_ON.search(src):
        return ("update handles 'drag', but no group or canvas has drag = true, so a drag never arrives: give the "
                "group or canvas to drag id = '...' and drag = true.")
    return None


_DRAG_EVENT = re.compile(r"""e\.type\s*==\s*['"]drag['"]""")
_DRAG_ON = re.compile(r"\bdrag\s*=\s*true\b")


_LUA = re.compile(r"```(?:lua)?\s*\n(.*?)```", re.S)
UNCHANGED = ("That is the installed revision, unchanged, and the request says it falls short. Find what in this code "
             "keeps the request from showing on the screen and return the whole corrected app.")
GEN_TEMPERATURES = (0.2, 0.6, 0.9)   # one per try


def _code_of(text):
    text = (text or "").strip()
    m = _LUA.search(text)
    if not m and text.startswith("```"):
        return ""
    code = m.group(1).strip() if m else text
    return code + "\n" if code else ""


def _what(code):
    header = APP_HEADER.match(code)
    if header:
        return header[2]
    first = (code.lstrip().splitlines() or [""])[0]
    return first[2:].strip(" -") if first.startswith("--") else ""


def _target(hv):
    """The badge's connection, if it runs scripts."""
    return hv.sess if getattr(hv.sess, "script_hash", None) is not None else None


PERM_TEXT = {"internet": "fetch() and picture(<url>)", "speak": "say()", "converse": "tell()",
             "commands": "command()"}


def _perm_note(allowed):
    """For the program-writing LLM: what the program may use through Jarvis."""
    no = [p for p in grants.PERMS if p not in allowed]
    if not no:
        return ""
    return ("This app does NOT have permission to use " + ", ".join(PERM_TEXT[p] for p in no)
            + ". Omit them and show any missing permission on screen.")


def program_libraries(ctx):
    """{name: source} of the libraries an app may use: the system UI's own (ui, sfx...), on every badge
    with this release (the badge, its UI and Jarvis are released together), and those Jarvis syncs."""
    lib = install._dir(ctx) / "lib"
    ui = {n: compact((lib / f"{n}.lua").read_bytes()) if (lib / f"{n}.lua").is_file() else b""
          for n in sorted(APP_UI)}
    return {**ui, **install.libs(ctx)}


LOCAL_APP_ACTIVE = "Local app active. Go Home on the badge first."


def program_blocked(sess, create=False):
    """A local (USB) app blocks edits and resets. A new app replaces it; it stays in Kept with its
    saved state, and the badge still checks the request names the app it runs (@hash)."""
    if getattr(sess, "script_note", None) == "local app" and not create:
        return LOCAL_APP_ACTIVE
    return None


def language_note(language, editing=False):
    """Which language the app's screen uses, named so the writer does not pick one: the one the model
    calling badge_program gave (the wearer's)."""
    if editing:
        return ("Keep the app's on-screen language and its first comment (the app's name) unless this request "
                "asks to change them.")
    return f"Write every word on the app's screen in {language or 'the language of the request'}."


def reported(sess, ctx, digest, live):
    """While revision `digest` is the app on screen, its last runtime error, for an edit of it: the
    wearer only says "it doesn't work"; this names the cause."""
    failed = getattr(sess, "script_failed", None)
    error = getattr(sess, "script_error", None)
    if live and getattr(sess, "script_hash", None) == digest and error and failed and failed[1] == error:
        return ("What the badge reported about this revision (fix the cause as part of this edit):\n- While running it "
                "reported this error: " + install.brief(error))
    return ""


def program_dialogue(hv):
    """Pass recent spoken context and answered badge questions at conversation privilege."""
    messages = [*getattr(hv.sess, "history", []), *getattr(hv, "turn_messages", [])]
    return [dict(msg, content=msg["content"][:500]) for msg in conversation.dialogue(messages)][-10:]


async def _source(sess, ctx, digest):
    """The source of the badge's revision `digest`: Jarvis's copy, else the badge's own."""
    current = install.revision_source(ctx, sess, digest)
    if not current:
        reply = await install.revision_request(sess, ctx, "source", digest)
        source = reply.get("source")
        if reply.get("ok") and isinstance(source, str) and install.sha(source) == digest and APP_HEADER.match(source):
            current = source
    return current


async def _undo(sess, ctx, target):
    """Put back the app on screen as it was before its last change (undo again redoes)."""
    if target[1] != "generated" or not target[0]:
        return {"ok": False, "error": "Open the app Jarvis wrote first; only it can be undone.", "retryable": False}
    current = await _source(sess, ctx, target[0])
    header = APP_HEADER.match(current or "")
    earlier = header and install.revision_source(ctx, sess, install.undo_of(ctx, header[1]) or "")
    if not earlier:
        return {"ok": False, "error": "This app has no earlier version to go back to.", "retryable": False}
    err = await install.try_on(sess, ctx, earlier, target=target, command="edit@" + target[0])
    if err:
        return {"ok": False, "error": err}
    grants.set_program(ctx, earlier, grants.recorded(ctx, earlier) or set(), "badge")
    vault.remember_ask(ctx, earlier, "undo", "", None, None)       # (as_request takes its edit back out)
    install.remember_undo(ctx, header[1], current)
    return {"ok": True, "done": f"{header[2]} is back as it was before its last change"}


async def progress(sess, text):
    """What the badge shows while Jarvis writes an app ("" clears it): 10 to 20 s passed with only a
    thinking glow."""
    if sess is not None:
        with contextlib.suppress(Exception):
            await sess.send(P.SHELL_MSG, data={"caption": text})


NEW_APP = "NEW APP"      # the writer's answer when an "edit" asks for a different app

# The writer works as an agent, by itself, in the background (making.py runs it): each answer is its
# own decision: a version to try on the badge (a ```lua block; the badge's check and first run are what
# it sees of it), a look at a library's source (read_library), or words alone: it stops, and they are
# told to the wearer. The code only guards: what may be installed (lint, the badge's check), and what
# one app may cost (ANSWERS model answers, SECONDS).
ANSWERS = 5              # [jarvis] app_answers
SECONDS = 300            # [jarvis] app_seconds
AGENT = ("You work on this by yourself, in the background, while the user does other things. Each of your "
         "answers is one step, and you have {answers} in all.\n"
         "- To try a version: first one line of at most six words, in {language}, saying what you are doing now "
         "(the badge shows it while you work, as 'Making the words fit'), then the whole app in one ```lua "
         "block. The badge checks it and runs it, and you are told what happened; the app that runs ends your work.\n"
         "- read_library shows a library's source, when its guide leaves open how something behaves.\n"
         "- If the request cannot be met on this badge, or you see no way to make it work, answer without any "
         "code: one sentence, in {language}, saying why. The user is told that, and your work ends.")
READ_LINES = 200
TOOLS = [{"type": "function", "function": {
    "name": "read_library",
    "description": f"The source of one of the badge's Lua libraries, {READ_LINES} lines from from_line: how a "
                   "function really behaves or what a name is called. Without a name: the libraries there are.",
    "parameters": {"type": "object", "properties": {
        "name": {"type": "string", "description": "as in use '<name>', e.g. ui, rows, layout, sfx"},
        "from_line": {"type": "number"},
        "find": {"type": "string", "description": "instead of from_line: start at the first line holding these letters"}}}}}]


def temperature(tries):
    """Warmer on each retry: at 0.2 the model answered an error with the same program again."""
    return GEN_TEMPERATURES[min(tries, len(GEN_TEMPERATURES) - 1)]


def readable(ctx):
    """{name: path} of the libraries the writer may read: the system UI's and the ones Jarvis syncs."""
    lib = install._dir(ctx) / "lib"
    return {p.stem: p for p in sorted(lib.glob("*.lua"))} if lib.is_dir() else {}


def read_library(ctx, args):
    """The writer's read_library: text for the model (never an error raised)."""
    libs = readable(ctx)
    name = str(args.get("name") or "").strip().removesuffix(".lua")
    if name not in libs:
        return ("no library " + repr(name) + "; " if name else "") + "the libraries: " + ", ".join(libs)
    try:
        lines = libs[name].read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as e:
        return f"cannot read {name}: {e}"
    start = 1
    find = str(args.get("find") or "")
    if find:
        start = next((n for n, line in enumerate(lines, 1) if find in line), 0)
        if not start:
            return f"{name} has no line with {find!r} ({len(lines)} lines)"
    else:
        with contextlib.suppress(TypeError, ValueError):
            start = max(1, min(len(lines), int(float(args.get("from_line") or 1))))
    shown = lines[start - 1:start - 1 + READ_LINES]
    more = f"\n(lines {start} to {start + len(shown) - 1} of {len(lines)})"
    return "\n".join(shown)[:16000] + more


def words_of(text):
    """The line the writer put before its code: what it is doing, for the badge ("" if none)."""
    first = next((line.strip() for line in (text or "").split("```", 1)[0].splitlines() if line.strip()), "")
    return first.strip(" .\"'“”")[:40] if len(first) <= 60 else ""


class Aim:
    """Where an app's new code goes (aim): the connection, the revision it replaces or stands beside
    (target), and how: in place on screen (live), waiting in Kept (stage), or a new app (command new@)."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


async def aim(hv, action, app_title=None, reset=False):
    """Aim `action` (create, edit, rebuild, undo) at the app on screen, or at Kept app `app_title`: an
    Aim, or {"ok": False, "error"} when it cannot go there. An edit of the app on screen replaces it in
    place (tried on, retried, rolled back by the badge on failure); an edit of another Kept app, or of
    one switched away from meanwhile, waits in Kept; Jarvis edits in place only an app it wrote."""
    ctx = hv.ctx
    sess = _target(hv)
    if sess is None:
        return {"ok": False, "error": "no badge that runs programs is online"}
    before_sync = (sess.script_hash, getattr(sess, "script_note", None))
    await install.settled(sess)
    snapshot = getattr(hv, "app_at_request", before_sync)
    editing = action in ("edit", "rebuild")      # rebuild: the same app, written again from its asks
    if app_title and editing and not reset:
        directory = await install.revision_request(sess, ctx, "catalog")
        if not directory.get("ok") or not isinstance(directory.get("apps"), list):
            return {"ok": False, "error": "Could not read Kept on this badge."}
        matches = [a for a in directory["apps"] if isinstance(a, dict) and isinstance(a.get("title"), str)
                   and a["title"].casefold() == app_title.strip().casefold()]
        if len(matches) != 1:
            why = "Several apps have that title." if matches else "No editable app has that title."
            return {"ok": False, "error": why + " Open the intended preview in Kept and say “edit this app”."}
        snapshot = (matches[0].get("revision"), "generated")
    running = (sess.script_hash, getattr(sess, "script_note", None))
    live = editing and not reset and snapshot == running and running[1] == "generated" and bool(running[0])
    stage = editing and not reset and snapshot[1] == "generated" and not live
    creating = action == "create" and not reset
    blocked = None if stage else program_blocked(sess, creating)
    if blocked:
        return {"ok": False, "error": blocked, "retryable": False}
    target = (sess.script_hash, getattr(sess, "script_note", None))
    if stage:
        target = snapshot
    elif (editing or action == "undo" or reset) and target != snapshot:
        return {"ok": False, "error": APP_CHANGED, "retryable": False}
    current = header = None
    if editing:
        current = await _source(sess, ctx, target[0]) if stage or live else install.revision_source(ctx, sess, target[0])
        if not current:
            return {"ok": False, "error": "The source for the requested revision is unavailable. The badge has kept its copy.",
                    "retryable": False}
        header = APP_HEADER.match(current or "")
        if stage and not header:
            return {"ok": False, "error": "Missing identity for the requested revision."}
    in_place = editing and target[1] == "generated" and bool(header)
    return Aim(ctx=ctx, sess=sess, target=target, live=live, stage=stage, creating=creating, editing=editing,
               current=current or "", header=header, app_id=header[1] if in_place or stage else secrets.token_hex(16),
               command=("edit@" if in_place else "new@") + target[0])


async def place(a, code, allowed=(), title=None):
    """Put `code` (already checked) where aim `a` points: tried on the badge, or staged in Kept. None, or
    why not. Jarvis keeps the version (vault) and its permissions once the badge accepts it."""
    ctx, sess = a.ctx, a.sess
    blocked = None if a.stage else program_blocked(sess, a.creating)
    if blocked:
        return blocked
    if not a.stage and a.target != (sess.script_hash, getattr(sess, "script_note", None)):
        return APP_CHANGED
    if a.stage:
        reply = await install.revision_request(sess, ctx, "stage", a.target[0], code)
        if not reply.get("ok") or reply.get("staged") != install.sha(code):
            return reply.get("error") or "The badge did not confirm this update."
    install.remember_revision(ctx, code, keep=False)
    grants.set_program(ctx, code, set(allowed), "badge")
    if not a.stage:
        err = await install.try_on(sess, ctx, code, target=a.target, command=a.command)
        if err:
            return err
    vault.keep(ctx, code)
    if a.live:
        install.remember_undo(ctx, a.app_id, a.current)
    return None


class Plan:
    """One app to write, settled in the turn that asked for it: where it goes (a: an Aim), what the
    writer is told (messages), and what it is called meanwhile."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


def budget(ctx):
    j = (ctx.get("cfg") or {}).get("jarvis") or {}
    return int(j.get("app_answers") or ANSWERS), float(j.get("app_seconds") or SECONDS)


async def program(hv, request, reset=False, allow=(), action="create", interaction="static", app_title=None,
                  language=None, caption=None):
    """badge_program: the tool. A reset, an undo or a cancel is done at once. An app to write is settled
    here (where it goes, what it may use: plan) and then written in the background (making.py): the
    result says it started, and Jarvis hears how it ended through its inbox. allow: permissions the
    wearer asked for (grants.py; taken only in a turn the wearer started)."""
    from . import making
    ctx = hv.ctx
    if action == "cancel":
        return await making.cancel(ctx)
    running = making.current(ctx)
    if running and not reset and action != "undo":
        return {"ok": False, "retryable": False,
                "error": f"still writing {running.name or 'an app'} ({running.seconds()} s so far): one at a time. "
                         "Wait for it, or stop it first (action cancel)."}
    p = await plan(hv, request, reset, allow, action, interaction, app_title, language, caption)
    if isinstance(p, dict):
        return p
    job = making.start(ctx, p.a.sess, p.name, p.caption, language, lambda job: _write(job, hv, p),
                       fresh=p.action == "create")
    return {"ok": True, "started": f"writing {job.name or 'it'} in the background",
            "note": "It takes 10 to 60 seconds and the badge shows the progress. Tell the user in a few words that "
                    "you are making it, and nothing more: you are told when it runs or if it did not work, and "
                    "say so then."}


async def write(hv, request, reset=False, allow=(), action="create", interaction="static", app_title=None,
                language=None, caption=None, job=None):
    """The whole of it, waited for: the plan, then the writer's work. The result as Jarvis hears it at the
    end (tests and tools; badge_program itself never waits: program)."""
    from . import making
    p = await plan(hv, request, reset, allow, action, interaction, app_title, language, caption)
    if isinstance(p, dict):
        return p
    try:
        return await _write(job or making.Job(p.name, p.caption, language, p.a.sess), hv, p)
    finally:
        await progress(_target(hv), "")


async def plan(hv, request, reset, allow, action, interaction, app_title, language=None, caption=None):
    """A Plan for the app to write, or the tool's result when there is nothing to write: a reset or an
    undo carried out, or why it cannot go where it was aimed."""
    if action not in ("create", "edit", "rebuild", "undo") and not reset:
        return {"ok": False, "error": "Choose create, edit, undo, rebuild or cancel."}
    a = await aim(hv, action, app_title, reset)
    if isinstance(a, dict):
        return a
    ctx, sess, target, live = a.ctx, a.sess, a.target, a.live
    current, header = a.current, a.header
    if reset:
        err = await install.try_on(sess, ctx, "", target=target, command="reset@" + target[0])
        if err:
            return {"ok": False, "error": err}
        return {"ok": True, "done": "the badge is back to its normal behaviour"}
    if action == "undo":
        return await _undo(sess, ctx, target)
    asked = set(grants.clean(allow))
    if asked and not grants.wearer_turn():
        log.warning("badge: badge_program asked for %s outside a user's turn: not granted", ", ".join(sorted(asked)))
        asked = set()
    allowed = asked | (grants.recorded(ctx, current) or set())
    rebuild = action == "rebuild"
    if rebuild:
        spec = await asyncio.to_thread(vault.intent, ctx, sess, header[1]) if header else None
        if not spec or not any(a.get("words") for a in spec.get("asks", [])):
            return {"ok": False, "error": "Jarvis has no record of what this app was asked to do. Ask for the "
                    "change itself instead.", "retryable": False}
        request, interaction = vault.as_request(spec), spec.get("interaction") or interaction
    system = prompts.gen_system(allowed, interaction=interaction)
    instruction = (
        "Edit the supplied revision. Its source defines this app. Use earlier dialogue to resolve "
        "references in the current request. Keep unrelated requests for other apps out of this edit. "
        "For a layout-only edit, preserve rules, local computation, service calls and callback behavior. "
        f"If the request asks for a different app (another purpose, not a change to this one), reply with "
        f"only {NEW_APP} and no code: it is then made as a separate app."
        if current else "Create a separate app."
    )
    if rebuild:      # from its asks alone: neither its old code nor this conversation
        instruction = ("Write this app from the user's requests below. It replaces an earlier version of the "
                       "same app, which is not shown; keep its purpose and every behaviour the requests ask for.")
    answers, seconds = budget(ctx)
    agent = AGENT.format(answers=answers, language=language or "the language of the request")
    messages = [{"role": "system", "content": system + "\n" + instruction + "\n" + agent},
                *([] if rebuild else program_dialogue(hv))]
    if current and not rebuild:
        source = current[header.end():] if header else current
        messages.append({"role": "user", "content": "Source of the requested app revision:\n" + source})
        seen = reported(sess, ctx, target[0], live)
        if seen:
            messages.append({"role": "user", "content": seen})
    messages.append({"role": "user", "content": str(request)[:8000] + "\n\n"
                     + language_note(language, editing=bool(current) and not rebuild)})
    return Plan(a=a, messages=messages, allowed=allowed, rebuild=rebuild, request=request, action=action,
                interaction=interaction, app_title=app_title, language=language, allow=allow,
                name=app_title or (header[2] if header else ""), answers=answers, seconds=seconds,
                caption=" ".join(str(caption or "").split())[:40])     # (the model's words: none, if it gave none)


async def _write(job, hv, p):
    """The writer's work on plan `p`, until an app runs, it stops, or its budget is spent: the result
    Jarvis hears (making.py tells it). job counts what it cost and carries what the badge shows."""
    a, messages, allowed, request, action = p.a, p.messages, p.allowed, p.request, p.action
    ctx, sess, target, live, stage, creating = a.ctx, a.sess, a.target, a.live, a.stage, a.creating
    current, header, app_id, command = a.current, a.header, a.app_id, a.command
    llm = ctx["llm"]
    libraries = program_libraries(ctx)

    def asked(code_):
        """The wearer's ask joins the app's intent (vault.py); a rebuild adds no new words."""
        vault.remember_ask(ctx, code_, action, "" if p.rebuild else request, p.interaction, allowed)

    def cost():
        return {"seconds": round(time.monotonic() - t0, 1), "answers": job.answers, "tokens": job.tokens}
    t0 = time.monotonic()
    last_err = None
    code = description = text = ""  # the last try's app and what it says it is
    tries = 0                       # versions tried so far
    await progress(sess, p.caption)
    while job.answers < p.answers and time.monotonic() - t0 < p.seconds:
        if tries and code and not stage and last_err != UNCHANGED and sess.script_hash == install.sha(code):
            # The badge answered after Jarvis stopped waiting: it runs this try after all.
            asked(code)
            return {"ok": True, "done": description or "the app is running on the badge", "hash": install.sha(code),
                    "permissions": grants.clean(allowed), **cost()}
        blocked = None if stage else program_blocked(sess, creating)
        if blocked:
            return {"ok": False, "error": blocked, "retryable": False}
        if getattr(getattr(sess, "ws", None), "closed", False):
            return {"ok": False, "error": "the badge went offline while the app was being written", "retryable": False}
        heard, shown = [], [False]

        def narrate(piece):
            """Its first line, as soon as it is whole: what it is doing, on the badge."""
            heard.append(piece)
            so_far = "".join(heard)
            if "`" in piece and _LUA.search(so_far):
                return True                          # its app is whole: nothing after it is wanted (a model went
                                                     # on with blank lines to its token limit)
            if not shown[0] and tries and ("\n" in so_far.lstrip() or "```" in so_far):
                shown[0] = True
                words = words_of(so_far)
                if words and not NEW_APP.startswith(words.upper()[:7]):
                    job.show(f"{words} ({tries + 1})")
        st = {}
        try:
            text, calls = await llm.stream(messages, TOOLS, narrate, st, overrides={"temperature": temperature(tries)})
        except Exception as e:                                        # noqa: BLE001
            return {"ok": False, "error": f"could not write it: {e}", **cost()}
        job.answers += 1
        if st.get("stopped"):                        # (ended here, before the service's count: about)
            st = {"prompt": sum(len(str(m.get("content") or "")) for m in messages) // 4, "out": len(text) // 4}
        job.tokens += int(st.get("prompt") or 0) + int(st.get("out") or 0)
        left = p.answers - job.answers
        if calls:                                    # a look at a library: its source is the answer
            messages.append({"role": "assistant", "content": text or "", "tool_calls": [
                {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                for c in calls]})
            for c in calls:
                try:
                    args = json.loads(c["arguments"] or "{}")
                except ValueError:
                    args = {}
                out = (read_library(ctx, args if isinstance(args, dict) else {}) if c["name"] == "read_library"
                       else f"no such tool: {c['name']}")
                log.info("badge: the writer reads %s", str(c["arguments"])[:80])
                messages.append({"role": "tool", "tool_call_id": c["id"], "content": out + f"\n({left} answers left.)"})
            continue
        blocked = None if stage else program_blocked(sess, creating)
        if blocked:
            return {"ok": False, "error": blocked, "retryable": False}
        if live and target != (sess.script_hash, sess.script_note):
            live, stage = False, True          # the wearer switched apps meanwhile: wait in Kept instead
        if not stage and target != (sess.script_hash, sess.script_note):
            return {"ok": False, "error": APP_CHANGED, "retryable": False}
        if current and action == "edit" and text.strip().upper().startswith(NEW_APP):
            # The tool call said edit, the writer saw a different app: it is created as an app of its own,
            # and the open app and its name stay.
            log.info("badge: %r is a different app from %s: creating it instead", str(request)[:80], job.name or "the open app")
            again = await plan(hv, request, False, p.allow, "create", p.interaction, None, p.language, p.caption)
            if isinstance(again, dict):
                return again
            again.answers = left
            return await _write(job, hv, again)
        fenced = "```" in text
        code = _code_of(text) if fenced or "ui.app" in text else ""
        if not code and text.strip() and not fenced:
            # Words alone: the writer stops, and says why. That is its to decide.
            log.info("badge: the writer stops on %r: %s", str(request)[:80], text.strip()[:200])
            return {"ok": False, "stopped": text.strip()[:400], "retryable": False, **cost()}
        tries += 1
        # An edit keeps its app's name (its header's title), whatever the writer's own comment says.
        description = (header[2] if header and current else "") or (_what(code) if code else "")
        if code:
            title = header[2] if header else (description or request or "Jarvis app").splitlines()[0]
            title = " ".join(title.split()).encode("utf-8")[:96].decode("utf-8","ignore") or "Jarvis app"
            code = f"-- jarvis-app {app_id} {title}\n" + code
            job.name = job.name or title
        last_err = (install.check(code) or lint(code, allowed, libraries)) if code else "Return one complete Lua app and close its code block."
        if not last_err:
            if (stage or live) and code == current and left > 0:
                # The request asked for a change, so the installed code is what falls short: one more try.
                last_err = UNCHANGED
            elif (stage or live) and code == current:
                # The installed bytes back: nothing to install, and no newly asked permission.
                return {"ok": True, "done": "The generated revision is identical to the installed app.",
                        "permissions": grants.clean(grants.recorded(ctx, current) or ())}
        if not last_err:
            if stage:
                reply = await install.revision_request(sess, ctx, "stage", target[0], code)
                if not reply.get("ok") and str(reply.get("error", "")).startswith("Lua syntax error:"):
                    last_err = reply["error"]
                elif not reply.get("ok") or reply.get("staged") != install.sha(code):
                    return {"ok": False, "error": reply.get("error") or "The badge did not confirm this update.", "retryable": False}
            if not last_err:
                install.remember_revision(ctx, code, keep=False)      # the vault keeps it once the badge accepts it
                grants.set_program(ctx, code, allowed, "badge")
                if stage:
                    vault.keep(ctx, code)
                    asked(code)
                    return {"ok": True, "done": f"Update ready for {p.app_title or header[2]}. Tap its tile in Kept, then Apply & open.",
                            "permissions": grants.clean(allowed), **cost()}
                last_err = await install.try_on(sess, ctx, code, target=target, command=command)
        log.info("badge: program try %d for %r: %s", tries, request[:80], last_err or "running")
        tape.record(ctx, request=request, interaction=p.interaction, allowed=allowed, action=action,
                    attempt=tries, system=messages[0]["content"], text=text, outcome=last_err)
        install._events(ctx).appendleft({"name": "program", "data": {"request": request[:200], "attempt": tries,
                                 "error": last_err, "bytes": len(code)},
                                 "t": time.strftime("%H:%M:%S")})
        if not last_err:
            vault.keep(ctx, code)
            asked(code)
            if live:
                install.remember_undo(ctx, app_id, current)
            return {"ok": True, "done": description or "the app is running on the badge", "hash": install.sha(code),
                    "permissions": grants.clean(allowed), **cost()}
        if last_err in (LOCAL_APP_ACTIVE, APP_CHANGED):
            return {"ok": False, "error": last_err, "retryable": False}
        job.show(f"{p.caption} ({tries + 1})".strip())    # (until the writer's own line for its next try comes)
        if last_err == UNCHANGED:
            messages += [{"role": "assistant", "content": text}, {"role": "user", "content": UNCHANGED}]
            continue
        messages += [{"role": "assistant", "content": text},
                     {"role": "user", "content": f"The badge could not run it: {install.brief(last_err)}\n"
                                                 "That names every flaw it found on that screen; \"Screen\", when "
                                                 "given, is what the screen held, each text and control with its "
                                                 "place in px. Fix them all and return the whole app. "
                                                 f"({left} answers left.)"}]
    # Failed launches roll back on the badge. The server copy can be
    # missing, unreadable or older than the app in writable storage.
    blocked = program_blocked(sess, creating)
    if blocked:
        return {"ok": False, "error": blocked, "retryable": False}
    if not stage and target != (sess.script_hash, getattr(sess, "script_note", None)):
        return {"ok": False, "error": APP_CHANGED, "retryable": False}
    # Its budget is spent and nothing more happens by itself: a promise to try again would leave the
    # wearer waiting for an app that never comes.
    return {"ok": False, "error": f"the app did not work: {last_err}", "retryable": False, **cost(),
            "note": f"The writer tried {tries} times and nothing more happens now. Tell the user in one "
                    "short sentence that it did not work and why, and that they can ask again; do not say you "
                    "will try again or adjust it."}
