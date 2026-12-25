"""Fake LLM / ASR / TTS services with OpenAI-compatible endpoints, for tests.
Conversation content is Mandarin on purpose: that is what the real system handles."""
import io
import asyncio
import json
import math
import sys
from pathlib import Path

import numpy as np
from aiohttp import web
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis.audio import pcm_to_wav  # noqa: E402
from jarvis.scripts import GEN_MARK  # noqa: E402

TTS_RATE = 24000


def _sse(obj):
    return ("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode()


async def chat(request):
    body = await request.json()
    if not any(m.get("role") == "user" for m in body.get("messages", [])):
        return web.json_response({"error": {"message": "messages must include a user message",
                                            "type": "invalid_request_error"}}, status=400)
    if not body.get("stream"):                 # Jarvis always streams
        return web.json_response({"error": {"message": "stream expected"}}, status=400)
    request.app["llm_requests"].append(body)
    # A turn with a picture (jarvis/eyes.py: the screen of the app Jarvis wrote): a message of parts. A
    # model with no vision ("no_vision") refuses it as OpenAI does; otherwise the words are read below.
    pictured = any(isinstance(m.get("content"), list) for m in body["messages"])
    if pictured and request.app.get("no_vision"):
        return web.json_response({"error": {"message": "Invalid content type. image_url is only supported by "
                                                       "certain models.", "type": "invalid_request_error"}}, status=400)
    msgs = [dict(m, content=" ".join(p.get("text", "") for p in m["content"] if p.get("type") == "text"))
            if isinstance(m.get("content"), list) else m for m in body["messages"]]
    last = msgs[-1]
    tools = [t["function"]["name"] for t in body.get("tools", [])]
    if last["role"] == "user" and last["content"] == "boom":
        return web.Response(status=500, text="simulated LLM failure")
    r = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
    await r.prepare(request)

    async def say(text, step=2):
        for i in range(0, len(text), step):
            try:
                await r.write(_sse({"choices": [{"delta": {"content": text[i:i + step]}}]}))
            except ConnectionResetError:       # Jarvis hung up (barge-in)
                return
            await asyncio.sleep(0.005)

    if str(msgs[0].get("content", "")).startswith("You keep your own notes"):
        await say("2026-11-30 The user talked with Jarvis; notes written.")      # (memory.condense: its notes anew)
        await r.write(b"data: [DONE]\n\n")
        await r.write_eof()
        return r
    if last["role"] == "user" and str(last["content"]).startswith("(Nobody asked you anything"):
        await say("[quiet]")                   # a moment (initiative.py): nothing worth a word here
        await r.write(b"data: [DONE]\n\n")
        await r.write_eof()
        return r
    called = [tc["function"]["name"] for m in msgs[-3:] if m.get("role") == "assistant"
              for tc in m.get("tool_calls") or []]
    if str(msgs[0].get("content", "")).startswith(GEN_MARK):
        # Jarvis's badge programmer (scripts.program): a ```lua block for the request
        retries = [i for i, m in enumerate(msgs) if m["role"] == "assistant" and "```lua" in m["content"]]
        ask = msgs[retries[0] - 1 if retries else -1]["content"]
        tries = len(retries)
        request.app["program_requests"].append({"request": ask, "attempt": tries + 1, "system": msgs[0]["content"], "input": msgs[1:],
                                                "last": msgs[-1]["content"]})
        app = "local ui = use 'ui'\nui.app{\n  view = function() return ui.page{ui.title 'Face'} end,\n"
        if "broken" in ask and tries == 0:
            code = "-- a first try with a mistake\n" + app + "} this is not lua\n"   # (not Lua: the badge refuses it)
        elif "broken" in ask:
            code = ("-- love while speaking\n" + app + "  update = function(s, e, fx)\n"
                    "    if e.type == 'voice' then fx.show(e.phase == 'speaking' and 'love' or nil, 0) end\n  end,\n}\n")
        elif "fails" in ask:
            code = "-- fails at start\n" + app + "  init = function() error('nope') end,\n}\n"
        else:
            code = ("-- happy face and arcs at 99\n" + app + "  update = function(s, e, fx)\n"
                    "    if e.type == 'start' then fx.show('arcs 99', 0) end\n  end,\n}\n")
        await say("Here it is:\n```lua\n" + code + "```\n", step=40)
    elif last["role"] == "user" and str(last["content"]).startswith("(A standing instruction"):
        await say("Standing: " + last["content"].split(") ", 1)[1])
    elif last["role"] == "tool" and "standing_add" in called:
        res = json.loads(last["content"])
        await say(f"Okay: {res['added']['when']}." if res.get("ok") else f"I could not: {res.get('error')}.")
    elif last["role"] == "user" and "standing_add" in tools and ("remind me" in last["content"]
                                                                  or "when I shake the badge" in last["content"]):
        args = ({"instruction": "Tell the user to stretch.", "in_minutes": 0.03} if "remind me" in last["content"]
                else {"instruction": "Say the battery level.", "on": "shake"})
        await r.write(_sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_s", "type": "function",
                                                                   "function": {"name": "standing_add",
                                                                                "arguments": json.dumps(args)}}]}}]}))
    elif last["role"] == "tool" and any(n.startswith("cmd_") for n in called):
        res = json.loads(last["content"])
        await say(f"The badge says: {res.get('result') if res.get('ok') else res.get('error')}.")
    elif last["role"] == "user" and "use command" in last["content"] and any(t.startswith("cmd_") for t in tools):
        name = next(t for t in tools if t.startswith("cmd_"))
        await r.write(_sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_c", "type": "function",
                                                                   "function": {"name": name, "arguments": '{"details": "until lunch"}'}}]}}]}))
    elif last["role"] == "tool" and "badge_ask" in called:
        res = json.loads(last["content"])
        got = ["+".join(a["picked"]) if "picked" in a else "said " + a["said"] for a in res.get("answers", [])]
        await say(f"Answers: {'; '.join(got)}." if res.get("ok") else f"It did not work: {res.get('error')}.")
    elif last["role"] == "user" and "badge_ask" in tools and "ask me about dinner" in last["content"]:
        await say("Have a look at the badge.", step=40)
        args = json.dumps({"questions": [
            {"question": "晚上吃什么？", "options": ["面条", "面包", "不吃了"], "recommended": "面条"},
            {"question": "要什么？", "options": ["水果", "白水", "面包"], "multi_select": True},
            {"question": "几点吃？", "options": ["六点", "十点"]}],
            "words": {"cancel": "取消", "sent": "已发送", "failed": "没发出去，再点一次", "ok": "好", "any": "可多选"}},
            ensure_ascii=False)
        await r.write(_sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_a", "type": "function",
                                                                   "function": {"name": "badge_ask", "arguments": args}}]}}]}))
    elif last["role"] == "tool" and "badge_show" in called:
        res = json.loads(last["content"])
        await say(f"On the badge: {res.get('shown')}." if res.get("ok") else f"It did not work: {res.get('error')}.")
    elif last["role"] == "user" and "badge_show" in tools and "show a countdown" in last["content"]:
        args = json.dumps({"title": "Tea", "rows": [{"countdown": 2, "say_at_end": "Tea is ready"}]})
        await r.write(_sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_w", "type": "function",
                                                                   "function": {"name": "badge_show", "arguments": args}}]}}]}))
    elif last["role"] == "user" and last["content"].startswith("(The picture is the app's screen"):
        # Jarvis looked at the app a tool of this turn just made (jarvis/eyes.py, turn.py): its words now
        made = next((json.loads(m["content"]).get("done") for m in reversed(msgs) if m["role"] == "tool"), "")
        await say(f"Done: {made}. I see it on the badge.")
    elif last["role"] == "user" and "badge_app" in tools and "as a data app" in last["content"]:
        args = json.dumps({"action": "create", "title": "Water", "request": last["content"], "app": {
            "title": "Water", "state": {"glasses": 0, "goal": 8}, "daily": ["glasses"],
            "rows": [{"ring": "glasses / goal", "text": "{glasses}/{goal}"},
                     {"buttons": [{"label": "+1", "main": True, "do": [{"add": "glasses"}]}]}]}})
        await r.write(_sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_d", "type": "function",
                                                                   "function": {"name": "badge_app", "arguments": args}}]}}]}))
    elif last["role"] == "tool" and "badge_app" in called:
        res = json.loads(last["content"])
        await say(f"Done: {res.get('done')}." if res.get("ok") else f"It did not work: {res.get('error')}.")
    elif last["role"] == "user" and str(last["content"]).startswith("(The app the user asked you for"):
        # what Jarvis was writing in the background ended (scripts/making.py): it tells the wearer
        told = str(last["content"])
        await say("Done: " + told.split("is finished: ", 1)[1].split(". Tell", 1)[0] + "."
                  + (" I see it on the badge." if pictured else "") if "is finished: " in told
                  else "It did not work: " + told.split("\u00ab", 1)[1].split("\u00bb", 1)[0] + ".")
    elif last["role"] == "tool" and "badge_program" in called:
        res = json.loads(last["content"])
        await say("Writing it." if res.get("started") else
                  f"Done: {res.get('done')}." if res.get("ok") else f"It did not work: {res.get('error')}.")
    elif "badge_program" in tools and "badge" in last["content"].lower() and last["role"] == "user":
        args = json.dumps({"request": last["content"], "action": "edit" if "broken" in last["content"] else "create", "reset": "normal" in last["content"].lower()})
        await r.write(_sse({"choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "call_p", "type": "function", "function": {"name": "badge_program", "arguments": args}}]}}]}))
    elif last["role"] == "tool":
        res = json.loads(last["content"])
        english = any(m["role"] == "user" and "happy" in m["content"] for m in msgs[-4:])
        if english:
            await say("Done, I'm smiling. Anything else?" if res.get("ok")
                      else f"Sorry, that failed: {res.get('error')}.")
        else:
            await say("好的，表情换好了。还需要别的吗？" if res.get("ok") else f"抱歉，没做成：{res.get('error')}。")
    elif ("开心" in last["content"] or "happy" in last["content"]) and "badge_show" in tools:
        if not request.app.get("silent_tools"):
            await say("Smiling now." if "happy" in last["content"] else "好的，马上换成开心的表情。")
        # "坏" (broken): arguments the tool refuses, so the reply has to explain the failure
        args = '{"rows": "nonsense"}' if "坏" in last["content"] else '{"title": "Happy", "rows": [{"text": ":)"}]}'
        await r.write(_sse({"choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "call_a", "type": "function", "function": {"name": "badge_show", "arguments": ""}}]}}]}))
        for i in range(0, len(args), 4):
            await r.write(_sse({"choices": [{"delta": {"tool_calls": [
                {"index": 0, "function": {"arguments": args[i:i + 4]}}]}}]}))
    elif "ponder" in last["content"].lower():      # a model that thinks a while before it answers
        await asyncio.sleep(2.5)
        await say("Done pondering.")
    elif "慢" in last["content"]:
        await say("这是一个很长很长的回答，" * 3, step=1)
        await asyncio.sleep(3)
        await say("结束了。")
    else:
        await say("<think>先想一下</think>**你好**，我是 Jarvis。有什么吩咐？")
    try:
        if (body.get("stream_options") or {}).get("include_usage"):     # (as OpenAI: usage in a last chunk)
            await r.write(_sse({"choices": [], "usage": {"prompt_tokens": 1200, "completion_tokens": 30,
                                                         "prompt_tokens_details": {"cached_tokens": 1024}}}))
        await r.write(b"data: [DONE]\n\n")
        await r.write_eof()
    except ConnectionResetError:
        pass
    return r


async def transcribe(request):
    data = await request.post()
    raw = data["file"].file.read()
    assert raw[:4] == b"RIFF"
    secs = (len(raw) - 44) / 32000
    request.app["asr_calls"].append(round(secs, 2))
    rule = request.app.get("asr_rule")          # (seconds, text for shorter audio, text for longer)
    text = "做个开心的表情" if not rule else (rule[1] if secs < rule[0] else rule[2])
    return web.json_response({"text": "language Chinese<asr_text>" + text})


def _tone(sec):
    t = np.arange(int(TTS_RATE * sec)) / TTS_RATE
    return (0.2 * 32767 * np.sin(2 * math.pi * 300 * t)).astype("<i2").tobytes()


async def speech(request):
    b = await request.json()
    request.app["tts_requests"].append(b)
    pcm = _tone(0.06 * len(b["input"]))
    if not b.get("stream"):
        return web.Response(body=pcm_to_wav(pcm, TTS_RATE), content_type="audio/wav")
    r = web.StreamResponse(headers={"Content-Type": "audio/pcm"})
    await r.prepare(request)
    step = int(TTS_RATE * 0.32) * 2 + 1                       # odd byte count on purpose
    try:
        for i in range(0, len(pcm), step):
            await r.write(pcm[i:i + step])
            await asyncio.sleep(0.02)
        await r.write_eof()
    except ConnectionResetError:
        pass
    return r


def _red_png():
    out = io.BytesIO()
    Image.new("RGB", (64, 32), (255, 0, 0)).save(out, "PNG")
    return out.getvalue()


def make_app():
    app = web.Application()
    app["llm_requests"], app["tts_requests"], app["asr_calls"] = [], [], []
    app["program_requests"] = []
    app.router.add_post("/v1/chat/completions", chat)
    # a "web" for badge scripts' fetch()
    app.router.add_get("/web/data.json", lambda r: web.json_response({"temp": 21, "sky": "clear"}))
    app.router.add_get("/web/page.html", lambda r: web.Response(
        text="<html><head><style>p{}</style></head><body><h1>News</h1><p>All is <b>well</b>.</p></body></html>",
        content_type="text/html"))
    app.router.add_get("/web/red.png", lambda r: web.Response(body=_red_png(), content_type="image/png"))
    app.router.add_get("/web/to-lan", lambda r: web.HTTPFound(r.query.get("to", "http://127.0.0.1/")))

    async def big(request):                 # 200 KB in 4 KB pieces, like a real page arriving
        r = web.StreamResponse(headers={"Content-Type": "text/plain"})
        await r.prepare(request)
        try:
            for i in range(50):
                await r.write((f"{i:02d}" + "x" * 3998).encode())
                await asyncio.sleep(0.002)
        except ConnectionResetError:
            pass
        return r
    app.router.add_get("/web/big.txt", big)
    app.router.add_get("/web/deep.json", lambda r: web.Response(text="[" * 300 + "]" * 300,
                                                                content_type="application/json"))
    app.router.add_post("/v1/audio/transcriptions", transcribe)
    app.router.add_post("/v1/audio/speech", speech)
    return app
