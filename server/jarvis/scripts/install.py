"""Files the badge keeps and the app it runs: library sync, try-on, push, revisions, the admin API."""
import asyncio
import collections
import hashlib
import json
import logging
import re
import time
from pathlib import Path

from aiohttp import web

from .. import auth
from .. import grants
from .. import protocol as P
from ..lua_source import compact

log = logging.getLogger("jarvis.scripts")

MAX_CODE = P.LIMITS["script_code"]      # abi/kernel.toml
MAX_FILE = P.LIMITS["file_bytes"]
MAX_MSG = P.LIMITS["send_json"]         # what the badge's send() allows, used for script_msg too
STATUS_WAIT = 6.0               # the badge answers within its own 5 s load timeout
# An app install: the badge starts the app, checks it and commits it to flash before answering. That
# took 0.6 to 2.7 s, and 6.1 s for an animation while Jarvis was speaking (2026-12-10): at a 6 s wait
# Jarvis gave up on an app the badge was about to run.
INSTALL_WAIT = 20.0
_NAME = re.compile(r"^[A-Za-z0-9_-]{1,31}$")


def _dir(ctx):
    return Path(ctx["cfg"]["server"].get("scripts_dir") or "badge_scripts")


def path_for(ctx):
    return (ctx.get("app_dir") or _dir(ctx)) / "badge.lua"


# ---------------------------------------------------------------- files kept on the badge
# The Lua libraries (badge_scripts/lib/<name>.lua, in git). The system UI (abi/kernel.toml
# [names] system_ui) is one release installed over USB; Jarvis syncs the rest, the app libraries
# and the face style: hello names what the badge keeps ({name: SHA-256}) and sync_files sends what
# differs, each signed like a script (auth.file_sig).
_FILE = re.compile(r"^[a-z][a-z0-9_]{0,%d}$" % (P.LIMITS["file_name"] - 1))   # a library's name (badge_script_name_ok)
MAX_FILES = P.LIMITS["files"]
SHELL = "shell"                 # the system shell: a library the badge runs in a Lua state of its own
SYSTEM_UI = frozenset(P.NAMES["system_ui"])      # installed over USB, never synced
SHELL_ONLY = frozenset(P.NAMES["shell_only"])    # the shell's own: not for apps
SHELL_CALL_BASE = P.LIMITS["shell_call_base"]    # its requests to Jarvis: ids from here (trusted)


def libs(ctx):
    """{name: bytes} of the libraries Jarvis keeps on the badge: badge_scripts/lib's app libraries."""
    d = _dir(ctx) / "lib"
    out = {}
    for p in sorted(d.glob("*.lua")) if d.is_dir() else []:
        if _FILE.match(p.stem) and p.stem not in SYSTEM_UI:
            try:
                data = compact(p.read_bytes())
            except (OSError, UnicodeError):
                log.warning("cannot read library %s, keeping badge copy", p.stem)
                continue
            if not data.strip():
                continue
            if len(data) <= MAX_FILE:
                out[p.stem] = data
            else:
                log.warning("library %s is %d bytes, over the badge's %d: not sent", p.stem, len(data), MAX_FILE)
    if len(out) > MAX_FILES:
        raise ValueError(f"{len(out)} libraries to sync; the badge keeps {MAX_FILES}")
    return out


async def sync_files(sess, ctx):
    """Sync available libraries. Absence never authorizes deletion."""
    async with sess.files_lock:
        todo = [(n, d) for n, d in libs(ctx).items() if sess.files.get(n) != hashlib.sha256(d).hexdigest()]
        # Missing or empty files may be transient. Never infer a removal.
        if not todo:
            return None
        key = getattr(sess, "signing_key", None) or ctx["devices"].key_for(sess.device)
        cnonce, snonce = sess.nonces
        loop = asyncio.get_running_loop()
        for name, data in todo:
            fut = sess.file_waiters[name] = loop.create_future()
            try:
                text = data.decode("utf-8")
                body = {"data": text}
            except UnicodeDecodeError:
                import base64
                body = {"b64": base64.b64encode(data).decode()}
            await sess.send(P.FILE, name=name, sig=auth.file_sig(key, snonce, cnonce, name, data), **body)
            try:
                answer = await asyncio.wait_for(fut, STATUS_WAIT)
            except asyncio.TimeoutError:
                return f"the badge did not answer for the file {name}"
            finally:
                sess.file_waiters.pop(name, None)
            if not answer.get("ok"):
                log.warning("badge: file %s refused: %s", name, answer.get("error"))
                return f"the badge refused the file {name}: {answer.get('error')}"
        log.info("badge: files kept: %s", ", ".join(sorted(sess.files)) or "none")
        return None


def wanted(ctx):
    """The code the badge should run ("" for none)."""
    try:
        return path_for(ctx).read_text(encoding="utf-8-sig")    # an editor's BOM is not Lua
    except (OSError, ValueError, UnicodeDecodeError):
        return ""


def check(code, *, library=False):
    """Why the badge could not take `code` at all, or None."""
    size = len(code.encode())
    limit = MAX_FILE if library else MAX_CODE
    if size > limit:
        return f"the script is {size} bytes, the badge takes at most {limit}"
    if "\0" in code:
        return "Lua source cannot contain a NUL byte"
    return None


def transfer_wait(code, *, reading=False, install=False):
    """Allow a slow link to drain in addition to the badge's load and commit time. reading: the
    answer carries a source of unknown size (a Kept revision), up to the largest app escaped;
    install: the badge starts, checks and commits the app first."""
    wire_bytes = MAX_CODE * 6 if reading else len(json.dumps(code, ensure_ascii=False).encode()) if code else 0
    return (INSTALL_WAIT if install else STATUS_WAIT) + wire_bytes / (16 * 1024)


def sha(code):
    return hashlib.sha256(code.encode()).hexdigest() if code else ""


def _write(ctx, code, history=False):
    p = path_for(ctx)
    old = wanted(ctx) if history else None
    if history and old and old != code:
        h = p.parent / ".history"
        h.mkdir(parents=True, exist_ok=True)
        (h / f"badge-{time.strftime('%Y%m%d-%H%M%S')}.lua").write_text(old, encoding="utf-8")
        for stale in sorted(h.glob("badge-*.lua"))[:-20]:             # the last 20
            stale.unlink(missing_ok=True)
    if code:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(code, encoding="utf-8")
        tmp.replace(p)
    else:
        p.unlink(missing_ok=True)
    return old


async def try_on(sess, ctx, code, settle=0.0, *, target=None, command=None):
    """Send `code` to this badge and wait for its answer: None when it runs it, else the error.
    settle: then watch that long for a script_error (an error in its first events or timers)."""
    async with sess.install_lock:
        fut = sess.script_waiter = asyncio.get_running_loop().create_future()
        since = time.monotonic()
        try:
            if not await push(sess, ctx, code, target=target, command=command):
                return sess.script_error or "this badge does not run scripts"
            answer = await asyncio.wait_for(fut, transfer_wait(code, install=bool(code)))
        except asyncio.TimeoutError:
            # A late answer may already have arrived as the hello's script: then it runs this app.
            return None if code and sess.script_hash == sha(code) else "the badge did not answer"
        finally:
            sess.script_waiter = None
        if answer.get("ok") and sess.script_hash != sha(code):
            return APP_CHANGED
    if not answer.get("ok"):
        return answer.get("error") or "refused"
    if settle and code and not answer.get("startup_checked"):
        await asyncio.sleep(settle)                     # (an error may already be in: since, not None)
        if sess.script_failed and sess.script_failed[0] >= since:
            return sess.script_failed[1]
    return None


def _events(ctx):
    if "script_events" not in ctx:
        ctx["script_events"] = collections.deque(maxlen=100)
    return ctx["script_events"]


def _known(sess, code):
    """The badge runs (or is about to run) the program `code`: grants.running."""
    sess.programs[sha(code)] = code
    while len(sess.programs) > 8:
        sess.programs.pop(next(iter(sess.programs)))


async def push(sess, ctx, code, *, target=None, command=None):
    """Send the program `code` to this badge, and it answers script_status. False if it cannot take
    scripts."""
    if getattr(sess, "script_hash", None) is None:
        return False
    why = await sync_files(sess, ctx)                   # the libraries first
    if why:
        sess.script_error = why
        return False
    why = check(code)
    if why:
        sess.script_error = why
        log.warning("badge: script not sent: %s", why)
        return False
    if target is not None and target != (sess.script_hash, sess.script_note):
        sess.script_error = APP_CHANGED
        return False
    # What the old program told Jarvis goes with it: its status line, and its commands (the program
    # the badge then runs, new or kept, sends its own when it starts: lua_runtime.c replays "online").
    sess.script_status = None
    sess.script_commands = []
    _known(sess, code)
    key = getattr(sess, "signing_key", None) or ctx["devices"].key_for(sess.device)
    cnonce, snonce = sess.nonces
    # The name is covered by the signature. An ordinary empty update
    # must never be mistaken for a deliberate removal by the badge.
    name = command or (sess.node[:31] if code else "reset")
    await sess.send(P.SCRIPT, name=name, code=code, sig=auth.script_sig(key, snonce, cnonce, name, code))
    log.info("badge: sent script (%d bytes, %s)", len(code), sha(code)[:12] or "remove")
    return True


# None of these is an instruction to delete.
LOCAL_NOTES = ("parked", "local app", "generated")
APP_CHANGED = "App changed. Open the intended app and try again."
APP_HEADER = re.compile(r"^-- jarvis-app ([0-9a-f]{32}) ([^\r\n]+)\n")


def revision_source(ctx, sess, digest=None):
    """Only use bytes that match the revision the authenticated badge reports."""
    digest = sess.script_hash if digest is None else digest
    if not digest or not re.fullmatch(r"[0-9a-f]{64}", digest):
        return None
    source = (getattr(sess, "programs", {}) or {}).get(digest) or wanted(ctx)
    if sha(source) == digest:
        return source
    try:
        source = (path_for(ctx).parent / ".revisions" / digest).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    return source if sha(source) == digest else None


async def revision_request(sess, ctx, operation, digest="", code=""):
    """Authenticate a Kept revision read or stage. Neither changes the running session."""
    if operation != "catalog" and not re.fullmatch(r"[0-9a-f]{64}", digest or ""):
        return {"error": APP_CHANGED}
    why = check(code)
    if why:
        return {"error": why}
    name = operation if operation == "catalog" else f"{operation}@{digest}"
    key = getattr(sess, "signing_key", None) or ctx["devices"].key_for(sess.device)
    cn, sn = sess.nonces
    async with sess.install_lock:
        reply = asyncio.get_running_loop().create_future()
        sess.revision_waiter = (name, reply)
        try:
            await sess.send(P.SCRIPT, name=name, code=code, sig=auth.script_sig(key, sn, cn, name, code))
            return await asyncio.wait_for(reply, transfer_wait(code, reading=operation == "source"))
        except asyncio.TimeoutError:
            return {"error": "The badge did not acknowledge the revision. Check Kept before retrying."}
        finally:
            sess.revision_waiter = None


def remember_revision(ctx, code):
    folder = path_for(ctx).parent / ".revisions"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / sha(code)
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(code, encoding="utf-8")
    tmp.replace(dest)


def brief(err):
    """A badge error as the writer needs it: a layout flaw without the library's own traceback (its
    frames are display.lua's, not the app's); a crash keeps its traceback, which names the app's lines."""
    err = str(err or "")
    if "layout: " in err:
        err = err.split("\nstack traceback:", 1)[0]
    return err.strip()[:800]


def _flaws_file(ctx):
    return path_for(ctx).parent / ".revisions" / "flaws.json"


def remember_flaw(ctx, digest, flaw):
    """Revision `digest` went in with its layout rules relaxed because of `flaw`: an edit hears it."""
    path = _flaws_file(ctx)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        flaws = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        flaws = {}
    flaws.pop(digest, None)
    flaws[digest] = brief(flaw)
    flaws = dict(list(flaws.items())[-64:])                          # the latest few apps' worth
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(flaws, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def flaw_of(ctx, digest):
    """The layout flaw revision `digest` was installed with, or ""."""
    try:
        return json.loads(_flaws_file(ctx).read_text(encoding="utf-8")).get(digest) or ""
    except (OSError, ValueError, AttributeError):
        return ""


def _undo_file(ctx):
    return path_for(ctx).parent / ".revisions" / "undo.json"


def remember_undo(ctx, app_id, code):
    """An edit replaced the app `app_id`, which was `code`: "undo that" puts it back."""
    remember_revision(ctx, code)
    path = _undo_file(ctx)
    try:
        undo = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        undo = {}
    undo[app_id] = sha(code)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(undo), encoding="utf-8")
    tmp.replace(path)


def undo_of(ctx, app_id):
    """The revision the app `app_id` had before its last change, or None."""
    try:
        return json.loads(_undo_file(ctx).read_text(encoding="utf-8")).get(app_id)
    except (OSError, ValueError, AttributeError):
        return None



def activity(sess, ctx, state):
    """Update the running app from kernel state without changing stored programs."""
    if not isinstance(state, dict) or getattr(sess, "script_hash", None) is None:
        return
    h, note = state.get("hash"), state.get("note")
    if (not isinstance(h, str) or (h and not re.fullmatch(r"[0-9a-f]{64}", h))
            or note not in ("", "parked", "local app", "generated") or (note == "parked" and h)):
        return
    if (h, note) == (sess.script_hash, getattr(sess, "script_note", None) or ""):
        return
    sess.script_hash, sess.script_note = h, note or None
    sess.script_commands = []
    sess.script_status = sess.script_error = None
    if note == "parked":
        _events(ctx).appendleft({"name": "home", "data": None, "t": time.strftime("%H:%M:%S")})
    elif h and note in ("", "generated"):
        code = revision_source(ctx, sess) or ""
        if sha(code) == h:
            _known(sess, code)


async def sync(sess, ctx):
    """On connect, only replace the app if the server has a nonblank copy."""
    have = getattr(sess, "script_hash", None)
    if have is None:
        return
    if getattr(sess, "script_note", None) == "generated":
        source = revision_source(ctx, sess)
        if source:
            _known(sess, source)
        if sess.files is not None:
            await sync_files(sess, ctx)
        return
    if getattr(sess, "script_note", None) in LOCAL_NOTES:
        log.info("badge: preserving local navigation on reconnect")
        return
    code = wanted(ctx)
    if have and sha(code) == have:   # what it runs now, before any wait: its calls
        _known(sess, code)           # during the sync need its permissions
    if sess.files is not None:
        why = await sync_files(sess, ctx)
        if why:
            log.warning("badge: %s", why)
    note = getattr(sess, "script_note", None)
    if note in LOCAL_NOTES or sess.script_hash != have:
        return
    if note:            # e.g. it stopped its script after a crash: only an explicit /api/script sends one
        sess.script_error = note
        log.warning("badge: no script: %s (POST /api/script to send it again)", note)
        _events(ctx).appendleft({"name": "script_note", "data": note, "t": time.strftime("%H:%M:%S")})
        return
    code = wanted(ctx)
    # Re-read after library sync. Missing, unreadable or truncated server state
    # must never produce a signed removal. Explicit stops use push directly.
    if APP_HEADER.match(code):
        return  # Kept catalog entries launch only by explicit selection.
    if not code.strip():
        if have:
            log.info("badge: keeping installed app (no readable, nonblank server copy)")
        return
    if sha(code) != have:
        await push(sess, ctx, code)
    else:
        _known(sess, code)                                  # it runs it already


def handle(sess, ctx, m):
    t = m.get("type")
    if t == P.FILE_STATUS:
        name = str(m.get("name") or "")
        if m.get("ok") and sess.files is not None and _FILE.match(name):
            if m.get("hash"):
                sess.files[name] = str(m["hash"])
            else:
                sess.files.pop(name, None)
        w = sess.file_waiters.get(name)
        if w is not None and not w.done():
            w.set_result({"ok": bool(m.get("ok")), "error": m.get("error")})
        return
    if t == P.SCRIPT_CALL:
        task = asyncio.create_task(runtime.answer_call(sess, ctx, m))
        ctx.setdefault("script_tasks", set()).add(task)
        task.add_done_callback(ctx["script_tasks"].discard)
        return
    if t == P.SCRIPT_STATUS:
        name = m.get("name")
        if isinstance(name, str) and (name == "catalog" or name.startswith(("stage@", "source@"))):
            waiter = getattr(sess, "revision_waiter", None)
            if waiter and waiter[0] == name and not waiter[1].done():
                waiter[1].set_result(m)
            return
        h = m.get("hash")
        sess.script_hash = h if isinstance(h, str) else ""
        sess.script_error = None if m.get("ok") else str(m.get("error") or "failed")
        if sess.script_error:
            log.warning("badge: script refused: %s", sess.script_error)
        else:
            log.info("badge: script running (%s)", sess.script_hash[:12] or "none")
        ev = {"name": "script_status", "data": {"ok": bool(m.get("ok")), "error": sess.script_error}}
        if m.get("ok"):
            sess.script_note = m.get("note") or None
        w = getattr(sess, "script_waiter", None)
        if w is not None and not w.done():
            w.set_result({**ev["data"], "startup_checked": m.get("startup_checked") is True})
    else:
        ev = {"name": str(m.get("name") or "?")[:47], "data": m.get("data")}
        if ev["name"] == "script_error":
            sess.script_error = str(ev["data"])[:500]
            sess.script_failed = (time.monotonic(), sess.script_error)
            log.warning("badge: script error: %s", sess.script_error)
        elif ev["name"] == "shell_error":                                 # the system shell's, not the program's
            sess.shell_error = str(ev["data"])[:500]
            log.warning("badge: shell error: %s", sess.shell_error)
        elif ev["name"] == "shell_started":                               # it lost what it showed: again
            sess.shell_error = None
            sess.shell_up.set()
            log.info("badge: shell running")
            widgets.reshow(sess)
        else:
            log.info("badge: script event %s %s", ev["name"],
                     json.dumps(ev["data"], ensure_ascii=False)[:200])
            d = ev["data"] if isinstance(ev["data"], dict) else {}
            if ev["name"] == "ask_answer" and sess.asking:                # the shell: a tap on badge_ask's options
                sess.asking.tapped(d)
            if (ev["name"] == "widget_closed" and sess.asking and d.get("id") == sess.asking.widget_id
                    and d.get("why") in ("cancel", "offline")):
                sess.asking.came.put_nowait(None)
            if sess.widget and d.get("id") == sess.widget.get("id"):     # the shell: the widget's end
                if ev["name"] == "widget_closed":
                    sess.widget = None
                elif ev["name"] == "widget_done":
                    sess.widget["done"] = True
            from .. import standing                          # (standing imports nothing of ours at the top)
            standing.event(ctx, "badge:" + ev["name"])
    ev.update(t=time.strftime("%H:%M:%S"))
    _events(ctx).appendleft(ev)


def _sessions(ctx):
    return list(ctx["sessions"].values())


def setup(app, ctx_key):
    async def body_of(request):
        try:
            b = await request.json()
            if not isinstance(b, dict):
                raise ValueError
            return b
        except (ValueError, TypeError) as e:
            raise web.HTTPBadRequest(text=json.dumps({"ok": False, "error": str(e) or "bad request"}),
                                     content_type="application/json")

    async def api_script(request):
        ctx = request["badge_ctx"]
        b = await body_of(request)
        code = b.get("code")
        if not isinstance(code, str) or len(code.encode()) > MAX_CODE:
            return web.json_response({"ok": False, "error": f"code is text, at most {MAX_CODE} bytes"}, status=400)
        why = check(code)
        if why:
            return web.json_response({"ok": False, "error": why}, status=400)
        allow = b.get("allow", list(grants.PERMS))            # the admin API: all, unless it names less
        if not isinstance(allow, list) or any(a not in grants.PERMS for a in allow):
            return web.json_response({"ok": False, "error": f"allow: a list of {', '.join(grants.PERMS)}"}, status=400)
        if code:
            grants.set_program(ctx, code, allow, "badge")
        sessions = list(_sessions(ctx))
        errors = await asyncio.gather(*(try_on(s, ctx, code) for s in sessions))
        sent = [s.id for s in sessions]
        if any(errors):
            return web.json_response({"ok": False, "error": next(e for e in errors if e),
                                      "sent": sent}, status=422)
        _write(ctx, code)
        return web.json_response({"ok": True, "hash": sha(code), "sent": sent})

    async def api_script_msg(request):
        ctx = request["badge_ctx"]
        b = await body_of(request)
        data = b.get("data")
        if len(json.dumps(data)) > MAX_MSG or runtime._depth(data) > runtime.JSON_DEPTH:
            return web.json_response({"ok": False, "error": f"data is at most {MAX_MSG} bytes of JSON, "
                                      f"{runtime.JSON_DEPTH} levels deep"}, status=400)
        sent = []
        for s in _sessions(ctx):
            if getattr(s, "script_hash", None):
                await s.send(P.SCRIPT_MSG, data=data)
                sent.append(s.id)
        if not sent:
            return web.json_response({"ok": False, "error": "the badge is not online with a script"}, status=409)
        return web.json_response({"ok": True, "sent": sent})

    async def api_scripts(request):
        ctx = request["badge_ctx"]
        root = _dir(ctx)
        code = wanted(ctx)
        files = [{"file": path_for(ctx).name, "bytes": len(code.encode()), "hash": sha(code)}] if code else []
        online = [{"session": s.id,
                   "runs": getattr(s, "script_hash", None), "error": getattr(s, "script_error", None),
                   "current": getattr(s, "script_hash", None) == sha(wanted(ctx)),
                   "files": getattr(s, "files", None),
                   "shell_error": getattr(s, "shell_error", None)}
                  for s in ctx["sessions"].values() if getattr(s, "script_hash", None) is not None]
        return web.json_response({"dir": str(root), "files": files, "online": online, "events": list(_events(ctx))})

    app.router.add_post("/api/script", api_script)
    app.router.add_post("/api/script-msg", api_script_msg)
    app.router.add_get("/api/scripts", api_scripts)


async def settled(sess, wait=120.0):
    """After the connection's own sync (libraries, its program): a program sent before it
    ends would be replaced by the one the sync sends."""
    task = getattr(sess, "sync_task", None)
    if task is not None and not task.done() and task is not asyncio.current_task():
        try:
            await asyncio.wait_for(asyncio.shield(task), wait)
        except asyncio.CancelledError:
            if not task.cancelled():                     # we were cancelled, not the sync
                raise
        except Exception:                                # noqa: BLE001 (a timeout; the sync logs its own errors)
            pass


# Called at run time only; imported last because they read this module's constants.
from . import runtime, widgets  # noqa: E402
