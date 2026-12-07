"""Who may connect, and how they prove it without the key crossing the network.

Keys: every badge gets its own random key when it is paired; they are kept in devices.json (beside
config.toml, private) and can be revoked one by one. The `server.device_key` from config.toml is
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
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from pathlib import Path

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
    """devices.json: {"devices": {"<id>": {"key", "node", "ip", "paired"}}}, written 0600. `known`: more of
    them, as JSON (the same file's content, or just its "devices"), from the environment (JARVIS_DEVICES):
    a server whose disk does not last keeps its badges there."""

    def __init__(self, path, shared_key, known=None, pins=()):
        self.pins = frozenset(pins)
        if any(not re.fullmatch(r"[0-9a-f]{64}", pin) for pin in self.pins):
            raise ValueError("invalid cloud badge fingerprint")
        self.path = Path(path)
        self.shared_key = str(shared_key or "")
        self.devices = {}
        if known:
            try:
                d = json.loads(known)
                d = d.get("devices", d) if isinstance(d, dict) else {}
                self.devices = {k: v for k, v in d.items() if isinstance(v, dict) and isinstance(v.get("key"), str)}
            except ValueError as e:
                log.error("JARVIS_DEVICES is not JSON (%s): its badges will have to pair", e)
        if self.path.exists():
            try:
                self.devices.update(json.loads(self.path.read_text()).get("devices", {}))
            except (OSError, ValueError) as e:
                log.error("cannot read %s (%s): paired badges will have to pair again", self.path, e)

    def key_for(self, device):
        if device == SHARED:
            return self.shared_key or None
        d = self.devices.get(device) if isinstance(device, str) else None
        return d["key"] if d else None

    def add(self, node, ip):
        device = secrets.token_hex(6)
        key = secrets.token_hex(32)
        self.devices[device] = {"key": key, "node": node, "ip": ip, "paired": time.strftime("%Y-%m-%d %H:%M:%S")}
        self._save()
        return device, key

    def revoke(self, device):
        if self.devices.pop(device, None) is None:
            return False
        self._save()
        return True

    def listing(self):
        return [{"device": d, "node": v.get("node"), "ip": v.get("ip"), "paired": v.get("paired")}
                for d, v in sorted(self.devices.items(), key=lambda kv: kv[1].get("paired", ""))]

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"devices": self.devices}, f, indent=1)
        os.replace(tmp, self.path)


def cloud_session(pins, device, public, cnonce, snonce):
    """Derive a per-connection key only for a fingerprint enrolled by the operator."""
    if not pins or not isinstance(public, str) or not re.fullmatch(r"04[0-9a-f]{128}", public):
        return None
    if hashlib.sha256(f"{device}:{public}".encode()).hexdigest() not in pins:
        return None
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.kdf.x963kdf import X963KDF

    curve = ec.SECP256R1()
    try:
        peer = ec.EllipticCurvePublicKey.from_encoded_point(curve, bytes.fromhex(public))
    except ValueError:
        return None
    ephemeral = ec.generate_private_key(curve)
    info = f"jarvis-cloud-v1:{device}:{cnonce}:{snonce}".encode()
    kdf = X963KDF(algorithm=hashes.SHA256(), length=32, sharedinfo=info)
    key = kdf.derive(ephemeral.exchange(ec.ECDH(), peer)).hex()
    point = ephemeral.public_key().public_bytes(serialization.Encoding.X962,
                                                 serialization.PublicFormat.UncompressedPoint)
    return key, point.hex()


async def handshake(ws, hello, store, timeout=10.0):
    """Run the server side after `hello`. Returns (device id, cnonce, snonce, signing key), or None after sending
    an error and closing the socket. The nonces name this connection (scripts are signed with them)."""
    from . import protocol as P

    async def refuse(message):
        await ws.send_str(json.dumps({"v": P.VERSION, "type": P.ERROR, "message": message}))
        await ws.close(message=message.encode()[:120])
        return None

    device, cnonce = hello.get("device"), hello.get("cnonce")
    if "key" in hello and "device" not in hello:
        return await refuse("this client sends its key in clear; it needs the challenge-response hello")
    if not valid_nonce(cnonce) or not isinstance(device, str) or not (device == SHARED or _ID.fullmatch(device)):
        return await refuse("bad hello")
    key = store.key_for(device)
    snonce = new_nonce()
    challenge = {"v": P.VERSION, "type": P.CHALLENGE, "snonce": snonce}
    if not key and device != SHARED:
        session = cloud_session(store.pins, device, hello.get("p256"), cnonce, snonce)
        if session:
            key, challenge["p256"] = session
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
    hello["resume_token"] = m.get("resume_token")
    return device, cnonce, snonce, key


def file_sig(key, snonce, cnonce, name, data: bytes):
    """A file for the badge (jv_client.c on_file): like a script, over "file:<name>" and the bytes'
    SHA-256 (a node name cannot contain ":", so a file's signature is never a script's)."""
    return _mac(key, f"jarvis-script:{snonce}:{cnonce}:file:{name}:{hashlib.sha256(data).hexdigest()}")


def script_sig(key, snonce, cnonce, name, code):
    """A script for the badge (scripts.py, jv_client.c on_script): signed with the badge's key over
    this connection's nonces and the code's SHA-256, so only this server can send it, only on this
    connection (an old message cannot be replayed later)."""
    h = hashlib.sha256(code.encode()).hexdigest()
    return _mac(key, f"jarvis-script:{snonce}:{cnonce}:{name}:{h}")
