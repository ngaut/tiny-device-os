"""Writing apps: lint, the generation loop with retries (program), languages, permissions."""
import contextlib
import logging
import re
import secrets
import time


from .. import conversation
from ..zones import ZONES
from .. import grants
from .. import protocol as P
from ..lua_source import compact

log = logging.getLogger("jarvis.scripts")
from . import install
from . import prompts
from .install import APP_CHANGED, APP_HEADER, SHELL_ONLY, SYSTEM_UI

# Calls that need a permission (grants.PERMS), as the program writer may write them; and use().
_NEEDS = (
    ("commands", re.compile(r"\bcommand\s*\("), "command()"),
    ("speak", re.compile(r"\bsay\s*\("), "say()"),
    ("converse", re.compile(r"\btell\s*\("), "tell()"),
    ("internet", re.compile(r"\bfetch\s*\(|\bpicture\s*\(\s*['\"]https?:"), "fetch() / picture(<url>)"),
)
_USE = re.compile(r"\buse\s*\(?\s*['\"]([^'\"]*)['\"]")
MIN_TAP, MIN_GAP = ZONES["tap"], ZONES["gap"]   # display.zones: a finger-sized labelled control
_CONTROL = re.compile(r"\b\w+\s*\.\s*(control|pill|text_action)\s*\(")


def _arguments(src, start):
    """The top-level arguments of the call whose '(' is just before `start`, as source text."""
    args, depth, quote, cur, i = [], 0, None, [], start
    while i < len(src):
        ch = src[i]
        if quote:
            cur.append(ch)
            if ch == "\\" and i + 1 < len(src):
                cur.append(src[i + 1]); i += 1
            elif ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch; cur.append(ch)
        elif ch in "([{":
            depth += 1; cur.append(ch)
        elif ch in ")]}":
            if depth == 0:
                args.append("".join(cur).strip())
                return args
            depth -= 1; cur.append(ch)
        elif ch == "," and depth == 0:
            args.append("".join(cur).strip()); cur = []
        else:
            cur.append(ch)
        i += 1
    return args


def _small_control(src):
    """The first labelled control written smaller than a finger: (kind, id, size) or None."""
    for m in _CONTROL.finditer(src):
        args = _arguments(src, m.end())
        for index, axis in ((3, "wide"), (4, "tall")):          # id, x, y, w, h, ...
            if len(args) > index and re.fullmatch(r"\d+(\.\d+)?", args[index]) and float(args[index]) < MIN_TAP:
                return m[1], args[0], f"{args[index]}px {axis}"
    return None


# Calls that put something on the screen; and requests that need none (lights, sounds).
_SCREEN_CALL = re.compile(r"\b(draw|show|picture)\s*\(|\bgfx\.(present|text|rect|clear)\b|\bd\.\w+\s*\(")


_RAW_DRAW = re.compile(r"\bgfx\.(clear|rect|roundrect|circle|line|arc|text|pixels|indexed)\s*\(")


def lint(code, allowed, libraries, *, needs_screen=True):
    """Why a program the LLM wrote should not go to the badge, or None: a library the badge does not
    have,
    a call this program has no permission for (it would run and do nothing), or nothing on the screen
    when the request is not only about sounds or light. Comments are left
    out; strings are not, so a call written inside one counts too."""
    src = "\n".join(line.split("--", 1)[0] for line in code.split("\n"))
    for name in re.findall(r"\bgfx\s*\.\s*(\w+)\s*\(", src):
        if name not in P.LUA_GFX:
            return (f"gfx.{name} does not exist. Use only the documented gfx API; "
                    "use gfx.circle, gfx.line or gfx.arc for native shapes.")
    for name in _USE.findall(src):
        if name == "store":
            return "store is built in, not a library: remove use 'store' and call store.get and store.set directly."
        if name in SHELL_ONLY:
            return f"use '{name}' is not allowed: it is the badge's system shell's own. Remove that line."
        if name not in libraries:
            return (f"there is no library {name!r} on the badge; the libraries are "
                    f"{', '.join(sorted(n for n in libraries if n not in SHELL_ONLY))}. Remove that use() line and "
                    "write the script with the functions listed above.")
    for perm, pattern, what in _NEEDS:
        if perm not in allowed and pattern.search(src):
            hint = {"commands": " Use on('touch',fn) for taps. Reserve on('frame',fn) for continuous motion.",
                    "speak": " To get words across, put them on the screen: show(text) (no permission needed).",
                    "converse": " To get words across, put them on the screen: show(text) (no permission needed)."}.get(perm, "")
            return f"this script has no permission for {what}: remove those calls.{hint}"
    handlers = re.findall(r"^on\s*\(\s*['\"](\w+)['\"]", src, re.M)   # top level only: a swap inside a function is fine
    twice = sorted({h for h in handlers if handlers.count(h) > 1})
    if twice:
        return (f"on('{twice[0]}',fn) is registered more than once; each call replaces the last, so only the "
                "final one runs. Handle every case in one function.")
    sounds = libraries.get("sfx") if isinstance(libraries, dict) else None
    if sounds and "sfx" in _USE.findall(src):
        known = re.findall(r"^\s*(\w+)\s*=\s*\{\{", sounds.decode() if isinstance(sounds, bytes) else sounds, re.M)
        for name in re.findall(r"\.play\s*\(\s*['\"](\w+)['\"]", src):
            if known and name not in known:
                return f"sfx has no sound {name!r}; use one of {', '.join(known)}."
    small = _small_control(src)
    if small:
        kind, ident, size = small
        return (f"{LAYOUT}d.{kind}({ident},...) is {size}; a finger misses controls under {MIN_TAP}px. Make every "
                f"control at least {MIN_TAP}px wide and tall with {MIN_GAP}px between them, show fewer choices at once "
                "if they do not fit, and keep text off them.")
    if re.search(r"\.picker\s*[{(]", src) and "picker" not in libraries:
        return ("d.picker needs the picker library, which this badge does not have yet. Use d.target and "
                "d.hit for the touch areas instead.")
    # Raw drawing names its canvas: an app that drew around (180,180) on the default square showed a
    # quarter of its face, cut off at the square's edges. The display library chooses its own.
    drawn_by_display = "display" in _USE.findall(src) and re.search(r"\.(render|stack)\s*[({]", src)
    if (_RAW_DRAW.search(src) and not drawn_by_display
            and not re.search(r"\bgfx\.canvas\s*\(\s*(240|360)\s*\)", src)):
        return ("Choose the canvas before drawing: gfx.canvas(360) for the whole round screen (centre 180,180), "
                "or gfx.canvas(240) for the middle square (centre 120,120); every coordinate, and touch, then "
                "follows it.")
    display = "display" in _USE.findall(src) and re.search(r"\.render\s*\(", src)
    if not display and not _SCREEN_CALL.search(src) and needs_screen:
        return "Show the result on startup with draw() or show(). Use a frame loop only for motion."
    return None


_LUA = re.compile(r"```(?:lua)?\s*\n(.*?)```", re.S)
GEN_TRIES = 3
LAYOUT = "layout: "         # display.lua's (and the size lint's) mark on a layout flaw, not a crash
LENIENT = "display_lenient=true -- Jarvis: its last try still had a layout flaw\n"
UNCHANGED = ("That is the installed revision, unchanged, and the request says it falls short. Find what in this code "
             "keeps the request from showing on the screen (a guessed size or width, a position off the canvas, text cut "
             "by its maxWidth, drawing hidden under later drawing) and return the whole corrected script.")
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
    """{name: source} of the libraries an app may use: the system UI's own (display, sfx...) and those
    Jarvis syncs (motion, picker...). The badge, its UI and Jarvis are released together."""
    lib = install._dir(ctx) / "lib"
    ui = {n: compact((lib / f"{n}.lua").read_bytes()) for n in sorted(SYSTEM_UI - SHELL_ONLY) if (lib / f"{n}.lua").is_file()}
    return {**ui, **install.libs(ctx)}


LOCAL_APP_ACTIVE = "Local app active. Go Home on the badge first."


def program_blocked(sess, create=False):
    """A local (USB) app blocks edits and resets. A new app replaces it; it stays in Kept with its
    saved state, and the badge still checks the request names the app it runs (@hash)."""
    if getattr(sess, "script_note", None) == "local app" and not create:
        return LOCAL_APP_ACTIVE
    return None


def language_note(request, dialogue=(), editing=False):
    """Which language the app's screen uses. Left to itself the writer picked Spanish for English
    requests (2026-12-09), so name it: the wearer's own last words, or the request's."""
    if editing:
        return ("Keep the app's on-screen language and its first comment (the app's name) unless this request "
                "asks to change them.")
    said = next((m["content"] for m in reversed(list(dialogue)) if m.get("role") == "user"
                 and isinstance(m.get("content"), str) and m["content"].strip()
                 and not m["content"].startswith("Badge answer")), "") or str(request)
    said = said.strip()[:200]
    return f"Write every word on the app's screen in {spoken_language(said)}. (The wearer said: «{said}»)"


def spoken_language(text):
    """The language to name for `text`, by its script: quoting the words alone still got Spanish."""
    if re.search(r"[\uac00-\ud7af]", text):
        return "Korean"
    if re.search(r"[\u3040-\u30ff]", text):
        return "Japanese"
    if re.search(r"[\u4e00-\u9fff]", text):
        return "Chinese, in the same characters (traditional or simplified) as the wearer's words"
    if re.fullmatch(r"[\x00-\x7f\u2018\u2019\u201c\u201d\u2013\u2014]*", text):
        return "English"
    return "the language of the wearer's words"


def reported(sess, ctx, digest, live):
    """What the badge said about revision `digest`, for an edit of it: the layout flaw it was installed
    with (rules relaxed after three tries) and, while it is the app on screen, its last runtime error.
    The wearer only says "it doesn't show"; these name the cause."""
    parts = []
    flaw = install.flaw_of(ctx, digest)
    if flaw:
        parts.append("It went in with its layout rules relaxed after this flaw, which is still in it and is "
                     "likely what the wearer sees: " + flaw)
    failed = getattr(sess, "script_failed", None)
    error = getattr(sess, "script_error", None)
    if (live and getattr(sess, "script_hash", None) == digest and error
            and failed and failed[1] == error):
        parts.append("While running it reported this error: " + install.brief(error))
    if not parts:
        return ""
    return "What the badge reported about this revision (fix the cause as part of this edit):\n- " + "\n- ".join(parts)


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
    err = await install.try_on(sess, ctx, earlier, settle=1.2, target=target, command="edit@" + target[0])
    if err:
        return {"ok": False, "error": err}
    grants.set_program(ctx, earlier, grants.recorded(ctx, earlier) or set(), "badge")
    install._write(ctx, earlier, history=True)
    install.remember_undo(ctx, header[1], current)
    return {"ok": True, "done": f"{header[2]} is back as it was before its last change"}


async def progress(sess, text):
    """What the badge shows while Jarvis writes an app ("" clears it): 10 to 20 s passed with only a
    thinking glow."""
    if sess is not None:
        with contextlib.suppress(Exception):
            await sess.send(P.SHELL_MSG, data={"caption": text})


async def program(hv, request, reset=False, allow=(), action="create", interaction="static", app_title=None):
    """badge_program: have the LLM write the badge's script for `request` and put it on the badge.
    allow: permissions the wearer asked for (grants.py; taken only in a turn the wearer started),
    on top of those the current program has. Returns the tool result for the LLM."""
    try:
        return await _program(hv, request, reset, allow, action, interaction, app_title)
    finally:
        await progress(_target(hv), "")


async def _program(hv, request, reset, allow, action, interaction, app_title):
    ctx = hv.ctx
    sess = _target(hv)
    if sess is None:
        return {"ok": False, "error": "no badge that runs programs is online"}
    before_sync = (sess.script_hash, getattr(sess, "script_note", None))
    await install.settled(sess)
    snapshot = getattr(hv, "app_at_request", before_sync)
    if app_title and action == "edit" and not reset:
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
    # An edit of the app on screen replaces it in place (tried on, retried, rolled back by the badge
    # on failure). An edit of another Kept app, or one switched away from meanwhile, waits in Kept.
    live = action == "edit" and not reset and snapshot == running and running[1] == "generated" and bool(running[0])
    stage = action == "edit" and not reset and snapshot[1] == "generated" and not live
    creating = action == "create" and not reset
    blocked = None if stage else program_blocked(sess, creating)
    if blocked:
        return {"ok": False, "error": blocked, "retryable": False}
    target = (sess.script_hash, getattr(sess, "script_note", None))
    if stage:
        target = snapshot
    elif (action in ("edit", "undo") or reset) and target != snapshot:
        return {"ok": False, "error": APP_CHANGED, "retryable": False}
    if reset:
        err = await install.try_on(sess, ctx, "", target=target, command="reset@" + target[0])
        if err:
            return {"ok": False, "error": err}
        install._write(ctx, "", history=True)
        return {"ok": True, "done": "the badge is back to its normal behaviour"}
    if action == "undo":
        return await _undo(sess, ctx, target)
    if action not in ("create", "edit"):
        return {"ok": False, "error": "Choose create, edit or undo."}
    current = ""
    if action == "edit":
        current = await _source(sess, ctx, target[0]) if stage or live else install.revision_source(ctx, sess, target[0])
    if action == "edit" and not current:
        return {"ok": False, "error": "The source for the requested revision is unavailable. The badge has kept its copy.",
                "retryable": False}
    header = APP_HEADER.match(current or "")
    managed = action == "create" or (target[1] == "generated" and header)
    if stage and not header:
        return {"ok": False, "error": "Missing identity for the requested revision."}
    app_id = header[1] if header else secrets.token_hex(16)
    command = ("new@" if action == "create" else "edit@" if managed else "save@") + target[0]
    asked = set(grants.clean(allow))
    if asked and not grants.wearer_turn():
        log.warning("badge: badge_program asked for %s outside a user's turn: not granted", ", ".join(sorted(asked)))
        asked = set()
    allowed = asked | (grants.recorded(ctx, current) or set())
    llm = ctx["llm"]
    libraries = program_libraries(ctx)
    system = prompts.gen_system(allowed, interaction=interaction)
    instruction = (
        "Edit the supplied revision. Its source defines this app. Use earlier dialogue to resolve "
        "references in the current request. Keep unrelated requests for other apps out of this edit. "
        "For a layout-only edit, preserve rules, local computation, service calls and callback behavior."
        if current else "Create a separate app."
    )
    messages = [{"role": "system", "content": system + "\n" + instruction}, *program_dialogue(hv)]
    if current:
        source = current[header.end():] if header else current
        messages.append({"role": "user", "content": "Source of the requested app revision:\n" + source})
        seen = reported(sess, ctx, target[0], live)
        if seen:
            messages.append({"role": "user", "content": seen})
    messages.append({"role": "user", "content": str(request)[:8000] + "\n\n"
                     + language_note(request, program_dialogue(hv), editing=bool(current))})
    t0 = time.monotonic()
    last_err = None
    flawed = None           # the last code whose only fault was its layout
    code = description = ""  # the last try's app and what it says it is
    name = app_title or (header[2] if header else "")
    await progress(sess, f"Updating {name}…" if name else "Writing your app…")
    for attempt in range(GEN_TRIES):
        if attempt and code and not stage and last_err != UNCHANGED and sess.script_hash == install.sha(code):
            # The badge answered after Jarvis stopped waiting: it runs this try after all.
            install._write(ctx, code, history=True)
            return {"ok": True, "done": description or "the app is running on the badge",
                    "permissions": grants.clean(allowed), "seconds": round(time.monotonic() - t0, 1)}
        if attempt:
            why = "Tidying the layout" if LAYOUT in (last_err or "") else "Fixing an error"
            await progress(sess, f"{why} ({attempt + 1}/{GEN_TRIES})…")
        blocked = None if stage else program_blocked(sess, creating)
        if blocked:
            return {"ok": False, "error": blocked, "retryable": False}
        try:
            # warmer on each retry: at 0.2 the model answered an error with the same program again
            text, _ = await llm.stream(messages, None, lambda s: None,
                                       overrides={"temperature": GEN_TEMPERATURES[attempt]})
        except Exception as e:                                        # noqa: BLE001
            return {"ok": False, "error": f"could not write it: {e}"}
        blocked = None if stage else program_blocked(sess, creating)
        if blocked:
            return {"ok": False, "error": blocked, "retryable": False}
        if live and target != (sess.script_hash, sess.script_note):
            live, stage = False, True          # the wearer switched apps meanwhile: wait in Kept instead
        if not stage and target != (sess.script_hash, sess.script_note):
            return {"ok": False, "error": APP_CHANGED, "retryable": False}
        code = _code_of(text)
        # An edit keeps its app's name (its header's title), whatever the writer's own comment says.
        description = (header[2] if header and current else "") or (_what(code) if code else "")
        if code and managed:
            title = header[2] if header else (description or request or "Jarvis app").splitlines()[0]
            title = " ".join(title.split()).encode("utf-8")[:96].decode("utf-8","ignore") or "Jarvis app"
            code = f"-- jarvis-app {app_id} {title}\n" + code
        last_err = (install.check(code) or lint(code, allowed, libraries, needs_screen=interaction != "background")) if code else "Return one complete Lua script and close its code block."
        if not last_err:
            if (stage or live) and code == current and attempt + 1 < GEN_TRIES:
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
                if managed:
                    install.remember_revision(ctx, code)
                grants.set_program(ctx, code, allowed, "badge")
                if stage:
                    return {"ok": True, "done": f"Update ready for {app_title or header[2]}. Tap its tile in Kept, then Apply & open.",
                            "permissions": grants.clean(allowed)}
                last_err = await install.try_on(sess, ctx, code, settle=1.2, target=target, command=command)
        log.info("badge: program attempt %d for %r: %s", attempt + 1, request[:80], last_err or "running")
        install._events(ctx).appendleft({"name": "program", "data": {"request": request[:200], "attempt": attempt + 1,
                                 "error": last_err, "bytes": len(code)},
                                 "t": time.strftime("%H:%M:%S")})
        if not last_err:
            install._write(ctx, code, history=True)
            if live:
                install.remember_undo(ctx, app_id, current)
            return {"ok": True, "done": description or "the app is running on the badge",
                    "permissions": grants.clean(allowed), "seconds": round(time.monotonic() - t0, 1)}
        if last_err in (LOCAL_APP_ACTIVE, APP_CHANGED):
            return {"ok": False, "error": last_err, "retryable": False}
        if code and LAYOUT in last_err:
            flawed = code
        if last_err == UNCHANGED:
            messages += [{"role": "assistant", "content": text}, {"role": "user", "content": UNCHANGED}]
            continue
        messages += [{"role": "assistant", "content": text},
                     {"role": "user", "content": f"The badge could not run it: {install.brief(last_err)}\n"
                                                 "Fix the cause and return the whole script. For an instruction or graphics work limit, "
                                                 "use native shapes, cache static drawing, and split expensive computation "
                                                 "across callbacks; do not repeat the same rendering loops."}]
    # Failed launches roll back on the badge. The server copy can be
    # missing, unreadable or older than the app in writable storage.
    blocked = program_blocked(sess, creating)
    if blocked:
        return {"ok": False, "error": blocked, "retryable": False}
    if not stage and target != (sess.script_hash, getattr(sess, "script_note", None)):
        return {"ok": False, "error": APP_CHANGED, "retryable": False}
    if flawed and not stage and LAYOUT in (last_err or ""):
        # Three layouts with a flaw: install the last one with the rules relaxed (logged, not fatal).
        # A crowded screen helps the wearer more than "the app did not work".
        head, _, body = flawed.partition("\n")
        code = head + "\n" + LENIENT + body if APP_HEADER.match(flawed) else LENIENT + flawed
        if not install.check(code):
            if managed:
                install.remember_revision(ctx, code)
            grants.set_program(ctx, code, allowed, "badge")
            err = await install.try_on(sess, ctx, code, settle=1.2, target=target, command=command)
            if not err:
                install.remember_flaw(ctx, install.sha(code), last_err)   # what a later "fix it" edit hears
                install._write(ctx, code, history=True)
                return {"ok": True, "done": (_what(flawed) or "the app is running on the badge")
                        + ". Some of its screen is crowded; ask to tidy its layout.",
                        "permissions": grants.clean(allowed), "seconds": round(time.monotonic() - t0, 1)}
            last_err = err
    return {"ok": False, "error": f"the app did not work: {last_err}"}
