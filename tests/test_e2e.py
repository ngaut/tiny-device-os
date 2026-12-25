"""End-to-end tests: fake services + the real Jarvis server + a scripted badge (fake_badge.py).
    python tests/test_e2e.py
(Conversation content is Mandarin on purpose.)"""
import asyncio
import copy
import json
import math
import socket
import sys
import tempfile
import time
from pathlib import Path

import aiohttp
import numpy as np
from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT))
from scripts.checkout_tmp import TMP, free_port  # noqa: E402 (this checkout's files and ports)
WORK = Path(tempfile.mkdtemp(prefix="jarvis_test_", dir=TMP))   # this run's own (suites run side by side)
sys.path.insert(0, str(ROOT / "tests"))

import fake_badge                         # noqa: E402
import fake_services                      # noqa: E402
from jarvis import audio, config          # noqa: E402
from jarvis.backends import ASR, LLM, TTS, _ThinkFilter  # noqa: E402
from jarvis.gateway import is_local, make_app  # noqa: E402
from jarvis.tools import execute as tools_execute  # noqa: E402
from jarvis.turn import Splitter          # noqa: E402

FAKE, JV = free_port(), free_port()   # free now: suites in other worktrees may run at once
DISCOVERY = free_port(socket.SOCK_DGRAM)
results = []


def check(name, cond, info=""):
    results.append((name, bool(cond)))
    print(("  ✓ " if cond else "  ✗ ") + name + (f"  [{info}]" if info and not cond else ""))


async def start(app, port):
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    return runner


async def jarvis(cfg_over):
    cfg = copy.deepcopy(config.DEFAULTS)
    # the owner's data is never a test's: permissions, standing instructions, memory
    cfg["server"]["grants_file"] = tempfile.mktemp(prefix="jarvis_grants_", suffix=".json")
    cfg["server"]["standing_file"] = tempfile.mktemp(prefix="jarvis_standing_", suffix=".json")
    cfg["server"]["memory_file"] = str(Path(tempfile.mkdtemp(prefix="jarvis_memory_")) / "memory.json")
    cfg["server"]["face_file"] = tempfile.mktemp(prefix="jarvis_face_", suffix=".json")
    config._merge(cfg, cfg_over)
    ctx = {"cfg": cfg}
    http = aiohttp.ClientSession()
    ctx["http"] = http
    ctx["asr"], ctx["llm"], ctx["tts"] = ASR(cfg["asr"], http), LLM(cfg["llm"], http), TTS(cfg["tts"], http)
    await ctx["tts"].warmup()
    runner = await start(make_app(ctx), JV)
    return ctx, runner, http


def badge(*argv):
    return fake_badge.Badge(fake_badge.args(["--server", f"ws://127.0.0.1:{JV}/badge", "--key", "k",
                                             "--timeout", "20", *argv]))


async def raw_badge(session):
    """A scripted badge connected by hand, for tests that need precise timing."""
    h = badge("--text", "x")
    h.ws = await session.ws_connect(f"ws://127.0.0.1:{JV}/badge")
    await h.login()
    return h, asyncio.create_task(h.reader())


def unit():
    print("unit")
    f = _ThinkFilter()
    out = "".join(f.feed(x) for x in ["你<th", "ink>不要</thi", "nk>好", "<", "b>"])
    check("streaming removal of <think>", out == "你好<b>", out)
    f = _ThinkFilter()
    out = "".join(f.feed(x) for x in ["<t", "hi", "nk", ">想", "</", "th", "in", "k>", "答", "a<", "3"])
    check("<think> split into 2-char chunks is still removed", out == "答a<3", out)
    f = _ThinkFilter()
    out = "".join(f.feed(x) for x in ["3", "<"]) + f.flush()
    check("a held-back '<' is returned at end of stream", out == "3<", out)
    f = _ThinkFilter()
    out = "".join(f.feed(x) for x in ["好", "<think>没闭合"]) + f.flush()
    check("an unclosed <think> is dropped", out == "好", out)
    s = Splitter()
    parts = s.feed("没问题，我这就把面罩合上，请稍等。圆周率是3.14，对吧。完成！") + s.flush()
    check("sentence splitting (early comma cut for a long first clause, no cut at a decimal point)",
          parts == ["没问题，我这就把面罩合上，", "请稍等。", "圆周率是3.14，对吧。", "完成！"], parts)
    s = Splitter()
    parts = s.feed("Sure, closing it now. Pi is 3.14, right? Done!") + s.flush()
    check("English splitting (no early cut at a short 'Sure,')",
          parts == ["Sure, closing it now.", "Pi is 3.14, right?", "Done!"], parts)
    s = Splitter()
    parts = s.feed("Of course, I will put a happy face on for you right now, it takes a second. Done.") + s.flush()
    check("English early comma cut once the clause is long enough",
          parts == ["Of course, I will put a happy face on for you right now,", "it takes a second.", "Done."], parts)
    from jarvis.turn import speakable
    check("dashes and ellipses become spoken pauses; hyphenated words stay",
          speakable("I'm Jarvis — at your service... wood-grain") == "I'm Jarvis, at your service, wood-grain"
          and speakable("我看不到——摄像头只朝前") == "我看不到，摄像头只朝前",
          (speakable("I'm Jarvis — at your service... wood-grain"), speakable("我看不到——摄像头只朝前")))
    from jarvis.turn import zh_time
    check("the status note's Mandarin time reads as spoken",
          [zh_time(22, 3), zh_time(0, 0), zh_time(14, 0), zh_time(9, 45)] == ["晚上十点零三分", "凌晨零点整", "下午两点整", "上午九点四十五分"],
          [zh_time(22, 3), zh_time(0, 0), zh_time(14, 0), zh_time(9, 45)])
    check("loopback detection", is_local("127.0.0.1") and is_local("::1") and not is_local("192.168.1.5")
          and not is_local(None))
    t = np.arange(24000) / 24000
    x = (0.5 * 32767 * np.sin(2 * math.pi * 440 * t)).astype("<i2").tobytes()
    for force_linear in (False, True):
        rs = audio.StreamResampler(24000, 16000)
        if force_linear:
            rs._soxr = None
        y = b"".join(rs.feed(x[i:i + 15363]) for i in range(0, len(x), 15363)) + rs.flush()
        y = np.frombuffer(y, "<i2").astype(float)
        ideal = 0.5 * 32767 * (2 * math.pi * 440 / 16000) ** 2        # peak 2nd difference of a clean sine
        check(f"chunked resampling is continuous with the right length ({'linear' if force_linear else 'soxr'})",
              abs(len(y) - 16000) <= 2 and np.abs(np.diff(y, 2)).max() < ideal * 1.3,
              (len(y), np.abs(np.diff(y, 2)).max()))


async def e2e():
    fake = fake_services.make_app()
    fr = await start(fake, FAKE)
    base = f"http://127.0.0.1:{FAKE}/v1"
    (WORK / "devices.sqlite3").unlink(missing_ok=True)
    over = {"server": {"device_key": "k", "log_dir": str(WORK / "logs"),
                       "devices_file": str(WORK / "devices.sqlite3")},
            "llm": {"url": base}, "asr": {"backend": "mlx", "url": base}, "tts": {"backend": "mlx", "url": base}}
    ctx, jr, http = await jarvis(over)
    check("TTS sample rate probed at startup (24000)", ctx["tts"].rate == 24000, ctx["tts"].rate)

    print("typed input: plain chat")
    h = await badge("--text", "你好").run()
    m = h.metrics[-1]
    replies = [e["text"] for e in h.events if e["type"] == "reply"]
    check("got a reply without reasoning or Markdown",
          replies and "想" not in "".join(replies) and "*" not in "".join(replies), replies)
    check("got audio", h.player.total > 16000, h.player.total)
    check("latencies recorded", all(k in m for k in ("llm_first_ms", "first_sentence_ms", "first_audio_ms",
                                                      "total_ms")), m)
    req = fake["llm_requests"][-1]
    names = [t["function"]["name"] for t in req["tools"]]
    stat = [x["content"] for x in req["messages"] if x.get("role") == "system"][1:]
    check("live status (battery, time) sits just before the user's words; no status/time tools",
          len(stat) == 1 and "battery 87%" in stat[0] and "local time" in stat[0]
          and req["messages"][-2]["content"] == stat[0]
          and not {"status_get", "time_now"} & set(t["function"]["name"] for t in req["tools"]), stat)
    check("tools follow the badge's capabilities: it runs scripts", "badge_show" in names and "badge_face" in names, names)
    check("the system prompt is about the badge", "badge" in req["messages"][0]["content"],
          req["messages"][0]["content"][:300])

    print("voice input: ASR -> tool -> reply")
    pcm = (0.1 * 32767 * np.sin(2 * math.pi * 200 * np.arange(16000) / 16000)).astype("<i2").tobytes()
    wav = WORK / "test.wav"
    wav.write_bytes(audio.pcm_to_wav(pcm, 16000))
    n0 = len(fake["llm_requests"])
    h = await badge("--wav", str(wav), "--fast").run()
    m = h.metrics[-1]
    tr = [e["text"] for e in h.events if e["type"] == "transcript"]
    check("ASR language prefix stripped", tr == ["做个开心的表情"], tr)
    check("badge_show called: a screen with its text", h.shown == [{"kind": "screen", "title": "Happy", "rows": [{"k": "text", "text": ":)", "lines": 2}]}], h.shown)
    check("successful action with an acknowledgement: no second LLM call (fast path)",
          m.get("fast_path") == "llm" and m["tools"][0]["ok"] and "开心" in m["reply"]
          and len(fake["llm_requests"]) - n0 == 1, m)
    check("ASR latency recorded", "asr_ms" in m, m)
    check("each model round records the tokens billed (prompt, of them cached, out)",
          m["rounds"][0].get("prompt") == 1200 and m["rounds"][0].get("cached") == 1024 and m["rounds"][0].get("out") == 30,
          m.get("rounds"))

    print("action tool without an acknowledgement")
    fake["silent_tools"] = True
    n0 = len(fake["llm_requests"])
    h = await badge("--text", "做个开心的表情吧").run()
    fake["silent_tools"] = False
    m = h.metrics[-1]
    check("silent action tool: the model words the reply in a second round (no canned sentence)",
          not m.get("fast_path") and len(fake["llm_requests"]) - n0 == 2 and m["reply"] == "On the badge: a screen 'Happy' (text).", m)

    print("English input")
    h = await badge("--text", "make a happy face").run()
    m = h.metrics[-1]
    check("an English request is acknowledged in English",
          h.shown == [{"kind": "screen", "title": "Happy", "rows": [{"k": "text", "text": ":)", "lines": 2}]}] and m["reply"] == "Smiling now.", (h.shown, m.get("reply")))
    req = fake["llm_requests"][-1]
    check("system prompt makes the badge's language the default (English unless Settings says another)",
          "the badge's, until they speak another" in req["messages"][0]["content"]
          and not any("the badge's language" in str(m.get("content")) for m in req["messages"]))

    print("bad tool arguments")

    class S:
        caps = {"script"}
    r = await tools_execute(S(), "badge_show", "[0]")
    check("non-object arguments return an error instead of crashing", r["ok"] is False, r)
    r = await tools_execute(S(), "badge_show", '{"rows": "fireworks"}')
    check("arguments of the wrong shape are rejected before the tool runs",
          r["ok"] is False and "rows must be a list" in r["error"], r)
    r = await tools_execute(S(), "badge_face", '{"mood": "happy"}')
    from jarvis import face as face_mod
    try:
        face_mod.check({"mood": "happy"})
        said = ""
    except ValueError as e:
        said = str(e)
    check("badge_face styles the face, it sets no mood (a reply's tag does)",
          r["ok"] is False and "no such tool" not in r["error"] and "does not take mood" in said, (r, said))
    r = await tools_execute(S(), "laser_on", '{"on": true}')
    check("a tool that does not exist is refused", r["ok"] is False and "no such tool" in r["error"], r)

    print("prompt cache: every prompt extends the previous one")
    n0 = len(fake["llm_requests"])
    await badge("--text", "你好").run()
    await badge("--text", "你好").run()
    a, b = fake["llm_requests"][n0]["messages"], fake["llm_requests"][n0 + 1]["messages"]
    check("the second turn's prompt starts with the whole first prompt (status notes kept in history)",
          b[:len(a)] == a and len(b) > len(a), (len(a), len(b)))
    from jarvis.turn import _tokens as _tok, _trim
    hist = []
    for i in range(30):
        hist += [{"role": "system", "content": f"s{i}"}, {"role": "user", "content": f"u{i}"},
                 {"role": "assistant", "content": f"a{i}"}]
    t1 = _trim(hist[:63], 60)
    check("history is cut by half at once, starting at a turn's status note",
          len(t1) <= 33 and t1[0]["role"] == "system" and t1[1]["role"] == "user" and _trim(t1, 60) == t1,
          [x["content"] for x in t1[:3]])
    long = [dict(m, content=m["content"] * 400) for m in hist]          # ~100 tokens a message
    t2 = _trim(long, 0, 3000)
    check("history is kept to a token budget (about 3000 here): cut to about half, at a status note",
          sum(_tok(m) for m in t2) <= 1500 and len(t2) >= 3 and t2[0]["role"] == "system" and _trim(t2, 0, 3000) == t2
          and _trim(long[:9], 0, 3000) == long[:9], (len(t2), sum(_tok(m) for m in t2)))

    print("a tool fails: the failure is reported")
    fake["silent_tools"] = True
    h = await badge("--text", "做个开心的表情吧，坏的").run()
    fake["silent_tools"] = False
    m = h.metrics[-1]
    check("a failed action gets an explanation without a false confirmation",
          m["tools"][0]["ok"] is False and "did not work" in m["reply"] and len(m["rounds"]) == 2 and not h.shown, m)
    check("conversation history survives reconnects",
          any(x.get("content") == "你好" for x in fake["llm_requests"][-1]["messages"]),
          [x.get("content") for x in fake["llm_requests"][-1]["messages"]])

    print("LLM failure")
    h = await badge("--text", "boom").run()
    m = h.metrics[-1]
    check("error reported and an apology is spoken",
          m.get("error") and any(e["type"] == "error" for e in h.events) and h.player.total > 0, m)

    async with aiohttp.ClientSession() as s:
        print("barge-in while the LLM is still talking")
        h, rd = await raw_badge(s)
        await h.send("text", text="说慢一点")
        await asyncio.sleep(1.0)
        await h.send("turn", action="start")         # the user starts talking = interrupt
        await asyncio.sleep(0.3)
        await h.send("turn", action="cancel")
        await asyncio.wait_for(h.done.wait(), 10)
        await asyncio.sleep(0.3)
        types = [e["type"] for e in h.events]
        check("interrupted turn is marked cancelled and audio is flushed",
              h.metrics and h.metrics[-1].get("cancelled") and "audio_flush" in types, (types, h.metrics))
        phases = [e["phase"] for e in h.events if e["type"] == "status"]
        check("back to idle at the end", phases and phases[-1] == "idle", phases)
        await h.send("text", text="你好")
        h.done.clear()
        await asyncio.wait_for(h.done.wait(), 10)
        msgs = fake["llm_requests"][-1]["messages"]
        check("the interrupted exchange stays in the history",
              any(x.get("content") == "说慢一点" for x in msgs), [x.get("content") for x in msgs])
        await h.ws.close()
        rd.cancel()

        print("barge-in while the reply is still playing")
        h, rd = await raw_badge(s)
        await h.send("text", text="你好")
        for _ in range(100):                           # wait until all audio was sent, playback still running
            if any(e["type"] == "audio_end" for e in h.events):
                break
            await asyncio.sleep(0.05)
        n_flush = sum(e["type"] == "audio_flush" for e in h.events)
        await h.send("turn", action="start")
        await asyncio.sleep(0.3)
        check("audio is flushed even after it was all sent",
              sum(e["type"] == "audio_flush" for e in h.events) == n_flush + 1, [e["type"] for e in h.events])
        await h.send("turn", action="cancel")
        await h.ws.close()
        rd.cancel()

        print("a badge that leaves during the handshake (a restart, a reconnect)")
        import logging
        from unittest.mock import patch
        from jarvis import auth as jauth
        errors = []
        class Catch(logging.Handler):
            def emit(self, rec):
                if rec.levelno >= logging.ERROR:
                    errors.append(rec.getMessage())
        catch = Catch()
        logging.getLogger("jarvis.gateway").addHandler(catch)
        try:
            with patch.object(jauth, "handshake", side_effect=ConnectionResetError("Cannot write to closing transport")):
                ws = await s.ws_connect(f"ws://127.0.0.1:{JV}/badge")
                await ws.send_str(json.dumps({"v": 1, "type": "hello", "node": "badge", "device": "x", "cnonce": "0" * 32}))
                await ws.receive(timeout=5)
                await ws.close()
        finally:
            logging.getLogger("jarvis.gateway").removeHandler(catch)
        check("it is not reported as a storage failure (no error, no traceback)", not errors, errors)

        print("robustness")
        h, rd = await raw_badge(s)
        await h.ws.send_str("[1, 2, 3]")                 # not an object
        await h.ws.send_str('{"type": "state", "caps": "battery"}')    # caps not a list
        await h.send("text", text="你好")
        await asyncio.wait_for(h.done.wait(), 10)
        check("junk messages do not kill the connection", h.metrics, [e["type"] for e in h.events])
        await h.ws.close()
        rd.cancel()

        print("[llm]: a cloud service, the key from the environment")
        c = config.apply_key(copy.deepcopy(config.DEFAULTS), {"JARVIS_LLM_API_KEY": "from-env"})
        own = copy.deepcopy(config.DEFAULTS)
        own["llm"]["api_key"] = "in-file"
        config.apply_key(own, {"JARVIS_LLM_API_KEY": "from-env"})
        check("the key comes from the environment unless config.toml has one",
              c["llm"]["api_key"] == "from-env" and own["llm"]["api_key"] == "in-file"
              and c["llm"]["url"].startswith("https://"), c["llm"]["url"])

        print("one badge: a newer connection replaces the older")
        h1, rd1 = await raw_badge(s)
        await asyncio.sleep(0.2)
        h2, rd2 = await raw_badge(s)
        for _ in range(40):
            if h1.ws.closed:
                break
            await asyncio.sleep(0.05)
        check("the older connection is closed and told why; Jarvis keeps one",
              h1.ws.closed and len(ctx["sessions"]) == 1
              and any(e.get("type") == "error" and e.get("message", "").startswith("replaced") for e in h1.events),
              (h1.ws.closed, len(ctx["sessions"])))
        await h2.ws.close()
        for t in (rd1, rd2):
            t.cancel()

        print("authentication: the key never crosses the network")
        from jarvis import auth

        async def hello_and(first, then=None):
            ws = await s.ws_connect(f"ws://127.0.0.1:{JV}/badge")
            await ws.send_str(json.dumps(first))
            msgs = []
            async for m in ws:
                if m.type != aiohttp.WSMsgType.TEXT:
                    break
                msgs.append(json.loads(m.data))
                if then and msgs[-1].get("type") == "challenge":
                    await ws.send_str(json.dumps(then(msgs[-1])))
                if msgs[-1].get("type") in ("welcome", "error"):
                    break
            await ws.close()
            return msgs

        msgs = await hello_and({"type": "hello", "key": "k", "caps": []})
        check("a hello without the challenge-response fields is refused, even carrying the right key",
              msgs and msgs[-1]["type"] == "error" and msgs[-1]["message"] == "bad hello", msgs)
        cn = auth.new_nonce()
        msgs = await hello_and({"type": "hello", "device": "shared", "cnonce": cn, "caps": []},
                               lambda ch: {"type": "auth", "mac": auth.client_mac("wrong", ch["snonce"], cn)})
        check("the server proves it knows the key before the client says anything secret",
              msgs[0]["type"] == "challenge" and msgs[0]["proof"] == auth.server_proof("k", cn, msgs[0]["snonce"])
              and msgs[0]["proof"] != auth.server_proof("wrong", cn, msgs[0]["snonce"]), msgs[:1])
        check("a wrong key is refused", msgs[-1] == {"v": 1, "type": "error", "message": "bad key"}, msgs[-1])
        msgs = await hello_and({"type": "hello", "device": "abcdefabcdef", "cnonce": auth.new_nonce(), "caps": []})
        check("an unknown device gets no challenge", msgs == [{"v": 1, "type": "error", "message": "unknown device"}], msgs)
        msgs = await hello_and({"type": "hello", "device": "shared", "cnonce": "short", "caps": []})
        check("a malformed nonce is refused", msgs and msgs[-1]["type"] == "error", msgs)

    print("admin page")
    async with http.get(f"http://127.0.0.1:{JV}/api/status") as r:
        st = await r.json()
    check("status API lists recent turns", len(st["turns"]) >= 4, len(st["turns"]))
    async with http.get(f"http://127.0.0.1:{JV}/") as r:
        check("admin page loads", r.status == 200 and "Jarvis" in await r.text())
    async with http.post(f"http://127.0.0.1:{JV}/api/say", data='{"text":"hi"}',
                         headers={"Content-Type": "text/plain"}) as r:
        check("non-JSON POST is refused (cross-site request guard)", r.status == 415, r.status)
    async with http.post(f"http://127.0.0.1:{JV}/api/say", data="not json",
                         headers={"Content-Type": "application/json"}) as r:
        check("bad JSON gets 400", r.status == 400, r.status)
    async with http.get(f"http://127.0.0.1:{JV}/api/status", headers={"Host": "evil.example:8765"}) as r:
        check("unexpected Host header is refused (DNS rebinding guard)", r.status == 403, r.status)

    print("pairing and discovery")
    from jarvis import pairing
    tr = await pairing.start_discovery("127.0.0.1", DISCOVERY, JV)
    loop = asyncio.get_running_loop()
    got = loop.create_future()

    class Probe(asyncio.DatagramProtocol):
        def datagram_received(self, data, addr):
            got.done() or got.set_result(json.loads(data))
    pt, _ = await loop.create_datagram_endpoint(Probe, remote_addr=("127.0.0.1", DISCOVERY))
    pt.sendto(b'{"v":1,"type":"discover","node":"badge"}')
    here = await asyncio.wait_for(got, 3)
    check("discovery: a badge's broadcast gets the WebSocket port back", here == {"v": 1, "type": "here", "port": JV,
                                                                                 "name": "Jarvis"}, here)
    pt.close()
    tr.close()

    async def pair_once(code):
        ws = await http.ws_connect(f"ws://127.0.0.1:{JV}/badge")
        await ws.send_str(json.dumps({"v": 1, "type": "pair", "node": "badge", "code": code}))
        first = json.loads((await ws.receive(timeout=3)).data)
        await ws.close()
        return first

    paired = await pair_once("482913")
    check("automatic pairing immediately sends a device key without admin action",
          paired.get("type") == "paired"
          and len(paired.get("device", "")) == 12 and len(paired.get("key", "")) == 64
          and paired["key"] != ctx["cfg"]["server"]["device_key"])
    stored = ctx["devices"].devices
    import stat
    check("the badge's key is kept in SQLite, readable by the owner only",
          stored.get(paired.get("device"), {}).get("key") == paired.get("key")
          and stat.S_IMODE((WORK / "devices.sqlite3").stat().st_mode) == 0o600)
    h = badge("--text", "x", "--key", paired.get("key", ""), "--device", paired.get("device", ""))
    h.ws = await http.ws_connect(f"ws://127.0.0.1:{JV}/badge")
    await h.login()
    welcome = json.loads((await h.ws.receive(timeout=3)).data)
    check("the paired badge connects with its own key", welcome["type"] == "welcome", welcome)
    async with http.get(f"http://127.0.0.1:{JV}/api/status") as r:
        listed_dev = [d["device"] for d in (await r.json())["devices"]]
    async with http.post(f"http://127.0.0.1:{JV}/api/device", json={"device": paired["device"], "revoke": True}) as r:
        rv = r.status
    closed = await h.ws.receive(timeout=3)
    while closed.type == aiohttp.WSMsgType.TEXT:       # (what Jarvis sent a badge just connected: its reminders)
        closed = await h.ws.receive(timeout=3)
    check("revoking a badge on the admin page closes its connection", paired["device"] in listed_dev and rv == 200
          and closed.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING), (rv, closed))
    h.ws = await http.ws_connect(f"ws://127.0.0.1:{JV}/badge")
    try:
        await h.login()
        refused = None
    except SystemExit as e:
        refused = str(e)
    check("a revoked badge cannot connect again", refused and "unknown device" in refused, refused)
    await h.ws.close()
    ws = await http.ws_connect(f"ws://127.0.0.1:{JV}/badge")
    await ws.send_str(json.dumps({"v": 1, "type": "pair", "node": "x", "code": "12ab"}))
    m = json.loads((await ws.receive(timeout=3)).data)
    check("pairing: a malformed code is refused", m["type"] == "error", m)
    await ws.close()
    async with http.post(f"http://127.0.0.1:{JV}/api/pair", json={"code": "999999", "approve": True}) as r:
        check("approving a code nobody asked for fails", r.status == 404, r.status)
    async with http.get(f"http://127.0.0.1:{JV}/api/status") as r:
        check("finished requests leave the list", (await r.json())["pairs"] == [])

    await http.close()
    await jr.cleanup()
    await fr.cleanup()


if __name__ == "__main__":
    t = time.time()
    unit()
    asyncio.run(e2e())
    bad = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed in {time.time() - t:.1f}s")
    sys.exit(1 if bad else 0)
