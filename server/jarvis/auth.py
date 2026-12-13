"""Who may connect, and how they prove it without the key crossing the network.

Keys: every badge gets its own random key when it is paired; they are kept in a private SQLite registry and can be revoked one by one. The `server.device_key` from config.toml is
the shared key, for test clients, used as device "shared".

Handshake (both sides prove they know the key; nothing on the wire lets anyone else connect):
    client  hello      {..., "device": "<id>", "cnonce": "<32 hex>"}
    server  challenge  {"snonce": "<32 hex>", "proof": HMAC(key, "jarvis-server:" + cnonce + ":" + snonce)}
    client  auth       {"mac": HMAC(key, "jarvis-client:" + snonce + ":" + cnonce)}
    server  welcome    (or error "bad key" / "unknown device", then close)
HMAC is HMAC-SHA256, written as lowercase hex. A client sends no audio and obeys no command
before it has checked the server's proof, so a device that merely answers discovery learns
nothing it can use.
"""
import asyncio
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from .registry import LocalSQLiteRegistry

log = logging.getLogger("jarvis.auth")
SHARED = "shared"
_NONCE = re.compile(r"^[0-9a-f]{32}$")
_ID = re.compile(r"^[0-9a-f]{12}$")


def _mac(key, msg):
    return hmac.new(key.encode(), msg.encode(), hashlib.sha256).hexdigest()


def server_proof(key, cnonce, snonce):
    return _mac(key, f"jarvis-server:{cnonce}:{snonce}")


def client_mac(key, snonce, cnonce):
    return _mac(key, f"jarvis-client:{snonce}:{cnonce}")


def new_nonce():
    return secrets.token_hex(16)


def valid_nonce(s):
    return isinstance(s, str) and bool(_NONCE.fullmatch(s))


class DeviceStore:
    """Store every badge registration and approval decision in SQLite."""

    def __init__(self, path, shared_key, *, registry=None):
        self.registry = registry if registry is not None else LocalSQLiteRegistry(path)
        self.shared_key = str(shared_key or "")

    @property
    def devices(self):
        return self.registry.read()["devices"]

    def credential(self, device):
        return self.devices.get(device, {})

    def key_for(self, device):
        if device == SHARED:
            return self.shared_key or None
        entry = self.credential(device)
        return entry.get("key") if entry.get("state", "approved") == "approved" else None

    def add(self, node, ip, code=None):
        def register(state):
            device = secrets.token_hex(6)
            while device in state["devices"]:
                device = secrets.token_hex(6)
            key = secrets.token_hex(32)
            entry = {"key": key, "node": node, "ip": ip, "paired": time.strftime("%Y-%m-%d %H:%M:%S")}
            if not state["auto_approve"]:
                entry.update(state="pending", code=code)
            state["devices"][device] = entry
            return device, key
        return self.registry.change(register)

    def set_auto_approve(self, enabled):
        self.registry.change(lambda state: state.update(auto_approve=enabled))

    def decide(self, device, approve):
        def update(state):
            entry = state["devices"].get(device)
            if not isinstance(device, str) or not _ID.fullmatch(device):
                return False
            if approve and (not entry or entry.get("state") != "pending"):
                return False
            if approve:
                entry.pop("code", None)
                entry["state"] = "approved"
            else:
                state["devices"][device] = {"state": "revoked"}
            return True
        return self.registry.change(update)

    def status(self):
        state = self.registry.read()
        pairs, devices = [], []
        for device, entry in state["devices"].items():
            status = entry.get("state", "approved")
            if status == "revoked":
                continue
            item = {k: entry.get(k) for k in ("node", "paired", "ip")}
            item["device"] = device
            if status == "pending":
                pairs.append(dict(item, code=entry.get("code")))
            else:
                devices.append(item)
        return {"auto_approve": state["auto_approve"], "pairs": pairs, "devices": devices}


def unknown_before_upgrade(store, device):
    """True when a badge naming `device` in its URL (/badge?device=<id>) would only be told "unknown
    device" by the handshake: it is refused with HTTP 403 instead, before any WebSocket opens, so a
    forgotten badge that keeps retrying costs Jarvis Cloud a short request, not an open connection.
    A pending or approved badge, the shared key and a malformed ID go on to the handshake as before."""
    if device == SHARED or not isinstance(device, str) or not _ID.fullmatch(device):
        return False
    entry = store.credential(device)
    return entry.get("state", "approved") not in ("approved", "pending") or not entry.get("key")


async def handshake(ws, hello, store, timeout=10.0):
    """Run the server side after `hello`. Returns (device id, cnonce, snonce, signing key), or None after sending
    an error and closing the socket. The nonces name this connection (scripts are signed with them)."""
    from . import protocol as P

    async def refuse(message):
        await ws.send_str(json.dumps({"v": P.VERSION, "type": P.ERROR, "message": message}))
        await ws.close(message=message.encode()[:120])
        return None

    device, cnonce = hello.get("device"), hello.get("cnonce")
    if not valid_nonce(cnonce) or not isinstance(device, str) or not (device == SHARED or _ID.fullmatch(device)):
        return await refuse("bad hello")
    entry = await asyncio.to_thread(store.credential, device)
    status = entry.get("state", "approved")
    if status != "approved":
        return await refuse("approval pending" if status == "pending" else "unknown device")
    key = store.shared_key if device == SHARED else entry.get("key")
    snonce = new_nonce()
    challenge = {"v": P.VERSION, "type": P.CHALLENGE, "snonce": snonce}
    if not key:
        log.warning("unknown device %s", device)
        return await refuse("unknown device")
    challenge["proof"] = server_proof(key, cnonce, snonce)
    await ws.send_str(json.dumps(challenge))
    try:
        msg = await ws.receive(timeout=timeout)
        m = json.loads(msg.data) if isinstance(msg.data, str) else {}
    except Exception:                                   # timeout, closed socket, not JSON
        m = {}
    mac = m.get("mac") if isinstance(m, dict) and m.get("type") == P.AUTH else None
    if not isinstance(mac, str) or not mac.isascii() or not hmac.compare_digest(mac, client_mac(key, snonce, cnonce)):
        log.warning("bad key from device %s", device)
        return await refuse("bad key")
    if device != SHARED:
        current = await asyncio.to_thread(store.credential, device)
        if current != entry:
            return await refuse("unknown device")
    hello["resume_token"] = m.get("resume_token")
    return device, cnonce, snonce, key


def file_sig(key, snonce, cnonce, name, data: bytes):
    """A file for the badge (jv_client.c on_file): like a script, over "file:<name>" and the bytes'
    SHA-256 (a node name cannot contain ":", so a file's signature is never a script's)."""
    return _mac(key, f"jarvis-script:{snonce}:{cnonce}:file:{name}:{hashlib.sha256(data).hexdigest()}")


def script_sig(key, snonce, cnonce, name, code):
    """A script for the badge (scripts/, jv_client.c on_script): signed with the badge's key over
    this connection's nonces and the code's SHA-256, so only this server can send it, only on this
    connection (an old message cannot be replayed later)."""
    h = hashlib.sha256(code.encode()).hexdigest()
    return _mac(key, f"jarvis-script:{snonce}:{cnonce}:{name}:{h}")
