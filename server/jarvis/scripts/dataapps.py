"""badge_app: Jarvis's data apps. An app is data the model writes (screens.app_of): a page of rows with
state, taps that change it, and names that start again each day. Jarvis writes it into an ordinary
Kept app with screen.lua, which draws it and keeps its state in the app's store, and installs it in
about a second, with no code written. A change is the app's data again: Jarvis reads the data back
from the app's code (screens.definition_of), the new version keeps the app's name, id and state, and it
goes where any edit goes (writer.aim: in place on screen, or waiting in Kept). Codes the writer made
are changed with badge_program; the badge's check judges a data app as it judges any app.
"""
import asyncio
import json
from pathlib import Path

from .. import guides
from . import install as inst
from . import screens, writer

TITLE = 40                          # characters in an app's Kept title
# What the lint lets a data app's code hold: screen.lua's own change command (badge_app do). It is not
# offered to the model as a tool, since a data app holds no grants (runtime.command_schemas).
LINT_ALLOWED = {"commands"}


def library(ctx):
    """screen.lua's source, which every data app carries."""
    return (Path(inst._dir(ctx)) / "lib" / "screen.lua").read_text(encoding="utf-8")


def _title(v):
    v = " ".join(str(v or "").split())
    if not v:
        raise ValueError("title: the app's short name in Kept, in the user's language")
    if len(v) > TITLE:
        raise ValueError(f"title is at most {TITLE} characters")
    return v


async def _install(hv, action, app, title, request, app_title=None):
    from .. import vault
    a = await writer.aim(hv, "edit" if action == "change" else "create", app_title)
    if isinstance(a, dict):
        return a
    before = None
    if action == "change":
        before = screens.definition_of(a.current)
        if before is None:
            name = a.header[2] if a.header else "this app"
            return {"ok": False, "error": f"“{name}” is not a data app (its code was written): change it with "
                    "badge_program", "retryable": False}
        title = a.header[2]                          # (a change keeps the app's name)
    try:
        code = screens.app_code(app, title, a.app_id, library(a.ctx), before)
    except (ValueError, OSError) as e:
        return {"ok": False, "error": str(e)}
    if action == "change" and before == app:
        return {"ok": True, "done": f"“{title}” already is that app: nothing changed"}
    why = inst.check(code) or writer.lint(code, LINT_ALLOWED, writer.program_libraries(a.ctx))
    if why:
        return {"ok": False, "error": inst.brief(why)}
    err = await writer.place(a, code)
    if err:
        return {"ok": False, "error": inst.brief(err), "retryable": err not in (writer.LOCAL_APP_ACTIVE, inst.APP_CHANGED)}
    vault.remember_ask(a.ctx, code, "create" if action != "change" else "edit", request, "static", set())
    if action == "keep" and getattr(hv, "sess", None) is not None:
        from . import widgets
        await widgets.show(hv, {"clear": True}, keep=False)       # (the kept app is what shows now)
    if a.stage:
        return {"ok": True, "done": f"Update ready for “{title}”. Tap its tile in Kept, then Apply & open."}
    hv.made = {"fresh": action != "change", "hash": inst.sha(code)}    # (on the screen now: the turn looks at it, eyes.py)
    return {"ok": True, "done": f"“{title}” is on the badge" + (" and in Kept" if action != "change" else ", changed")}


async def tool(hv, args):
    """badge_app: create, change, get, or keep (the screen badge_show showed) a data app."""
    action, request = args.get("action"), str(args.get("request") or "")
    app_title = args.get("app_title") or None
    if action == "do":
        return await do(hv, app_title or "", args.get("do"))
    if action == "get":
        a = await writer.aim(hv, "edit", app_title)
        if isinstance(a, dict):
            return a
        defn = screens.definition_of(a.current)
        if defn is None:
            return {"ok": False, "error": "that app is not a data app (its code was written): badge_program changes it"}
        return guides.attach(hv, "data app", {"ok": True, "title": a.header[2], "app": defn})   # (a change follows)
    try:
        if action == "keep":
            app = (getattr(hv, "ctx", None) or {}).get("screen")
            if not app:
                return {"ok": False, "error": "no screen was shown to keep: show it with badge_show first"}
        elif action in ("create", "change"):
            app = args.get("app")
        else:
            return {"ok": False, "error": "action is create, change, get, keep or do"}
        defn = screens.app_of(app)                   # (checked before anything goes to the badge)
        title = _title(args.get("title")) if action != "change" else ""
    except ValueError as e:
        refused = {"ok": False, "error": str(e)}
        return guides.attach(hv, "data app", refused) if action in ("create", "change") else refused
    result = await _install(hv, action, app, title, request, app_title if action == "change" else None)
    fitted = [r["show"] for r in screens.all_rows(defn) if r["k"] == "log"]
    asked = [round(r.get("show", 3)) for r in screens.all_rows(app) if "log" in r]
    if result.get("ok") and fitted != asked:
        result["note"] = f"the log shows its newest {', '.join(map(str, fitted))} (as many as fit the screen)"
    return result


OPEN_WAIT = 4.0                     # seconds for an app just opened to start and offer its change command


async def do(hv, title, ops):
    """badge_app do: what the wearer said, done in a data app as their taps would ("I drank two
    glasses": add 2 to glasses). The app named title, or the data app on screen; the actions are
    checked against its definition (screens.voice_ops). An app not on screen opens first, so the
    wearer sees the change. Its values come back only when the wearer lets Jarvis read that app."""
    from .. import grants, usage
    from . import opening, runtime
    sess = getattr(hv, "sess", None)
    if sess is None or getattr(sess, "script_hash", None) is None:
        return {"ok": False, "error": "no badge that runs apps is online"}
    if title:
        sess, tile, said = await opening._one(hv, title)
        if said:
            return said
        digest, name = tile["id"], tile["title"]
    else:
        digest = sess.script_hash
        header = inst.APP_HEADER.match(inst.revision_source(hv.ctx, sess, digest) or "")
        if getattr(sess, "script_note", None) != "generated" or header is None:
            return {"ok": False, "error": "no data app is on screen: name the app (app_title)", "retryable": True}
        name = header[2]
    source = inst.revision_source(hv.ctx, sess, digest)
    if source is None:
        answer = await inst.revision_request(sess, hv.ctx, "source", digest)
        source = answer.get("source") if answer.get("ok") else None
    app = screens.definition_of(source or "")
    if app is None:
        return {"ok": False, "error": f"“{name}” is not a data app (its code was written): it has no actions "
                "to run; badge_program changes it", "retryable": False}
    try:
        checked = screens.voice_ops(app, ops)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    if sess.script_hash != digest:
        err = await inst.open_app(sess, hv.ctx, digest)
        if err:
            return {"ok": False, "error": err}
    loop = asyncio.get_running_loop()
    until = loop.time() + OPEN_WAIT
    while not (sess.script_hash == digest and any(c["name"] == "change" for c in sess.script_commands or [])):
        if loop.time() > until:
            return {"ok": False, "error": f"“{name}” did not start on the badge"}
        await asyncio.sleep(0.1)
    r = await runtime.call_command(sess, "change", checked)
    result = r.get("result") if r.get("ok") else None
    if not isinstance(result, dict) or "error" in result:
        return {"ok": False, "error": str(r.get("error") or (result or {}).get("error") or "the app did not change")}
    out = {"ok": True, "done": f"done in “{name}”, which is on screen"}
    if grants.readable(hv.ctx, usage._key(hv.ctx, getattr(sess, "device", None), digest)):
        out["now"] = ", ".join(f"{k} {screens.text_of(v)}" for k, v in sorted(result.items()))
    return out


async def values_on_screen(hv, wait=1.5):
    """The values the data app on screen shows now (screens.state_of, and its logs' newest entries), so
    Jarvis sees what the wearer sees: only when the wearer let Jarvis read that app (grants.readable, as app_data), else "unread";
    None when no data app is on screen or the badge does not answer within `wait` seconds."""
    from .. import grants, usage
    sess = getattr(hv, "sess", None)
    digest = getattr(sess, "script_hash", None)
    if not digest or getattr(sess, "script_note", None) != "generated":
        return None
    source = inst.revision_source(hv.ctx, sess, digest)
    app, header = screens.definition_of(source or ""), inst.APP_HEADER.match(source or "")
    if app is None or header is None:
        return None
    if not grants.readable(hv.ctx, usage._key(hv.ctx, getattr(sess, "device", None), digest)):
        return "unread"
    try:
        answer = await asyncio.wait_for(inst.revision_request(sess, hv.ctx, "data", header[1]), wait)
    except (TimeoutError, asyncio.TimeoutError):
        return None
    data = answer.get("data") if answer.get("ok") else None
    return {**screens.state_of(app, data), **screens.log_entries(app, data)} if isinstance(data, dict) else None


def status(source, values=None, most=1500):
    """For the status note: the data app on screen, its data (when it is short), and the values it shows
    now (values_on_screen's), or ""."""
    defn = screens.definition_of(source or "")
    if defn is None:
        return ""
    text = json.dumps(defn, ensure_ascii=False, separators=(",", ":"))
    out = ("it is a data app: what the user reports doing ('I drank two glasses', 'stretching done') is "
           "badge_app do, as their taps; a change to the app itself is badge_app change with the whole app"
           + (f"; its app now: {text}" if len(text) <= most else "; badge_app get reads it"))
    if values == "unread":
        return out + "; what it shows is the user's, unread until they let you read it (app_data)"
    if isinstance(values, dict):
        shown = ", ".join(f"{k} {screens.text_of(v)}" for k, v in sorted(values.items()))
        out += f"; it shows now: {shown}"
    return out
