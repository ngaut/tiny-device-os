"""One authenticated badge connection to Jarvis."""
import asyncio
import itertools
import json
import logging
import time

from aiohttp import web

from . import protocol as P

log = logging.getLogger("jarvis.session")
_ids = itertools.count(1)


def _caps(value):
    return {c for c in value if isinstance(c, str)} if isinstance(value, list) else set()


class Session:
    AUDIO_LEAD = 0.6          # max seconds of audio sent ahead of playback (the badge buffer is small)
    MAX_RECORD = 30 * P.AUDIO_RATE * 2

    def __init__(self, ws: web.WebSocketResponse, hello: dict):
        self.id = next(_ids)
        self.ws = ws
        self.node = str(hello.get("node") or "badge")     # (the firmware still names itself; only logged)
        self.fw = str(hello.get("fw") or "?")
        self.caps = _caps(hello.get("caps"))
        self.state = {}
        self.phase = "idle"
        self.history = []
        self.rec = bytearray()
        self.listening = False
        self.turn_task = None
        self.pending = {}
        self._cmd = itertools.count(1)
        self._send_lock = asyncio.Lock()
        self._play_until = 0.0
        self.connected_at = time.time()
        self.device = None
        self.nonces = ("", "")      # (cnonce, snonce) of this connection's handshake: scripts are signed over them
        self.script_hash = None     # SHA-256 of the badge's Lua script, "" none, None: it runs no scripts (scripts.py)
        self.script_error = None
        self.script_note = None     # hello: why the badge runs none (e.g. stopped after a crash)
        self.abi = None             # hello: the kernel interface version (abi/kernel.toml)
        self.resumes_dialogue = hello.get("conversation_resume") is True
        self.kept_apps = hello.get("kept_apps") is True
        self.staged_edits = hello.get("staged_edits") is True and self.kept_apps
        self.revision_waiter = None
        self.install_lock = asyncio.Lock()
        self.script_waiter = None   # a future for the next script_status (scripts.try_on, api_script)
        self.script_failed = None   # (monotonic time, text) of the last script_error
        self.script_commands = []   # [{name, description}]: tools the script gave Jarvis (scripts.command_schemas)
        self.script_invokes = {}    # id -> future: commands Jarvis is running on the badge
        self.script_status = None   # a line the script put in Jarvis's status note (status())
        self.files = None           # {name: SHA-256} the badge keeps (hello "files"); None: it keeps none
        self.file_waiters = {}      # name -> future for its file_status
        self.files_lock = asyncio.Lock()   # one file sync at a time (scripts.sync_files)
        managed = hello.get("managed_files", [])
        self.managed_files = {n for n in managed if isinstance(n, str)} if isinstance(managed, list) else set()
        self.shell_up = asyncio.Event()    # the system shell runs what the badge keeps: cleared when files
        self.shell_up.set()                # change (it starts again), set on its shell_started
        self.shell_error = None     # the system shell's last error (shell_error), None while it runs
        self.programs = {}          # SHA-256 of what the badge runs -> the program's code (grants.running)
        self.widget = None          # what badge_show put on the screen, for the status note
        self.asking = None          # scripts.Asking: badge_ask is waiting for the wearer's answers

    def set_caps(self, value):
        self.caps = _caps(value)

    # ---- sending
    async def send(self, type_, **kw):
        if self.ws.closed:
            return
        async with self._send_lock:
            await self.ws.send_str(json.dumps({"v": P.VERSION, "type": type_, **kw}, ensure_ascii=False))

    async def set_phase(self, phase):
        if phase != self.phase:
            self.phase = phase
            await self.send(P.STATUS, phase=phase)

    async def send_audio(self, pcm: bytes):
        """Send audio as 20 ms frames, paced against the estimated playback position."""
        for i in range(0, len(pcm), P.FRAME_BYTES):
            frame = pcm[i:i + P.FRAME_BYTES]
            now = time.monotonic()
            ahead = self._play_until - now
            if ahead > self.AUDIO_LEAD:
                await asyncio.sleep(ahead - self.AUDIO_LEAD)
                now = time.monotonic()
            self._play_until = max(self._play_until, now) + len(frame) / (2 * P.AUDIO_RATE)
            if self.ws.closed:
                return
            async with self._send_lock:
                await self.ws.send_bytes(bytes([P.AUDIO_DOWN]) + frame)

    def audio_left(self):
        return max(0.0, self._play_until - time.monotonic())

    async def flush_audio(self):
        self._play_until = 0.0
        await self.send(P.AUDIO_FLUSH)

    # ---- commands for the badge (badge_face ...): send and wait for the ack
    async def call(self, name, args, timeout=6.0):
        cid = next(self._cmd)
        fut = asyncio.get_running_loop().create_future()
        self.pending[cid] = fut
        await self.send(P.CMD, id=cid, name=name, args=args)
        try:
            msg = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            return {"ok": False, "error": "the badge did not respond (timeout)"}
        finally:
            self.pending.pop(cid, None)
        out = {"ok": bool(msg.get("ok"))}
        if msg.get("result") is not None:
            out["result"] = msg["result"]
        if msg.get("error"):
            out["error"] = msg["error"]
        return out

    def on_ack(self, msg):
        fut = self.pending.get(msg.get("id"))
        if fut and not fut.done():
            fut.set_result(msg)

    # ---- conversation turns
    async def cancel_turn(self):
        t = self.turn_task
        if t and not t.done():
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                me = asyncio.current_task()
                if me is not None and me.cancelling():      # we are being cancelled ourselves
                    raise
            except Exception:
                pass
        self.turn_task = None

    def summary(self):
        return {"id": self.id, "device": self.device, "node": self.node, "fw": self.fw, "caps": sorted(self.caps),
                "state": self.state, "phase": self.phase, "history": len(self.history),
                "connected": int(time.time() - self.connected_at), "script": self.script_hash, "script_error": self.script_error}
