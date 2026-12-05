"""A scripted badge for the tests: it speaks Jarvis's protocol like the badge's firmware (hello,
the handshake, turns, commands), reports a face and a battery, and counts the audio it gets.

  python tests/fake_badge.py --text "Make a happy face."     say one thing, then exit
  python tests/fake_badge.py --wav recording.wav            say one recording, then exit
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis import auth                        # noqa: E402
from jarvis import protocol as P               # noqa: E402
from jarvis.audio import resample, wav_to_pcm  # noqa: E402

NODE = P.NODE                                  # the badge's name in its hello (abi/kernel.toml)

class Player:
    """The audio Jarvis sent (counted, kept until flushed)."""

    def __init__(self):
        self.buf = bytearray()
        self.total = 0

    def feed(self, pcm):
        self.total += len(pcm)
        self.buf += pcm

    def flush(self):
        self.buf.clear()

    def end(self):
        pass


class Badge:
    def __init__(self, a):
        self.a = a
        self.caps = ["face", "battery"]
        self.state = {"battery": 87}
        self.player = Player()
        self.ws = None
        self.done = asyncio.Event()
        self.metrics = []
        self.cmds = []
        self.events = []

    async def send(self, type_, **kw):
        await self.ws.send_str(json.dumps({"v": P.VERSION, "type": type_, **kw}, ensure_ascii=False))

    async def send_state(self):
        await self.send(P.STATE, **{k: v for k, v in self.state.items() if v is not None})

    async def on_cmd(self, m):
        name, args, cid = m["name"], m.get("args") or {}, m["id"]
        self.cmds.append((name, args))
        print(f"   ⚙ run {name} {args}")
        if name == "badge_face":
            if self.a.refuse_face:
                await asyncio.sleep(0.3)
                return await self.send(P.ACK, id=cid, ok=False, error="the screen is busy")
            return await self.send(P.ACK, id=cid, ok=True, result={"mood": args["mood"]})
        await self.send(P.ACK, id=cid, ok=False, error=f"unsupported: {name}")

    async def login(self):
        """hello -> challenge (check the server's proof) -> auth (auth.py); the key is never sent."""
        cnonce = auth.new_nonce()
        await self.send(P.HELLO, node=NODE, fw="fake-0.1", abi=P.ABI_VERSION, caps=self.caps, device=self.a.device,
                        cnonce=cnonce, codec="pcm16")
        msg = await self.ws.receive(timeout=10)
        m = json.loads(msg.data) if msg.type == aiohttp.WSMsgType.TEXT else {}
        if m.get("type") != P.CHALLENGE:
            raise SystemExit(f"Jarvis refused the connection: {m.get('message', m)}")
        if m.get("proof") != auth.server_proof(self.a.key, cnonce, m.get("snonce", "")):
            raise SystemExit("the server could not prove it knows the key: not Jarvis, or a different key")
        await self.send(P.AUTH, mac=auth.client_mac(self.a.key, m["snonce"], cnonce))

    async def reader(self):
        async for msg in self.ws:
            if msg.type == aiohttp.WSMsgType.BINARY:
                if msg.data[0] == P.AUDIO_DOWN:
                    self.player.feed(msg.data[1:])
                continue
            if msg.type != aiohttp.WSMsgType.TEXT:
                break
            m = json.loads(msg.data)
            t = m["type"]
            self.events.append(m)
            if t == P.WELCOME:
                print(f"✓ connected, session #{m['session']}, Jarvis tools: {', '.join(m['tools'])}")
            elif t == P.STATUS:
                print(f"   · {m['phase']}")
            elif t == P.TRANSCRIPT:
                print(f"🗣 you: {m['text']}")
            elif t == P.REPLY:
                print(f"🤖 Jarvis: {m['text']}")
            elif t == P.CMD:
                asyncio.create_task(self.on_cmd(m))
            elif t == P.AUDIO_END:
                self.player.end()
            elif t == P.AUDIO_FLUSH:
                self.player.flush()
            elif t == P.ERROR:
                print(f"✗ error: {m['message']}")
            elif t == P.METRICS:
                self.metrics.append(m)
                keys = [("asr_ms", "asr"), ("llm_first_ms", "1st text"), ("first_sentence_ms", "1st sentence"),
                        ("first_audio_ms", "1st audio"), ("total_ms", "total")]
                print("   ⏱ " + "  ".join(f"{lbl} {m[k]}" for k, lbl in keys if k in m) + " ms")
                self.done.set()

    async def speak_pcm(self, pcm, realtime=True):
        await self.send(P.TURN, action="start")
        for i in range(0, len(pcm), P.FRAME_BYTES):
            await self.ws.send_bytes(bytes([P.AUDIO_UP]) + pcm[i:i + P.FRAME_BYTES])
            if realtime:
                await asyncio.sleep(P.FRAME_MS / 1000)
        await self.send(P.TURN, action="end")

    async def speak_wav(self, path, realtime=True):
        pcm, rate = wav_to_pcm(Path(path).read_bytes())
        await self.speak_pcm(resample(pcm, rate, P.AUDIO_RATE), realtime)

    async def run(self):
        async with aiohttp.ClientSession() as http:
            self.ws = await http.ws_connect(self.a.server, heartbeat=20)
            await self.login()
            await self.send_state()
            rd = asyncio.create_task(self.reader())
            if self.a.text or self.a.wav:
                self.done.clear()
                if self.a.text:
                    await self.send(P.TEXT, text=self.a.text)
                else:
                    await self.speak_wav(self.a.wav, realtime=not self.a.fast)
                await asyncio.wait_for(self.done.wait(), self.a.timeout)
                await asyncio.sleep(0.2)
            await self.ws.close()
            rd.cancel()
        return self

def args(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="ws://127.0.0.1:8765/badge")
    ap.add_argument("--key", default="change-me", help="the server's shared device_key (config.toml)")
    ap.add_argument("--device", default=auth.SHARED, help="device id; 'shared' uses server.device_key")
    ap.add_argument("--text")
    ap.add_argument("--wav")
    ap.add_argument("--fast", action="store_true", help="send the recording faster than real time")
    ap.add_argument("--refuse-face", action="store_true", help="answer badge_face with an error")
    ap.add_argument("--timeout", type=float, default=90)
    return ap.parse_args(argv)


if __name__ == "__main__":
    try:
        asyncio.run(Badge(args()).run())
    except KeyboardInterrupt:
        pass
