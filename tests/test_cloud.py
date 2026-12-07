"""Jarvis in the cloud, offline (no model is called: a fake OpenAI on this computer stands in):
the environment's secrets, the admin token, the badges from JARVIS_DEVICES, OpenAI's speech services,
the logs' 40 MB, and deploy/vercel's config.

    python tests/test_cloud.py
"""
import asyncio
import json
import os
import sys
import tempfile
import time
import tomllib
from pathlib import Path

for _secret in ("JARVIS_LLM_API_KEY", "JARVIS_ADMIN_TOKEN", "JARVIS_DEVICES", "PORT"):
    os.environ.pop(_secret, None)                  # the real ones never reach a test (or its output)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "deploy" / "vercel"))

import aiohttp                                     # noqa: E402
import numpy as np                                 # noqa: E402
from aiohttp import web                            # noqa: E402

from jarvis import auth, config, gateway, logs     # noqa: E402
from jarvis.backends import ASR, TTS               # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("  ✓ " if ok else "  ✗ ") + name + ("" if ok else f"  [{str(detail)[:400]}]"))


def test_env():
    cfg = config.load("/nonexistent.toml")
    cfg["asr"]["backend"] = cfg["tts"]["backend"] = "openai"
    devices = {"abc123": {"key": "k" * 64, "node": "badge"}}
    config.apply_key(cfg, {"JARVIS_LLM_API_KEY": "sk-test", "JARVIS_ADMIN_TOKEN": " tok ", "PORT": "8080",
                           "JARVIS_DEVICES": json.dumps(devices)})
    check("the environment: the LLM key also for cloud speech, the admin token, the port, the badges",
          cfg["llm"]["api_key"] == "sk-test" and cfg["asr"]["api_key"] == "sk-test" and cfg["tts"]["api_key"] == "sk-test"
          and cfg["server"]["admin_token"] == "tok" and cfg["server"]["port"] == 8080
          and json.loads(cfg["server"]["devices_env"]) == devices, {k: v for k, v in cfg["server"].items() if k != "devices_env"})
    local = config.load("/nonexistent.toml")
    config.apply_key(local, {"JARVIS_LLM_API_KEY": "sk-test"})
    check("on the Mac (mlx speech, no token) nothing changes", local["asr"].get("api_key") == "" and
          local["server"]["admin_token"] == "" and local["server"]["port"] == 8765, local["server"])


def test_devices(tmp):
    f = tmp / "devices.json"
    f.write_text(json.dumps({"devices": {"filed": {"key": "f" * 64, "node": "badge"}}}))
    s = auth.DeviceStore(f, "shared", json.dumps({"devices": {"envd": {"key": "e" * 64, "node": "badge"}}}))
    bad = auth.DeviceStore(tmp / "none.json", "shared", "{not json")
    check("JARVIS_DEVICES's badges are known beside devices.json's; bad JSON only costs a pairing",
          s.key_for("envd") == "e" * 64 and s.key_for("filed") == "f" * 64 and bad.devices == {},
          (s.devices.keys(), bad.devices))


async def test_admin_token():
    async def ok(request):
        return web.Response(text="ok")
    app = web.Application(middlewares=[gateway.admin_guard])
    app[gateway.CTX] = {"cfg": {"server": {"admin_token": "s3cret", "admin_from_lan": False}}}
    app.router.add_get("/", ok)
    app.router.add_get("/api/status", ok)
    app.router.add_get("/badge", ok)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    out = {}
    async with aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True)) as s:
        async with s.get(base + "/api/status") as r:
            out["none"] = r.status
        async with s.get(base + "/api/status?token=wrong") as r:
            out["wrong"] = r.status
        async with s.get(base + "/badge") as r:
            out["badge"] = r.status
        async with s.get(base + "/") as r:
            out["form"] = r.status == 401 and 'type="password"' in await r.text()
        async with s.post(base + "/", data={"token": "wrong-é"}) as r:
            out["invalid"] = r.status == 401 and "didn’t match" in await r.text() and not r.cookies
        async with s.get(base + "/?token=s3cret", allow_redirects=False) as r:
            out["query_rejected"] = r.status == 401 and not r.cookies
        async with s.post(base + "/", data={"token": "s3cret"}, allow_redirects=False) as r:
            out["sign_in"] = r.status, r.headers.get("Location"), "HttpOnly" in r.headers.get("Set-Cookie", "")
        async with s.get(base + "/api/status") as r:
            out["cookie"] = r.status
    async with aiohttp.ClientSession() as s:
        async with s.get(base + "/api/status", headers={"Authorization": "Bearer s3cret"}) as r:
            out["bearer"] = r.status
    await runner.cleanup()
    check("admin form rejects invalid and URL tokens; POST signs in; bearer and cookie authenticate",
          out["none"] == 401 and out["wrong"] == 401 and out["badge"] == 200 and out["sign_in"] == (303, "/", True)
          and out["form"] and out["invalid"] and out["query_rejected"]
          and out["cookie"] == 200 and out["bearer"] == 200, out)


async def test_openai_speech():
    seen = {}
    tone = (np.sin(np.arange(24000) * 2 * np.pi * 440 / 24000) * 8000).astype("<i2").tobytes()   # 1 s at 24 kHz

    async def transcriptions(request):
        form = await request.post()
        seen["asr"] = {"auth": request.headers.get("Authorization") == "Bearer sk-test", "model": form.get("model"),
                       "file": getattr(form.get("file"), "filename", None)}
        return web.json_response({"text": "turn on the lights"})

    async def speech(request):
        seen["tts"] = {"auth": request.headers.get("Authorization") == "Bearer sk-test", "body": await request.json()}
        r = web.StreamResponse()
        await r.prepare(request)
        for i in range(0, len(tone), 4800):
            await r.write(tone[i:i + 4800])
        await r.write_eof()
        return r
    app = web.Application()
    app.router.add_post("/v1/audio/transcriptions", transcriptions)
    app.router.add_post("/v1/audio/speech", speech)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/v1"
    cfg = config.load("/nonexistent.toml")
    cfg["asr"].update(backend="openai", url=url, model="gpt-4o-mini-transcribe")
    cfg["tts"].update(backend="openai", url=url, model="gpt-4o-mini-tts", voice="fable", instruct="a butler")
    config.apply_key(cfg, {"JARVIS_LLM_API_KEY": "sk-test"})
    async with aiohttp.ClientSession() as http:
        asr, tts = ASR(cfg["asr"], http), TTS(cfg["tts"], http)
        await asr.warmup()
        await tts.warmup()
        text = await asr.transcribe(b"\0\0" * 16000)
        pcm = b"".join([c async for c in tts.synth("Good evening.")])
    await runner.cleanup()
    body = seen.get("tts", {}).get("body", {})
    check("OpenAI's speech recognition: the key as a bearer, the model, a WAV; no warm-up call (it costs)",
          text == "turn on the lights" and seen["asr"] == {"auth": True, "model": "gpt-4o-mini-transcribe",
                                                           "file": "turn.wav"}, seen.get("asr"))
    check("OpenAI's speech: its fields only (model, input, voice, pcm, instructions), the key as a bearer; "
          "1 s of 24 kHz comes out as 1 s at 16 kHz",
          seen["tts"]["auth"] is True and body == {"model": "gpt-4o-mini-tts", "input": "Good evening.",
                                                               "response_format": "pcm", "voice": "fable",
                                                               "instructions": "a butler"}
          and abs(len(pcm) // 2 - 16000) < 400, (body, len(pcm)))


def test_logs(tmp):
    d = tmp / "logs"
    d.mkdir()
    (d / "backups").mkdir()
    (d / "backups" / "flash.bin").write_bytes(b"x" * 3_000_000)
    for i, name in enumerate(["old.log", "older.out", "llm.log", "jarvis.log"]):
        p = d / name
        p.write_bytes(b"x" * 1_000_000)
        os.utime(p, (time.time() - 1000 + i * 100,) * 2)
    gone = logs.prune(d, 2.5, keep=("jarvis.log",))
    left = sorted(p.name for p in d.iterdir())
    r = logs.Rolling(d / "turns.jsonl", 1000)
    for _ in range(30):
        r.write("y" * 99 + "\n")
    rolled = (d / "turns.jsonl.1").exists() and (d / "turns.jsonl").stat().st_size <= 1000
    check("logs: the oldest go until the rest fit (the one being written last, backups/ never); turns.jsonl "
          "rolls over", gone == ["old.log", "older.out"] and left == ["backups", "jarvis.log", "llm.log"] and rolled
          and (d / "backups" / "flash.bin").exists(), (gone, left, rolled))
    check("the logs' parts fit the cap: jarvis.log 3 x 4 MB, turns 2 x 4 MB under 40 MB",
          3 * logs.part(40) + 2 * logs.part(40) < 40 * 1024 * 1024, logs.part(40))


def test_deploy_config():
    import deploy
    text = deploy.cloud_toml()
    cfg = tomllib.loads(text.replace("@DEVICE_KEY@", "k"))
    sent = deploy.files()
    check("deploy/vercel: the cloud config is TOML with OpenAI speech, the container's disk and no keys; the "
          "files are the server, the spec, the badge's libraries and the container's",
          cfg["asr"]["backend"] == cfg["tts"]["backend"] == "openai" and cfg["server"]["discovery_port"] == 0
          and cfg["server"]["devices_file"].startswith("/tmp/") and "api_key" not in text and "sk-" not in text
          and {"Dockerfile", "requirements.txt", "abi/kernel.toml", "server/jarvis/__main__.py",
               "badge_scripts/lib/shell.lua", "deploy/vercel/start.sh", "deploy/vercel/cloud.toml"} <= set(sent)
          and not any(k.startswith(("devices", "config.toml", "logs/", "standing", "grants")) for k in sent),
          sorted(sent)[:8])


def main():
    t0 = time.time()
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        test_env()
        test_devices(tmp)
        asyncio.run(test_admin_token())
        asyncio.run(test_openai_speech())
        test_logs(tmp)
        test_deploy_config()
    print(f"\n{sum(results)}/{len(results)} passed in {time.time() - t0:.1f}s")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
