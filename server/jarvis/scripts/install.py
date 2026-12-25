"""Files the badge keeps and the app it runs: library sync, try-on, push, revisions, the admin API."""
import asyncio
import collections
import hashlib
import json
import logging
import re
import secrets
import time
from pathlib import Path

from aiohttp import web

from .. import auth
from .. import grants
from .. import protocol as P
from .. import vault
from ..lua_source import compact

log = logging.getLogger("jarvis.scripts")

MAX_CODE = P.LIMITS["script_code"]      # abi/kernel.toml
MAX_FILE = P.LIMITS["file_bytes"]
MAX_MSG = P.LIMITS["send_json"]         # what the badge's send() allows, used for script_msg too
STATUS_WAIT = 6.0               # the badge answers within its own 5 s load timeout
# An app install: the badge starts the app, checks it and commits it to flash before answering, which
# takes seconds (longer for an animation while Jarvis speaks).
INSTALL_WAIT = 20.0
_NAME = re.compile(r"^[A-Za-z0-9_-]{1,31}$")


def _dir(ctx):
    return Path(ctx["cfg"]["server"].get("scripts_dir") or "badge_scripts")


def app_dir(ctx):
    """Where Jarvis keeps what it knows of this badge's apps: .revisions/ (every version it installed),
    the undo record and the memory (memory.py: memory.json)."""
    return ctx.get("app_dir") or _dir(ctx)


# ---------------------------------------------------------------- files kept on the badge
# The Lua libraries (badge_scripts/lib/<name>.lua, in git). The system UI (abi/kernel.toml
# [names] system_ui) is one release installed over USB; Jarvis syncs the rest, the app libraries
# and the face style: hello names what the badge keeps ({name: SHA-256}) and sync_files sends what
# differs, each signed like a script (auth.file_sig).
_FILE = re.compile(r"^[a-z][a-z0-9_]{0,%d}$" % (P.LIMITS["file_name"] - 1))   # a library's name (badge_script_name_ok)
MAX_FILES = P.LIMITS["files"]
SYSTEM_UI = frozenset(P.NAMES["system_ui"])      # installed over USB, never synced
APP_UI = frozenset(P.NAMES["app_ui"])            # the system UI an app may use(); the rest is the shell's or ui's own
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


def retired(ctx, names):
    """The badge's libraries Jarvis no longer has (no lib/<name>.lua at all), to remove from it. An
    unreadable or blank file may be transient and keeps the badge's copy; so does a library folder
    that is missing or holds none."""
    d = _dir(ctx) / "lib"
    present = {p.stem for p in d.glob("*.lua")} if d.is_dir() else set()
    if not present:
        return []
    return sorted(n for n in names if _FILE.match(n) and n not in present and n not in SYSTEM_UI)


async def sync_files(sess, ctx):
    """Sync available libraries and the check's samples, and remove those Jarvis no longer has
    (retired)."""
    async with sess.files_lock:
        keep = libs(ctx) | samples.files(sess)
        todo = [(n, d) for n, d in keep.items() if sess.files.get(n) != hashlib.sha256(d).hexdigest()]
        gone = set(retired(ctx, sess.files)) | {samples.NAME}         # (the samples go with the install)
        todo += [(n, b"") for n in sorted(gone) if sess.files.get(n) and n not in keep]   # (empty removes it)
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


async def try_on(sess, ctx, code, *, target=None, command=None):
    """Send `code` to this badge and wait for its answer: None when it runs it, else the error (the
    badge checks an app before it runs it: badge_scripts/DESIGN.md). The check may first ask what a
    URL the app fetches answers (samples.py): fetched, and the app tried on again."""
    learn = samples.fetches(code) and getattr(sess, "files", None) is not None
    err = None
    try:
        for round_ in range(samples.ROUNDS + 1):
            sess.samples_on, sess.samples_last = learn, round_ == samples.ROUNDS    # last: the rest answer {}
            err = await _try_once(sess, ctx, code, target=target, command=command)
            url = samples.wanted(err) if learn and not sess.samples_last else None
            if not url:
                return err
            await samples.learn(sess, ctx, url)
        return err
    finally:
        if getattr(sess, "samples_on", False):
            sess.samples_on = False
            try:
                await sync_files(sess, ctx)             # (an install from Kept answers {} again)
            except Exception as e:                      # noqa: BLE001 (the next sync retries)
                log.warning("badge: the check's samples not removed: %r", e)


async def _try_once(sess, ctx, code, *, target=None, command=None):
    async with sess.install_lock:
        fut = sess.script_waiter = asyncio.get_running_loop().create_future()
        try:
            if not await push(sess, ctx, code, target=target, command=command):
                return sess.script_error or "this badge does not run scripts"
            answer = await asyncio.wait_for(fut, transfer_wait(code, install=bool(code)))
        except asyncio.TimeoutError:
            # A late answer may already have arrived as the hello's script: then it runs this app. Or
            # the link dropped with the answer on it and the badge came back on a new connection,
            # whose hello names the app (an install said "did not answer" though the app ran).
            return None if code and runs_now(ctx, sess, code) else "the badge did not answer"
        finally:
            sess.script_waiter = None
        if answer.get("ok") and sess.script_hash != sha(code):
            return APP_CHANGED
    if not answer.get("ok"):
        return answer.get("error") or "refused"
    return None


async def open_app(sess, ctx, digest):
    """Open the Kept app whose tile ID is `digest` (open@, an ID from the `tiles` read: a Jarvis app's
    revision or a USB/Inbox app's digest; the badge launches it as a tap on its tile would).
    None when it runs, else the error."""
    answer = await _tile_command(sess, ctx, "open", digest)
    if isinstance(answer, str):
        return answer
    if answer is None:
        return None if sess.script_hash == digest else "the badge did not answer"
    if not answer.get("ok"):
        return answer.get("error") or "refused"
    return None if sess.script_hash == digest else APP_CHANGED


async def trash_app(sess, ctx, digest):
    """Move the Kept app whose tile ID is `digest` to Trash (trash@: the Trash button's job; it stays
    there, its data with it, until restored or Trash is emptied). None when moved, else the error."""
    answer = await _tile_command(sess, ctx, "trash", digest)
    if isinstance(answer, str):
        return answer
    if answer is None:
        return "the badge did not answer"
    return None if answer.get("ok") else (answer.get("error") or "refused")


async def _tile_command(sess, ctx, verb, digest):
    """A signed <verb>@<tile id> with an empty body: the badge's answer, None when it gave none, or
    an error to say."""
    if not re.fullmatch(r"[0-9a-f]{64}", digest or ""):
        return "That app is not in Kept."
    if getattr(sess, "script_hash", None) is None:
        return "this badge does not run apps"
    command = f"{verb}@{digest}"
    async with sess.install_lock:
        fut = sess.script_waiter = asyncio.get_running_loop().create_future()
        try:
            key = getattr(sess, "signing_key", None) or ctx["devices"].key_for(sess.device)
            cnonce, snonce = sess.nonces
            await sess.send(P.SCRIPT, name=command, code="", sig=auth.script_sig(key, snonce, cnonce, command, ""))
            return await asyncio.wait_for(fut, STATUS_WAIT + 4)
        except asyncio.TimeoutError:
            return None
        finally:
            sess.script_waiter = None


def runs_now(ctx, sess, code):
    """Does this badge run `code`, on this connection or on the one it came back on?"""
    digest = sha(code)
    return any(getattr(s, "script_hash", None) == digest for s in (sess, *ctx.get("sessions", {}).values())
               if s is sess or (getattr(s, "device", None) and s.device == sess.device))


def _events(ctx):
    if "script_events" not in ctx:
        ctx["script_events"] = collections.deque(maxlen=100)
    return ctx["script_events"]


def _known(sess, code):
    """The badge runs (or is about to run) the program `code`: grants.running."""
    sess.programs[sha(code)] = code
    while len(sess.programs) > 8:
        sess.programs.pop(next(iter(sess.programs)))


async def push(sess, ctx, code, *, target=None, command):
    """Send the program `code` to this badge with `command` (new@, edit@ or reset@ and the hash of
    the app it changes: app_host.c install_remote), and it answers script_status. False if it
    cannot take scripts."""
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
    # The command is covered by the signature: a captured install cannot be replayed as another.
    await sess.send(P.SCRIPT, name=command, code=code, sig=auth.script_sig(key, snonce, cnonce, command, code))
    log.info("badge: sent script (%d bytes, %s)", len(code), sha(code)[:12] or "remove")
    return True


APP_CHANGED = "App changed. Open the intended app and try again."
APP_HEADER = re.compile(r"^-- jarvis-app ([0-9a-f]{32}) ([^\r\n]+)\n")


def revision_source(ctx, sess, digest=None):
    """Only use bytes that match the revision the authenticated badge reports."""
    digest = sess.script_hash if digest is None else digest
    if not digest or not re.fullmatch(r"[0-9a-f]{64}", digest):
        return None
    source = (getattr(sess, "programs", {}) or {}).get(digest)
    if source and sha(source) == digest:
        return source
    try:
        source = (app_dir(ctx) / ".revisions" / digest).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    return source if sha(source) == digest else None


async def revision_request(sess, ctx, operation, digest="", code=""):
    """Authenticate a Kept revision read or stage. Neither changes the running session."""
    listing = operation in ("catalog", "tiles", "screen")
    if not listing and not re.fullmatch(r"[0-9a-f]{64}", digest or ""):
        return {"error": APP_CHANGED}
    why = check(code)
    if why:
        return {"error": why}
    name = operation if listing else f"{operation}@{digest}"
    key = getattr(sess, "signing_key", None) or ctx["devices"].key_for(sess.device)
    cn, sn = sess.nonces
    async with sess.install_lock:
        reply = asyncio.get_running_loop().create_future()
        sess.revision_waiter = (name, reply)
        try:
            await sess.send(P.SCRIPT, name=name, code=code, sig=auth.script_sig(key, sn, cn, name, code))
            return await asyncio.wait_for(reply, transfer_wait(code, reading=operation in ("source", "data", "screen")))
        except asyncio.TimeoutError:
            return {"error": "The badge did not acknowledge the revision. Check Kept before retrying."}
        finally:
            sess.revision_waiter = None


def remember_revision(ctx, code, keep=True):
    """The revision's source, for the badge to ask back and for undo. keep: into the vault too, which
    lists apps to restore; the writer passes False for an attempt the badge has not accepted yet."""
    folder = app_dir(ctx) / ".revisions"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / sha(code)
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(code, encoding="utf-8")
    tmp.replace(dest)
    if keep:
        vault.keep(ctx, code)


def brief(err):
    """A badge error as the writer needs it: a layout flaw without the library's own traceback (its
    frames are display.lua's, not the app's); a crash keeps its traceback, which names the app's lines."""
    err = str(err or "")
    if "layout: " in err:
        err = err.split("\nstack traceback:", 1)[0]
    return err.strip()[:P.LIMITS["error_text"]]             # (all the badge passes on: every flaw, the screen)


def _undo_file(ctx):
    return app_dir(ctx) / ".revisions" / "undo.json"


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
    from .. import usage
    usage.on_activity(sess, ctx, h, note)                # (which apps the wearer uses: usage.py)
    sess.script_commands = []
    sess.script_status = sess.script_error = None
    if note == "parked":
        _events(ctx).appendleft({"name": "home", "data": None, "t": time.strftime("%H:%M:%S")})
        from .. import home
        home.later(ctx, sess, "home")                    # (back Home: what an app line reads may have changed)
    elif h and note in ("", "generated"):
        code = revision_source(ctx, sess) or ""
        if sha(code) == h:
            _known(sess, code)


def _language(ctx, sess, d):
    """The shell's language and which words of it it keeps: Jarvis speaks it, and sends the words."""
    from .. import words
    from ..badge import set_language
    d = d if isinstance(d, dict) else {}
    set_language(ctx, sess, d.get("lang"))
    words.offer(ctx, sess, d.get("lang"), str(d.get("words") or ""))


async def sync(sess, ctx):
    """On connect: what Jarvis knows of the app the badge runs, and the libraries. Jarvis never starts
    an app here: the badge starts the one that ran last itself (app_host.c app_host_boot)."""
    if getattr(sess, "script_hash", None) is None:
        return
    source = revision_source(ctx, sess)
    if source:
        _known(sess, source)                 # its calls during the sync need its permissions
    if sess.files is not None:
        why = await sync_files(sess, ctx)
        if why:
            log.warning("badge: %s", why)


ADMIN_TITLE = "Mac app"


def as_app(ctx, code, title=None):
    """`code` as a Jarvis app: its own `-- jarvis-app <id> <title>` line, or one added. The admin's
    programs share an id while one stays open, so pushing again edits it in place."""
    if not code or APP_HEADER.match(code):
        return code
    app_id = ctx.setdefault("admin_app", secrets.token_hex(16))
    title = " ".join(str(title or ADMIN_TITLE).split()).encode()[:96].decode("utf-8", "ignore") or ADMIN_TITLE
    return f"-- jarvis-app {app_id} {title}\n" + code


def _runs(ctx, sess, app_id):
    """Does this badge have the Jarvis app `app_id` open?"""
    if not app_id or getattr(sess, "script_note", None) != "generated":
        return False
    header = APP_HEADER.match(revision_source(ctx, sess) or "")
    return bool(header) and header[1] == app_id


async def install_app(sess, ctx, code):
    """Install the Jarvis app `code` (as_app) on this badge: an edit of the open app when it is the
    same app (its id), else a new one in Kept. "" goes Home. None when it runs, else the error."""
    if not code:
        return await try_on(sess, ctx, "", command="reset")
    target = (sess.script_hash, getattr(sess, "script_note", None))
    if _runs(ctx, sess, APP_HEADER.match(code)[1]):
        return await try_on(sess, ctx, code, target=target, command="edit@" + target[0])
    return await try_on(sess, ctx, code, target=target, command="new@" + (target[0] or ""))


# ---------------------------------------------------------------- the shell's own events
# What the shell (and the kernel, for an app's crash) tells Jarvis with send(): abi/kernel.toml
# shell_events, which the kernel refuses from apps. One handler each, (sess, ctx, data).
def _script_error(sess, ctx, data):
    sess.script_error = str(data)[:500]
    sess.script_failed = (time.monotonic(), sess.script_error)
    log.warning("badge: script error: %s", sess.script_error)
    repair.crashed(sess, ctx, sess.script_error)                 # (a Jarvis app: offer the fix)


def _shell_error(sess, ctx, data):                               # the system shell's, not the program's
    sess.shell_error = str(data)[:500]
    log.warning("badge: shell error: %s", sess.shell_error)


def _shell_started(sess, ctx, data):                             # it lost what it showed: again
    _language(ctx, sess, data)
    sess.shell_error = None
    sess.shell_up.set()
    log.info("badge: shell running")
    widgets.reshow(sess)
    from .. import face, home, standing
    home.later(ctx, sess, "shell")
    standing.on_shell(sess)
    task = asyncio.create_task(face.on_shell(ctx, sess))     # (its face, if Jarvis restyled it)
    ctx.setdefault("script_tasks", set()).add(task)
    task.add_done_callback(ctx["script_tasks"].discard)


def _dict(data):
    return data if isinstance(data, dict) else {}


def _back(sess, ctx, data):                                      # woken by a hand after a while (initiative.py)
    d = _dict(data)
    if isinstance(d.get("away_min"), (int, float)) and not isinstance(d["away_min"], bool):
        from .. import events
        events.publish(ctx, "back", {"away_min": int(d["away_min"])})


def _ask_answer(sess, ctx, data):                                # a tap on badge_ask's options
    if sess.asking:
        sess.asking.tapped(_dict(data))


def _widget_closed(sess, ctx, data):
    d = _dict(data)
    if sess.asking and d.get("id") == sess.asking.widget_id and d.get("why") in ("cancel", "offline"):
        sess.asking.came.put_nowait(None)
    if d.get("why") == "error":
        log.warning("badge: shell error: a badge_show screen could not be built: %s", str(d.get("error"))[:200])
    if sess.widget and d.get("id") == sess.widget.get("id"):
        sess.widget = None


def _widget_done(sess, ctx, data):
    if sess.widget and _dict(data).get("id") == sess.widget.get("id"):
        sess.widget["done"] = True


def _due(sess, ctx, data):                                       # its link is up for a reminder due in a moment
    log.info("badge: awake for standing #%s", _dict(data).get("id"))   # (standing.tick runs it)


def _rang(sess, ctx, data):                                      # what it rang by itself, Jarvis out of reach
    from .. import standing
    task = asyncio.create_task(standing.on_rang(ctx, sess, data))
    ctx.setdefault("script_tasks", set()).add(task)
    task.add_done_callback(ctx["script_tasks"].discard)


SHELL_EVENTS = {"script_error": _script_error, "shell_error": _shell_error, "shell_started": _shell_started,
                "language": lambda sess, ctx, data: _language(ctx, sess, _dict(data)), "back": _back,
                "ask_answer": _ask_answer, "widget_closed": _widget_closed, "widget_done": _widget_done,
                "due": _due, "rang": _rang}
assert set(SHELL_EVENTS) == set(P.NAMES["shell_events"]), "abi/kernel.toml shell_events and their handlers"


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
        if isinstance(name, str) and (name in ("catalog", "tiles", "screen") or name.startswith(("stage@", "source@", "data@"))):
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
            from .. import usage
            usage.on_activity(sess, ctx, sess.script_hash, m.get("note") or "")   # (also told as activity)
        w = getattr(sess, "script_waiter", None)
        if w is not None and not w.done():
            w.set_result(dict(ev["data"]))
    else:
        ev = {"name": str(m.get("name") or "?")[:47], "data": m.get("data")}
        shell = SHELL_EVENTS.get(ev["name"])
        if shell:                                    # the shell's own (the kernel refuses them from apps)
            shell(sess, ctx, ev["data"])
        else:                                        # an app's send(): Jarvis's event stream hears it
            log.info("badge: script event %s %s", ev["name"], json.dumps(ev["data"], ensure_ascii=False)[:200])
            from .. import events                    # (standing instructions listen)
            events.publish(ctx, "badge:" + ev["name"], ev["data"])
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

    async def by_title(request, act):
        from ..badge import Badge
        ctx = request["badge_ctx"]
        sessions = list(_sessions(ctx))
        if not sessions:
            return web.json_response({"ok": False, "error": "the badge is not online"}, status=409)
        b = await body_of(request)
        result = await act(Badge(ctx, sessions[0]), str(b.get("title") or ""))
        return web.json_response(result, status=200 if result.get("ok") else 422)

    async def api_app_data(request):
        """POST {title, let_read}: what that Kept app keeps (the app_data tool without a model); let_read:
        the owner lets Jarvis read it from now on, as the wearer's yes would."""
        from . import opening
        let = (await body_of(request)).get("let_read") is True

        async def owner(hv, title):                      # (the local admin: the owner, as for permissions)
            return await opening.data_by_title(hv, title, asked_by_owner=True, let_read=let)
        return await by_title(request, owner)

    async def api_look(request):
        """What the app on the online badge shows now, as a PNG (eyes.app_screen without a model)."""
        from .. import eyes, standing
        ctx = request["badge_ctx"]
        sess = standing.badge(ctx)
        data = await eyes.app_screen(sess, ctx) if sess else None
        if data is None:
            return web.json_response({"ok": False, "error": "no picture: the badge is offline or no app is on its screen"},
                                     status=409)
        return web.Response(body=data, content_type="image/png")

    async def api_script(request):
        """Install a program on the online badge as a Jarvis app (as_app), with the permissions it
        names (all by default: the admin's own); "" goes Home."""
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
        sessions = list(_sessions(ctx))
        if not sessions:                          # (a badge gone offline: it once said ok, sent to nobody)
            return web.json_response({"ok": False, "error": "the badge is not online", "sent": []}, status=409)
        if not any(_runs(ctx, s, ctx.get("admin_app")) for s in sessions):
            ctx.pop("admin_app", None)            # not open: a new app (its old id may be in Kept)
        app = as_app(ctx, code, b.get("title"))
        if app:
            remember_revision(ctx, app, keep=False)        # the vault keeps it once a badge accepts it
            grants.set_program(ctx, app, allow, "badge")
        errors = [e for e in await asyncio.gather(*(install_app(s, ctx, app) for s in sessions)) if e]
        sent = [s.id for s in sessions]
        if errors:
            return web.json_response({"ok": False, "error": errors[0], "sent": sent}, status=422)
        if app:
            vault.keep(ctx, app)
        return web.json_response({"ok": True, "hash": sha(app), "sent": sent})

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
        online = [{"session": s.id,
                   "runs": getattr(s, "script_hash", None), "note": getattr(s, "script_note", None),
                   "error": getattr(s, "script_error", None),
                   "files": getattr(s, "files", None),
                   "shell_error": getattr(s, "shell_error", None)}
                  for s in ctx["sessions"].values() if getattr(s, "script_hash", None) is not None]
        return web.json_response({"dir": str(app_dir(ctx)), "online": online, "events": list(_events(ctx))})

    async def api_tool(request):
        """Run Jarvis's tool {name} on the online badge with the body as its arguments, checked as the
        model's are (badge_show, badge_app...): for tools and tests, with no model."""
        from .. import tools
        from ..badge import Badge
        ctx, name = request["badge_ctx"], request.match_info["name"]
        if name not in tools.SPECS:
            return web.json_response({"ok": False, "error": f"no such tool: {name}"}, status=404)
        b = await body_of(request)
        sessions = list(_sessions(ctx))
        if not sessions:
            return web.json_response({"ok": False, "error": "the badge is not online"}, status=409)
        try:
            args = tools._check(name, b)
        except (ValueError, TypeError) as e:
            return web.json_response({"ok": False, "error": str(e)}, status=400)
        result = await tools.run(Badge(ctx, sessions[0]), name, args)
        return web.json_response(result, status=200 if result.get("ok") else 422)

    app.router.add_post("/api/tool/{name}", api_tool)
    app.router.add_post("/api/app-data", api_app_data)
    app.router.add_post("/api/script", api_script)
    app.router.add_get("/api/look", api_look)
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
from . import repair, runtime, samples, widgets  # noqa: E402
