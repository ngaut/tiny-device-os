"""Writing apps: lint, the generation loop with retries (program), languages, permissions."""
import asyncio
import contextlib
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
    bare = _BARE.search(src)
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
GEN_TRIES = 3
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


def language_note(request, dialogue=(), editing=False):
    """Which language the app's screen uses, named so the writer does not pick one: the wearer's own
    last words, or the request's."""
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

# What the badge says while the writer works: what it is fixing after a refusal, in the wearer's
# language. It said "Fixing an error (2/3)..." in English whatever went wrong and whoever asked.
FIXING = (
    ("ux-layout", "Making it fit the screen", "调整布局，让它放得下"),
    ("ux-cut", "Making the words fit", "让文字放得下"),
    ("ux-glyph", "Swapping signs the screen cannot draw", "换掉屏幕画不出的字符"),
    ("ux-main", "Choosing one main button", "只留一个主按钮"),
    ("ux-corner", "Rounding a hard corner", "把生硬的直角改圆"),
    ("ux-empty", "Drawing an empty area", "补上空白的画面"),
    ("ux-dead", "Wiring up a button", "修好没反应的按钮"),
    ("ux-slow", "Making it faster", "让它更流畅"),
    ("ux-stale", "Keeping the time up to date", "让时间保持最新"),
    ("ux-error", "Fixing a crash", "修复出错的地方"),
)


def caption(zh, name="", why=None, attempt=0, tries=0):
    """The badge's line while the writer works: writing or updating, else what it is fixing (why: the
    last refusal) and which try this is."""
    if why is None:
        if name:
            return f"正在更新{name}…" if zh else f"Updating {name}…"
        return "正在写应用…" if zh else "Writing your app…"
    said = next((z if zh else e for rule, e, z in FIXING if rule + ":" in why), None)
    if not said and re.search(r"attempt to|stack traceback|\bon (touch|start|tick|frame)\b", why):
        said = "修复出错的地方" if zh else "Fixing a crash"          # (the badge's own report of a crash)
    said = said or ("修正代码" if zh else "Fixing the code")
    return f"{said}（{attempt}/{tries}）…" if zh else f"{said} ({attempt}/{tries})…"

async def program(hv, request, reset=False, allow=(), action="create", interaction="static", app_title=None):
    """badge_program: have the LLM write the badge's script for `request` and put it on the badge.
    allow: permissions the wearer asked for (grants.py; taken only in a turn the wearer started),
    on top of those the current program has. Returns the tool result for the LLM."""
    try:
        return await _program(hv, request, reset, allow, action, interaction, app_title)
    finally:
        await progress(_target(hv), "")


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


async def _program(hv, request, reset, allow, action, interaction, app_title):
    if action not in ("create", "edit", "rebuild", "undo") and not reset:
        return {"ok": False, "error": "Choose create, edit, undo or rebuild."}
    a = await aim(hv, action, app_title, reset)
    if isinstance(a, dict):
        return a
    ctx, sess, target, live, stage, creating = a.ctx, a.sess, a.target, a.live, a.stage, a.creating
    current, header, app_id, command = a.current, a.header, a.app_id, a.command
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
            return {"ok": False, "error": "Jarvis has no record of what this app was asked to do (it is older than "
                    "that record). Ask for the change itself instead.", "retryable": False}
        request, interaction = vault.as_request(spec), spec.get("interaction") or interaction
    llm = ctx["llm"]
    libraries = program_libraries(ctx)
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
    messages = [{"role": "system", "content": system + "\n" + instruction}, *([] if rebuild else program_dialogue(hv))]
    if current and not rebuild:
        source = current[header.end():] if header else current
        messages.append({"role": "user", "content": "Source of the requested app revision:\n" + source})
        seen = reported(sess, ctx, target[0], live)
        if seen:
            messages.append({"role": "user", "content": seen})
    messages.append({"role": "user", "content": str(request)[:8000] + "\n\n"
                     + language_note(request, () if rebuild else program_dialogue(hv), editing=bool(current) and not rebuild)})

    def asked(code_):
        """The wearer's ask joins the app's intent (vault.py); a rebuild adds no new words."""
        vault.remember_ask(ctx, code_, action, "" if rebuild else request, interaction, allowed)
    t0 = time.monotonic()
    last_err = None
    code = description = ""  # the last try's app and what it says it is
    name = app_title or (header[2] if header else "")
    zh = bool(re.search(r"[\u4e00-\u9fff]", str(request) + name))
    await progress(sess, caption(zh, name))
    for attempt in range(GEN_TRIES):
        if attempt and code and not stage and last_err != UNCHANGED and sess.script_hash == install.sha(code):
            # The badge answered after Jarvis stopped waiting: it runs this try after all.
            asked(code)
            return {"ok": True, "done": description or "the app is running on the badge",
                    "permissions": grants.clean(allowed), "seconds": round(time.monotonic() - t0, 1)}
        if attempt:
            await progress(sess, caption(zh, name, last_err or "", attempt + 1, GEN_TRIES))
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
        if current and action == "edit" and text.strip().upper().startswith(NEW_APP):
            # The tool call said edit, the writer saw a different app: it is created as an app of its own,
            # and the open app and its name stay.
            log.info("badge: %r is a different app from %s: creating it instead", str(request)[:80], name or "the open app")
            return await _program(hv, request, reset, allow, "create", interaction, None)
        code = _code_of(text)
        # An edit keeps its app's name (its header's title), whatever the writer's own comment says.
        description = (header[2] if header and current else "") or (_what(code) if code else "")
        if code:
            title = header[2] if header else (description or request or "Jarvis app").splitlines()[0]
            title = " ".join(title.split()).encode("utf-8")[:96].decode("utf-8","ignore") or "Jarvis app"
            code = f"-- jarvis-app {app_id} {title}\n" + code
        last_err = (install.check(code) or lint(code, allowed, libraries)) if code else "Return one complete Lua app and close its code block."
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
                install.remember_revision(ctx, code, keep=False)      # the vault keeps it once the badge accepts it
                grants.set_program(ctx, code, allowed, "badge")
                if stage:
                    vault.keep(ctx, code)
                    asked(code)
                    return {"ok": True, "done": f"Update ready for {app_title or header[2]}. Tap its tile in Kept, then Apply & open.",
                            "permissions": grants.clean(allowed)}
                last_err = await install.try_on(sess, ctx, code, target=target, command=command)
        log.info("badge: program attempt %d for %r: %s", attempt + 1, request[:80], last_err or "running")
        tape.record(ctx, request=request, interaction=interaction, allowed=allowed, action=action,
                    attempt=attempt + 1, system=messages[0]["content"], text=text, outcome=last_err)
        install._events(ctx).appendleft({"name": "program", "data": {"request": request[:200], "attempt": attempt + 1,
                                 "error": last_err, "bytes": len(code)},
                                 "t": time.strftime("%H:%M:%S")})
        if not last_err:
            vault.keep(ctx, code)
            asked(code)
            if live:
                install.remember_undo(ctx, app_id, current)
            return {"ok": True, "done": description or "the app is running on the badge",
                    "permissions": grants.clean(allowed), "seconds": round(time.monotonic() - t0, 1)}
        if last_err in (LOCAL_APP_ACTIVE, APP_CHANGED):
            return {"ok": False, "error": last_err, "retryable": False}
        if last_err == UNCHANGED:
            messages += [{"role": "assistant", "content": text}, {"role": "user", "content": UNCHANGED}]
            continue
        messages += [{"role": "assistant", "content": text},
                     {"role": "user", "content": f"The badge could not run it: {install.brief(last_err)}\n"
                                                 "Fix the cause and return the whole app."}]
    # Failed launches roll back on the badge. The server copy can be
    # missing, unreadable or older than the app in writable storage.
    blocked = program_blocked(sess, creating)
    if blocked:
        return {"ok": False, "error": blocked, "retryable": False}
    if not stage and target != (sess.script_hash, getattr(sess, "script_note", None)):
        return {"ok": False, "error": APP_CHANGED, "retryable": False}
    # Nothing more happens in this turn (turn.py runs badge_program once): a promise to try again
    # would leave the wearer waiting for an app that never comes.
    return {"ok": False, "error": f"the app did not work: {last_err}", "retryable": False,
            "note": f"The writer already tried {GEN_TRIES} times and nothing more happens now. Tell the user in one "
                    "short sentence that it did not work and why, and that they can ask again; do not say you "
                    "will try again or adjust it."}
