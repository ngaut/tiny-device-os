"""WebSocket /badge (protocol.WS_PATH: the badge connects here) + the admin page at /."""
import asyncio
import collections
import hmac
import ipaddress
import json
import logging
import time
from pathlib import Path

from aiohttp import WSMsgType, web

from . import auth, conversation, events, logs, pairing, scripts, standing, vault
from . import protocol as P
from . import tools
from .registry import CloudSQLiteRegistry
from .badge import Badge
from .session import Session
from .turn import run_turn
from . import waiting

log = logging.getLogger("jarvis.gateway")
REPLACED = "replaced: the badge connected again"
ADMIN_HTML = (Path(__file__).parent / "admin.html").read_text(encoding="utf-8")
CTX = web.AppKey("ctx", dict)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}
ADMIN_COOKIE = "jarvis_admin"


def is_local(remote):
    try:
        return ipaddress.ip_address((remote or "").split("%")[0]).is_loopback
    except ValueError:
        return False


def token_matches(value, token):
    return hmac.compare_digest(value.encode(), token.encode())


def admin_sign_in(invalid=False):
    error = '<p id="error" role="alert">That token didn’t match. Try again.</p>' if invalid else ""
    return web.Response(status=401, content_type="text/html", headers={"Cache-Control": "no-store"}, text=f"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in to Jarvis Admin</title>
<style>
:root {{ color-scheme: light dark; }}
body {{ font: 16px/1.5 system-ui, sans-serif; margin: 0; padding: 24px; }}
main {{ max-width: 24rem; margin: 12vh auto 0; }}
label, input, button {{ display: block; }}
input, button {{ font: inherit; padding: .65rem .8rem; border-radius: .5rem; }}
input {{ width: 100%; box-sizing: border-box; margin: .4rem 0 1rem; }}
</style>
<main>
<h1>Jarvis Admin</h1>
<p>Enter the admin token from your Jarvis server settings.</p>
<form action="/" method="post">
<label for="token">JARVIS_ADMIN_TOKEN</label>
<input id="token" name="token" type="password" autocomplete="current-password" required autofocus>
{error}
<button type="submit">Sign in</button>
</form>
</main>
</html>""")


@web.middleware
async def admin_guard(request, handler):
    """The admin page and /api show conversation logs and can speak through the badge, so by
    default they only answer local requests."""
    if request.path == P.WS_PATH:
        return await handler(request)
    token = request.app[CTX]["cfg"]["server"].get("admin_token")
    if token:
        if request.path == "/" and request.method == "POST":
            if request.content_type != "application/x-www-form-urlencoded":
                return web.Response(status=415)
            form = await request.post()
            if not token_matches(form.get("token", ""), token):
                return admin_sign_in(invalid=True)
            response = web.HTTPSeeOther("/")
            response.headers["Cache-Control"] = "no-store"
            response.set_cookie(ADMIN_COOKIE, token, max_age=30 * 86400, httponly=True,
                                secure=request.secure or request.headers.get("X-Forwarded-Proto") == "https",
                                samesite="Strict")
            return response
        bearer = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if not (token_matches(request.cookies.get(ADMIN_COOKIE, ""), token) or token_matches(bearer, token)):
            if request.path == "/" and request.method in ("GET", "HEAD"):
                return admin_sign_in()
            return web.Response(status=401, text="Sign in to Jarvis Admin or provide an admin bearer token.")
    elif not request.app[CTX]["cfg"]["server"].get("admin_from_lan"):
        if not is_local(request.remote):
            return web.Response(status=403, text="admin page is local-only (server.admin_from_lan in config.toml)")
        if request.host.rsplit(":", 1)[0] not in LOCAL_HOSTS:          # DNS-rebinding guard
            return web.Response(status=403, text="unexpected Host header")
    # Both types force a CORS preflight, which a page from another origin does not get past.
    if request.method == "POST" and request.content_type not in ("application/json", "application/octet-stream"):
        return web.Response(status=415, text="expected application/json")
    return await handler(request)


def badge_workspace(root, device):
    """Private state belongs to the authenticated ID. Backends and public Lua are shared."""
    directory = root["cfg"]["server"].get("workspace_dir")
    if not directory:
        return root
    spaces = root["workspaces"]
    if device not in spaces:
        path = Path(directory) / device
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        cfg = dict(root["cfg"])
        server = cfg["server"] = dict(cfg["server"])
        server.update(standing_file=str(path / "standing.json"), grants_file=str(path / "grants.json"),
                      memory_file=str(path / "memory.json"))
        space = {k: root[k] for k in ("http", "llm", "asr", "tts", "devices", "log_turn") if k in root}
        spaces[device] = dict(space, cfg=cfg, app_dir=path, sessions={}, keeps_talk=True)
    return spaces[device]


@web.middleware
async def target_badge(request, handler):
    root = request.app[CTX]
    ctx = root
    if request.path in {"/api/say", "/api/wifi", "/api/script", "/api/app-data", "/api/script-msg",
                        "/api/scripts", "/api/standing", "/api/look"} or request.path.startswith("/api/tool/"):
        if "workspaces" in root:
            device = request.query.get("device")
            if device is None and len(root["sessions"]) == 1:
                device = next(iter(root["sessions"].values())).device
            ctx = root["workspaces"].get(device)
            if ctx is None:
                return web.json_response({"ok": False, "error": "Select a connected badge"}, status=409)
    request["badge_ctx"] = ctx
    return await handler(request)


def make_app(ctx):
    app = web.Application(middlewares=[admin_guard, target_badge])
    app[CTX] = ctx
    ctx["sessions"] = {}
    if ctx["cfg"]["server"].get("workspace_dir"):
        ctx["workspaces"] = {}
    if "devices" not in ctx:
        s = ctx["cfg"]["server"]
        registry = None
        if s.get("registry_url") or s.get("registry_token") or s.get("shared_registry_required"):
            registry = CloudSQLiteRegistry(s.get("registry_url", ""), s.get("registry_token", ""))
        shared_key = "" if registry is not None else s["device_key"]
        ctx["devices"] = auth.DeviceStore(s["devices_file"], shared_key, registry=registry)
        if registry is not None:
            async def verify_registry(app):
                await asyncio.to_thread(registry.read)
            app.on_startup.append(verify_registry)
    ctx["turns"] = collections.deque(maxlen=50)
    ctx["turn_seq"] = 0
    log_dir = Path(ctx["cfg"]["server"]["log_dir"])
    log_dir.mkdir(parents=True, exist_ok=True)
    turn_log = logs.Rolling(log_dir / "turns.jsonl", logs.part(ctx["cfg"]["server"]["log_cap_mb"]))

    def log_turn(sess, m):
        ctx["turn_seq"] += 1
        m["turn_id"] = ctx["turn_seq"]
        m["session"] = sess.id
        m["time"] = time.strftime("%Y-%m-%d %H:%M:%S")
        ctx["turns"].appendleft(m)
        turn_log.write(json.dumps(m, ensure_ascii=False) + "\n")
        log.info("turn %d: %s -> %s | %s", m["turn_id"], m.get("transcript", ""), m.get("reply", ""),
                 " ".join(f"{k}={v}" for k, v in m.items() if k.endswith("_ms")))

    ctx["log_turn"] = log_turn
    app.router.add_get(P.WS_PATH, ws_badge)
    app.router.add_get("/", lambda r: web.Response(text=ADMIN_HTML, content_type="text/html"))
    app.router.add_get("/api/status", api_status)
    app.router.add_post("/api/say", api_say)
    app.router.add_post("/api/wifi", api_wifi)
    app.router.add_post("/api/device", api_device)
    app.router.add_post("/api/device-policy", api_device_policy)
    app.cleanup_ctx.append(watch_revocations)
    scripts.setup(app, CTX)
    standing.setup(app, CTX)
    return app


async def api_status(request):
    ctx = request.app[CTX]
    c = ctx["cfg"]
    return web.json_response({
        "sessions": [s.summary() for s in ctx["sessions"].values()],
        **await asyncio.to_thread(ctx["devices"].status),
        "turns": list(ctx["turns"]),
        "backends": {"llm": f'{c["llm"]["url"]} · {c["llm"]["model"]}',
                     "asr": f'{c["asr"]["backend"]} · {c["asr"]["model"]}',
                     "tts": f'{c["tts"]["backend"]} · {c["tts"]["model"]} · {c["tts"]["voice"]}'},
    }, dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def api_say(request):
    """The admin page's input box: say something as the user would (full pipeline, audio goes to the badge)."""
    ctx = request["badge_ctx"]
    try:
        body = await request.json()
        sid = int(body.get("session") or 0)
        text = str(body.get("text") or "")
    except (ValueError, TypeError, AttributeError):
        return web.json_response({"ok": False, "error": "bad request"}, status=400)
    sess = ctx["sessions"].get(sid) if sid else next(iter(ctx["sessions"].values()), None)
    if not sess:
        return web.json_response({"ok": False, "error": "the badge is not online"}, status=409)
    await start_turn(sess, ctx, text=text)
    return web.json_response({"ok": True, "session": sess.id})


async def api_wifi(request):
    """The badge's Wi-Fi: {"ssid": "...", "password": "..."} keeps a network (up to 5) and joins it
    (ssid "" forgets them all); {"forget": "..."} forgets one. Sent over the badge's authenticated link
    (USB or Wi-Fi). Its networks and status come back in its state ("wifi")."""
    ctx = request["badge_ctx"]
    try:
        body = await request.json()
        ssid, password = str(body.get("ssid") or ""), str(body.get("password") or "")
        forget = body.get("forget")
    except (ValueError, TypeError, AttributeError):
        return web.json_response({"ok": False, "error": "bad request"}, status=400)
    if forget is not None:
        forget = str(forget)
        if not forget or len(forget.encode()) > 32:
            return web.json_response({"ok": False, "error": "which network?"}, status=400)
        sess = next(iter(ctx["sessions"].values()), None)
        if not sess:
            return web.json_response({"ok": False, "error": "the badge is not online"}, status=409)
        await sess.send(P.WIFI, forget=forget)
        log.info("badge #%d: Wi-Fi %s forgotten", sess.id, forget)
        return web.json_response({"ok": True})
    if len(ssid.encode()) > 32 or len(password.encode()) > 64 or (password and len(password) < 8):
        return web.json_response({"ok": False, "error": "a network name of at most 32 bytes, a password of 8 to 64"},
                                 status=400)
    sess = next(iter(ctx["sessions"].values()), None)
    if not sess:
        return web.json_response({"ok": False, "error": "the badge is not online"}, status=409)
    await sess.send(P.WIFI, ssid=ssid, password=password)
    log.info("badge #%d: Wi-Fi %s", sess.id, f"set to {ssid}" if ssid else "forgotten")
    return web.json_response({"ok": True})


async def api_device_policy(request):
    try:
        body = await request.json()
        value = body.get("auto_approve")
        if type(value) is not bool:
            raise ValueError()
    except (ValueError, AttributeError):
        return web.json_response({"error": "Expected an auto_approve boolean"}, status=400)
    await asyncio.to_thread(request.app[CTX]["devices"].set_auto_approve, value)
    return web.json_response({"ok": True, "auto_approve": value})


async def watch_revocations(app):
    async def watch():
        ctx = app[CTX]
        while True:
            await asyncio.sleep(5)
            sessions = list(ctx["sessions"].values())
            if not sessions:
                continue
            try:
                records = await asyncio.to_thread(lambda: ctx["devices"].devices)
            except (OSError, ValueError):
                records = {}  # Suspend device access when the shared registry is unavailable.
            closing = []
            for sess in sessions:
                entry = records.get(sess.device)
                if sess.device != auth.SHARED and (entry is None or entry.get("state", "approved") != "approved"):
                    closing.append(sess.ws.close(message=b"registration unavailable"))
            await asyncio.gather(*closing, return_exceptions=True)
    task = asyncio.create_task(watch())
    yield
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def api_device(request):
    ctx = request.app[CTX]
    try:
        body = await request.json()
        device = body.get("device")
        approve = body.get("approve") is True
        if not isinstance(device, str) or approve == (body.get("revoke") is True):
            raise ValueError()
    except (ValueError, AttributeError):
        return web.json_response({"ok": False, "error": "Invalid device action"}, status=400)
    if not await asyncio.to_thread(ctx["devices"].decide, device, approve):
        return web.json_response({"ok": False, "error": "Device is no longer available for this action"}, status=404)
    if approve:
        return web.json_response({"ok": True})
    log.info("revoked device %s", device)
    for sess in list(ctx["sessions"].values()):
        if getattr(sess, "device", None) == device:
            await sess.ws.close(message=b"revoked")
    return web.json_response({"ok": True})


def _asking(sess, ctx):
    """The badge_ask waiting for the user's answer, or None."""
    return getattr(sess, "asking", None)


async def start_turn(sess, ctx, text=None, pcm=None, origin="wearer", allowed=None, app_at_request=None, picture=None):
    snapshot = app_at_request or (getattr(sess, "script_hash", None), getattr(sess, "script_note", None))
    await sess.cancel_turn()
    sess.turn_task = asyncio.create_task(run_turn(sess, ctx, text=text, pcm=pcm, origin=origin, allowed=allowed,
                                                  app_at_request=snapshot, picture=picture))


async def ws_badge(request):
    ctx = request.app[CTX]
    device = request.query.get("device")
    if device is not None:
        try:
            refused = await asyncio.to_thread(auth.unknown_before_upgrade, ctx["devices"], device)
        except (OSError, ValueError):
            refused = False                     # storage trouble: the handshake says so
        if refused:
            log.warning("unknown device %s: refused before the WebSocket", device)
            return web.Response(status=403, text="unknown device")
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=4 * 1024 * 1024)
    await ws.prepare(request)
    try:
        first = await ws.receive(timeout=10)
    except asyncio.TimeoutError:
        await ws.close(message=b"no hello")
        return ws
    try:
        hello = json.loads(first.data) if first.type == WSMsgType.TEXT else {}
    except json.JSONDecodeError:
        hello = {}
    if isinstance(hello, dict) and hello.get("type") == P.PAIR:
        try:
            return await pairing.pair(ws, ctx, hello, request.remote)
        except ConnectionError:                 # it left while being answered: nothing to tell it
            return ws
        except (OSError, ValueError):
            log.exception("Registration storage unavailable")
            await ws.send_json({"type": P.ERROR, "message": "registration temporarily unavailable"})
            await ws.close()
            return ws
    if not isinstance(hello, dict) or hello.get("type") != P.HELLO:
        await ws.close(message=b"expected hello")
        return ws
    try:
        shaken = await auth.handshake(ws, hello, ctx["devices"])
    except ConnectionError:                     # it left while being answered (a restart): not storage
        log.info("badge from %s left during the handshake", request.remote)
        return ws
    except (OSError, ValueError):
        log.exception("Device authentication storage unavailable")
        await ws.close(message=b"registration temporarily unavailable")
        return ws
    if shaken is None:
        log.warning("refused %s from %s", hello.get("node"), request.remote)
        return ws
    device, cnonce, snonce, signing_key = shaken

    root = ctx
    ctx = badge_workspace(root, device)
    sess = Session(ws, hello)
    sess.signing_key = signing_key
    sess.device = device
    sess.nonces = (cnonce, snonce)
    sess.script_hash = hello.get("script") if isinstance(hello.get("script"), str) else None   # None: no scripts
    sess.script_note = str(hello["script_note"])[:200] if hello.get("script_note") else None
    sess.abi = hello.get("abi") if isinstance(hello.get("abi"), int) else None
    if sess.abi != P.ABI_VERSION:          # (abi/kernel.toml: a badge flashed from another version)
        log.warning("badge #%d speaks kernel interface %s, Jarvis %d: flash the badge from this checkout",
                    sess.id, sess.abi if sess.abi is not None else "(none)", P.ABI_VERSION)
    if isinstance(hello.get("files"), dict):        # the files it keeps: {name: hash}
        sess.files = {k: v for k, v in hello["files"].items() if isinstance(k, str) and isinstance(v, str)}
    previous = list(ctx["sessions"].values())
    ctx["sessions"][sess.id] = root["sessions"][sess.id] = sess
    for old in previous:
        ctx["sessions"].pop(old.id, None)
        root["sessions"].pop(old.id, None)
        log.info("badge #%d replaced by a newer connection", old.id)
        await old.send(P.ERROR, message=REPLACED)
        await old.cancel_turn()
        await old.ws.close(message=b"replaced")
    if sess.id not in ctx["sessions"]:
        return ws
    conversation.restore(ctx, device, hello.get("resume_token"))
    if "history" not in ctx and ctx.get("keeps_talk"):
        from . import memory
        ctx["history"] = memory.talk(ctx)                  # ... and a restart of Jarvis (history.json)
    sess.history = list(ctx.get("history") or [])          # the conversation survives reconnects
    events.publish(ctx, "online")
    log.info("badge online #%d fw=%s caps=%s from %s", sess.id, sess.fw, sorted(sess.caps), request.remote)
    await sess.send(P.WELCOME, session=sess.id,
                    tools=[t["function"]["name"] for t in tools.schemas(Badge(ctx, sess).caps)])
    sess.sync_task = asyncio.create_task(scripts.sync(sess, ctx))   # (it waits for answers: not in this loop)
    sess.vault_task = asyncio.create_task(vault.on_connect(sess, ctx))  # what it keeps, after the sync
    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                data = msg.data
                if data and data[0] == P.AUDIO_UP and sess.listening and len(sess.rec) < Session.MAX_RECORD:
                    sess.rec += data[1:]
            elif msg.type == WSMsgType.TEXT:
                try:
                    m = json.loads(msg.data)
                except json.JSONDecodeError:
                    continue
                if isinstance(m, dict):
                    await handle(sess, ctx, m)
            elif msg.type == WSMsgType.ERROR:
                break
    finally:
        sess.sync_task.cancel()
        sess.vault_task.cancel()
        await sess.cancel_turn()
        ctx["sessions"].pop(sess.id, None)
        root["sessions"].pop(sess.id, None)
        log.info("badge offline #%d", sess.id)
        if not ctx["sessions"]:                             # (not when a newer connection replaced it)
            events.publish(ctx, "offline")
    return ws


async def handle(sess, ctx, m):
    t = m.get("type")
    if t in (P.SCRIPT_STATUS, P.SCRIPT_EVENT, P.SCRIPT_CALL, P.FILE_STATUS):
        scripts.handle(sess, ctx, m)
    if t == P.STATE:
        if "activity" in m:
            scripts.activity(sess, ctx, m["activity"])
        if isinstance(m.get("files"), dict):
            sess.files = {k: v for k, v in m["files"].items() if isinstance(k, str) and isinstance(v, str)}
        sess.state.update({k: v for k, v in m.items() if k not in ("v", "type", "files")})
    elif t == P.TURN:
        action = m.get("action")
        if action == "start" and _asking(sess, ctx):   # an answer to badge_ask: the turn waits for it
            sess.rec = bytearray()
            sess.listening = True
            await sess.set_phase("listening")
        elif action == "start":                   # the user starts talking: interrupts any reply
            sess.recording_app = (sess.script_hash, sess.script_note)
            words = waiting.of(sess)              # (right after a pause, these may go on from it: waiting.py)
            words.cutting = words.goes_on()
            try:
                await sess.cancel_turn()
            finally:
                words.cutting = False
            sess.rec = bytearray()
            sess.listening = True
            await sess.set_phase("listening")
        elif action == "end":
            sess.listening = False
            waiting.of(sess).ended()
            pcm, sess.rec = bytes(sess.rec), bytearray()
            # Under 0.25 s: an accidental press, unless words wait for the rest (then they are answered alone).
            if len(pcm) < P.AUDIO_RATE * 2 * 0.25 and not waiting.of(sess).any():
                await sess.set_phase("idle")
                return
            if _asking(sess, ctx):
                await sess.set_phase("thinking")
                text = (await ctx["asr"].transcribe(pcm) or "").strip()
                await sess.send(P.TRANSCRIPT, text=text)
                if _asking(sess, ctx):
                    _asking(sess, ctx).said(text)
                return
            await start_turn(sess, ctx, pcm=pcm, app_at_request=getattr(sess, "recording_app", None))
        elif action == "cancel":
            sess.listening = False
            sess.rec = bytearray()
            await sess.cancel_turn()
            await sess.set_phase("idle")
    elif t == P.TEXT and _asking(sess, ctx):         # typed (a test client): an answer, like speech
        text = str(m.get("text") or "").strip()
        await sess.send(P.TRANSCRIPT, text=text)
        _asking(sess, ctx).said(text)
    elif t == P.TEXT:
        await start_turn(sess, ctx, text=str(m.get("text") or ""))
    elif t == P.GESTURE:
        log.info("gesture #%d %s", sess.id, m.get("name"))
        if m.get("name") in P.GESTURES:
            events.publish(ctx, m["name"])
