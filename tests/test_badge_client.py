"""The badge's Jarvis client (C, firmware/ear-voice/main/jarvis) against the real Jarvis
server and fake ASR/LLM/TTS: discovery, automatic pairing, the challenge-response
hello, a spoken hold-to-talk turn with pre-roll, Jarvis's voice coming back, the battery state, revocation, and a rogue "Jarvis" on the network that answers discovery.
Run after firmware/ear-voice/tests/host/build.sh (tests/run_all.sh builds once, then runs suites side by side).
Run: python tests/test_badge_client.py"""
import asyncio
import hashlib
import json
import math
import os
import socket
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tests"))

import numpy as np                       # noqa: E402

import fake_services                     # noqa: E402
from aiohttp import WSMsgType, web       # noqa: E402

from jarvis import audio, auth, pairing, tools  # noqa: E402
from test_e2e import FAKE, JV, check, jarvis, results, start  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.checkout_tmp import SIM, TMP, free_port  # noqa: E402 (this checkout's simulator and ports)

UDP = free_port(socket.SOCK_DGRAM)
ROGUE_UDP, ROGUE_WS = free_port(socket.SOCK_DGRAM), free_port()


async def main():
    fake = fake_services.make_app()
    fr = await start(fake, FAKE)
    base = f"http://127.0.0.1:{FAKE}/v1"
    tmp = Path(tempfile.mkdtemp())
    ctx, jr, http = await jarvis({"server": {"device_key": "secret-k", "log_dir": str(tmp / "logs"),
                                             "devices_file": str(tmp / "devices.sqlite3")},
                                  "llm": {"url": base}, "asr": {"backend": "mlx", "url": base},
                                  "tts": {"backend": "mlx", "url": base}})
    disc = await pairing.start_discovery("127.0.0.1", UDP, JV)

    key_file, wav = tmp / "key", tmp / "speech.wav"
    pcm = (0.2 * 32767 * np.sin(2 * math.pi * 220 * np.arange(16000 * 2) / 16000)).astype("<i2").tobytes()
    wav.write_bytes(audio.pcm_to_wav(pcm, 16000))
    fake["asr_calls"].clear()

    proc = await asyncio.create_subprocess_exec(
        str(SIM), "127.0.0.1", str(UDP), str(wav), "14",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env=dict(os.environ, JV_KEY_FILE=str(key_file), ASAN_OPTIONS="detect_leaks=0"))
    lines, t0, faced, battery = [], time.monotonic(), None, []

    async def read():
        nonlocal faced
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                return
            line = raw.decode().strip()
            lines.append((round(time.monotonic() - t0, 2), line))
            if line == "PHASE idle" and any(x[1].startswith("HEARD") for x in lines) and faced is None:
                sess = next(iter(ctx["sessions"].values()))
                battery.append(sess.state.get("battery"))
                faced = True
                await sess.send("metrics", asr_ms=123, first_audio_ms=456,
                                llm_first_ms="private-invalid-timing", total_ms=-1,
                                transcript="private-metrics-transcript", reply="private-metrics-reply",
                                unrecognized_ms=777)

    reader = asyncio.create_task(read())
    await asyncio.wait_for(proc.wait(), 40)
    await reader
    err = (await proc.stderr.read()).decode()
    text = [l for _, l in lines]

    check("finds Jarvis by UDP discovery and asks to pair with a six-digit code",
          [l for l in text if l.startswith("LINK")][0] == "LINK FINDING"
          and any(l.startswith("LINK PAIRING ") and len(l.split()[2]) == 6 for l in text),
          text[:4])
    stored = key_file.read_text() if key_file.exists() else ""
    dev, _, key = stored.partition(":")
    check("after approval the badge stores its own device id and key and connects with the handshake",
          ctx["devices"].key_for(dev) == key and len(key) == 64 and key != "secret-k"
          and any(l.startswith("LINK ONLINE") for l in text), (stored[:20], text[:6]))
    m = ctx["turns"][0] if ctx["turns"] else {}
    heard = fake["asr_calls"][-1] if fake["asr_calls"] else 0
    check("hold-to-talk turn: 2 s of speech plus about 0.3 s of pre-roll reach the server",
          m.get("input") == "audio" and 2.2 <= heard <= 2.45, (heard, m.get("input")))
    check("the server's phases arrive in order", [l for l in text if l.startswith("PHASE")][:4]
          == ["PHASE listening", "PHASE thinking", "PHASE speaking", "PHASE idle"],
          [l for l in text if l.startswith("PHASE")])
    audio_n = int(next(l for l in text if l.startswith("AUDIO")).split()[1])
    check("Jarvis's voice comes back as 16 kHz PCM", audio_n > 16000 * 0.5, audio_n)
    check("transcript and reply texts arrive", any(l.startswith("TEXT transcript") for l in text)
          and any(l.startswith("TEXT reply") for l in text))
    check("battery state sent after connecting", battery == [64], battery)
    check("no memory errors in the C client (AddressSanitizer)", "ERROR: AddressSanitizer" not in err
          and "runtime error" not in err, err[-600:])
    check("voice timings log only whitelisted numeric fields",
          "voice timing: asr_ms=123" in err and "voice timing: first_audio_ms=456" in err
          and "private-" not in err and "unrecognized_ms" not in err
          and "voice timing: total_ms=-1" not in err, err[-600:])

    # second run: the key is already stored, so no pairing
    proc = await asyncio.create_subprocess_exec(
        str(SIM), "127.0.0.1", str(UDP), "-", "3", stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, env=dict(os.environ, JV_KEY_FILE=str(key_file), ASAN_OPTIONS="detect_leaks=0"))
    out = (await asyncio.wait_for(proc.communicate(), 20))[0].decode().splitlines()
    check("restart with a stored key: straight online, no pairing",
          any(l.startswith("LINK ONLINE") for l in out) and not any(l.startswith("LINK PAIRING") for l in out), out[:4])

    async def run_badge(seconds, env=None, port=UDP, stop=None):
        """The simulated badge for at most `seconds`; `stop` (an Event) ends it sooner, as its time
        running out does."""
        proc = await asyncio.create_subprocess_exec(
            str(SIM), "127.0.0.1", str(port), "-", str(seconds), stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env={**os.environ, "JV_KEY_FILE": str(key_file), "JV_FILES_DIR": str(tmp / "libraries"),
                 "ASAN_OPTIONS": "detect_leaks=0", **(env or {})})
        async def term():
            await stop.wait()
            if proc.returncode is None:
                proc.terminate()
        ender = asyncio.create_task(term()) if stop else None
        out = []
        while True:
            raw = await asyncio.wait_for(proc.stdout.readline(), 90)
            if not raw:
                break
            line = raw.decode().strip()
            out.append(line)
        err = (await proc.stderr.read()).decode()
        await proc.wait()
        if ender:
            ender.cancel()
        return out, err

    # Lua apps (server/jarvis/scripts/, firmware/common/badge_script): every app Jarvis installs is a
    # Kept app (its "-- jarvis-app" line); POST /api/script installs one (the admin's, all permissions)
    sdir = tmp / "badge_scripts"
    ctx["cfg"]["server"]["scripts_dir"] = str(sdir)
    ctx["cfg"]["server"]["memory_file"] = str(sdir / "memory.json")        # (memory.py: beside the app)
    demo = ("local ui = use 'ui'\n"
            "ui.app{\n"
            "  init = {mood = 'happy'},\n"
            "  view = function(s) return ui.page{ui.title(s.mood)} end,\n"
            "  update = function(s, e, fx)\n"
            "    if e.type == 'start' then fx.show('happy', 0) fx.send('back', {away_min = 999}) fx.send('hello', {n = 1})\n"
            "    elseif e.type == 'message' then s.mood = e.data.mood fx.show(e.data.mood, 0) fx.send('got', e.data) end\n"
            "  end,\n"
            "}\n")
    # An app that shows the line "sad" when it starts (the API's pushes and a replayed signature).
    sad = ("local ui = use 'ui' ui.app{view = function() return ui.page{ui.title 'Sad'} end, "
           "update = function(s, e, fx) if e.type == 'start' then fx.show('sad', 0) end end}")
    sdir.mkdir(parents=True, exist_ok=True)

    async def install(code, **body):
        """POST /api/script: (HTTP status, its answer)."""
        async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"code": code, **body}) as r:
            return r.status, await r.json()

    async def script_run(seconds, during=None, env=None, linger=0.5):
        """Run the badge with `during`; once it has what it needs, the badge stops `linger` s later
        (time for its last lines) rather than at the end of `seconds`, its upper bound."""
        for _ in range(100):        # the last run's session goes first (else `during` gets a dying one)
            if not any(s.node == "badge" for s in ctx["sessions"].values()):
                break
            await asyncio.sleep(0.05)
        stop = asyncio.Event()
        task = asyncio.create_task(run_badge(seconds, env=env, stop=stop))
        got = {}
        for _ in range(int(seconds * 20)):
            sess = next((s for s in ctx["sessions"].values() if s.node == "badge"), None)
            if sess and during and not got:
                got = await during(sess) or {"done": True}
                if linger is not None:              # (None: it runs its time: taps scripted at set times)
                    await asyncio.sleep(linger)
                    stop.set()
                break
            if task.done():
                break
            await asyncio.sleep(0.05)
        out, err = await task
        return got, out, err

    def events():
        return [e["name"] for e in ctx["script_events"]][::-1] if "script_events" in ctx else []

    async def first(sess):
        for _ in range(60):
            if sess.sync_task and sess.sync_task.done():
                break
            await asyncio.sleep(0.05)
        connected_with = sess.script_hash
        status, answer = await install(demo)
        await asyncio.sleep(0.3)
        async with http.post(f"http://127.0.0.1:{JV}/api/script-msg",
                             json={"data": {"mood": "sad"}}) as r:
            msg_ok = r.status == 200
        await asyncio.sleep(0.4)
        cnonce, snonce = sess.nonces
        replay = "new@" + sess.script_hash
        sig = auth.script_sig(ctx["devices"].key_for(sess.device), snonce, cnonce, replay, sad_app)
        return {"connected_with": connected_with, "status": status, "answer": answer, "hash": sess.script_hash,
                "note": sess.script_note, "msg_ok": msg_ok, "events": events(), "sig": sig, "replay": replay,
                "scripts": await (await http.get(f"http://127.0.0.1:{JV}/api/scripts")).json()}
    sad_app = "-- jarvis-app " + "c" * 32 + " Sad\n" + sad
    s1, sout1, serr1 = await script_run(5, first)
    demo_hash = (s1.get("answer") or {}).get("hash")
    check("connect: Jarvis sends no app; POST /api/script installs a signed Jarvis app in Kept and the badge runs it",
          s1.get("connected_with") == "" and s1.get("status") == 200 and s1.get("hash") == demo_hash
          and s1.get("note") == "generated" and "script_status" in s1.get("events", [])
          and 'SHELL app_show ["happy",0,16777215]' in sout1, (s1.get("answer"), s1.get("events"), [l for l in sout1 if "SHELL" in l]))
    check("the app's send() reaches Jarvis; a script_msg reaches its on('message') and shows it",
          s1.get("msg_ok") and [e for e in s1["events"] if e != "script_status"][-2:] == ["hello", "got"] and 'SHELL app_show ["sad",0,16777215]' in sout1
          and ctx["script_events"][0]["data"] == {"mood": "sad"}, (s1.get("events"), sout1[-6:]))
    check("an app cannot send the shell's own events (send('back') is refused by the kernel)",
          "back" not in s1.get("events", []) and any("send(\"back\") refused" in l for l in sout1 + serr1.splitlines()
                                                    if isinstance(l, str)), [l for l in sout1 if "refused" in l][:3])
    st = s1.get("scripts", {})
    check("/api/scripts says what the badge runs", (st.get("online") or [{}])[0].get("runs") == demo_hash
          and st["online"][0].get("note") == "generated", st)

    async def again(sess):
        for _ in range(40):
            if sess.script_hash:
                break
            await asyncio.sleep(0.05)
        n0 = len(ctx["script_events"])
        await sess.send("script", name=s1["replay"], code=sad_app, sig=s1["sig"])     # old connection's
        await sess.send("script", name=s1["replay"], code=sad_app, sig="0" * 64)
        await asyncio.sleep(0.5)
        return {"new": [e for e in list(ctx["script_events"])[:len(ctx["script_events"]) - n0]][::-1],
                "hash": sess.script_hash, "note": sess.script_note}
    s2, sout2, serr2 = await script_run(3, again)
    statuses = [e["data"] for e in s2.get("new", []) if e["name"] == "script_status"]
    check("restart: the badge starts the Jarvis app that ran last by itself; Jarvis sends nothing",
          'SHELL app_show ["happy",0,16777215]' in sout2 and s2.get("note") == "generated" and len(statuses) == 2,
          (statuses, [l for l in sout2 if "SHELL" in l]))
    check("an install signed for an earlier connection (a replay) or with a wrong signature is refused, the app stays",
          [s.get("error") for s in statuses] == ["bad signature", "bad signature"] and s2.get("hash") == demo_hash
          and 'SHELL app_show ["sad",0,16777215]' not in sout2, statuses)

    # Home stops the app; it stays in Kept, and starts again at the next boot.
    async def went_home(sess):
        for _ in range(60):
            if any(e["name"] == "home" for e in list(ctx["script_events"])[:5]):
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.3)
        return {"hash": sess.script_hash, "note": sess.script_note}
    sh, kouth, _ = await script_run(4, went_home, env={"JV_HOME_AT": "1500"})
    check("Home parks the running app",
          "HOME" in kouth and "GESTURE home" not in kouth and sh.get("hash") == "" and sh.get("note") == "parked",
          (sh, [l for l in kouth if "HOME" in l or "SHELL" in l][:6]))

    # a crash while the app ran (JV_SCRIPT_CRASHED plays the restart): the badge pauses its start,
    # and Jarvis does not send it again by itself
    async def crashed(sess):
        await asyncio.sleep(1.0)
        return {"hash": sess.script_hash, "note": sess.script_note,
                "events": [e for e in list(ctx["script_events"])[:6]]}
    n_before = len(ctx["script_events"])
    sc, soutc, serrc = await script_run(3, crashed, env={"JV_SCRIPT_CRASHED": "1"})
    new = [e["name"] for e in list(ctx["script_events"])[:len(ctx["script_events"]) - n_before]]
    check("after a crash while the app ran: the badge does not start it (it stays in Kept), and Jarvis does not send it",
          sc.get("hash") == "" and sc.get("note") == "parked" and "script_status" not in new
          and 'SHELL app_show ["happy",0,16777215]' not in soutc, (sc, new))

    async def remove(sess):
        await asyncio.sleep(0.3)
        # a new app (the paused one is not open); then one refused (a syntax error): 422, the badge
        # goes on with the app it ran
        first_status, first_answer = await install(sad)
        syntax = await install("this is not lua")
        await asyncio.sleep(0.3)
        kept_hash = sess.script_hash
        # an app learns where things stand at its start (link, phase), not only on changes
        sticky_status, _ = await install("local ui = use 'ui' ui.app{view = function() return ui.page{ui.title 'Link'} end, "
                                         "update = function(s, e, fx) if e.type == 'link' then fx.send('link_now', e.state) end end}")
        await asyncio.sleep(0.4)
        link_now = next((e["data"] for e in ctx["script_events"] if e["name"] == "link_now"), None)
        good_hash = sess.script_hash
        cnonce, snonce = sess.nonces
        sig = auth.script_sig(ctx["devices"].key_for(sess.device), snonce, cnonce, "badge", "")
        sess.script_waiter = asyncio.get_running_loop().create_future()
        await sess.send("script", name="badge", code="", sig=sig)        # no longer an install
        refused = await asyncio.wait_for(sess.script_waiter, 2)
        assert not refused["ok"] and "Unknown app request" in refused["error"] and sess.script_hash == good_hash, refused
        status, answer = await install("local ui = use 'ui' ui.app{view = function() return ui.page{ui.title 'Frames'} end, "
                                       "update = function(s, e) if e.type == 'frame' then error('bad drawing') end end, "
                                       "tick = function() return 'frame' end}")
        assert status == 422 and "bad drawing" in answer["error"] and sess.script_hash == good_hash, (status, answer)
        status, bad = await install("local ui = use 'ui' ui.app{view = function() return ui.page{ui.title 'Oops'} end, "
                                    "update = function(s, e, fx) if e.type == 'start' then fx.remember('failed_trial', 1) oops() end end}")
        bad["sent"] = bad.get("sent")
        assert status == 422 and sess.script_hash == good_hash, (status, bad)
        await asyncio.sleep(0.5)
        assert not any(e["name"] == "call:remember" and "failed_trial" in str(e["data"])
                       for e in ctx["script_events"])
        err = next((e["data"] for e in ctx["script_events"] if e["name"] == "script_error"), None)
        # The vault keeps what the badge accepted, never a refused install (it lists apps to restore).
        from jarvis import vault as vault_mod
        store_ = vault_mod.store(ctx)
        codes = [store_.code(sess.device, v["digest"]) or "" for v in store_.versions(sess.device)] if store_ else None
        vault_seen = None if codes is None else (any("bad drawing" in c for c in codes), any("ui.title 'Sad'" in c for c in codes))
        _, gone = await install("")
        await asyncio.sleep(0.4)
        return {"bad": bad, "err": err, "gone": gone, "hash": sess.script_hash, "first": (first_status, first_answer),
                "vault_seen": vault_seen,
                "syntax": syntax, "kept_hash": kept_hash, "sticky_status": sticky_status, "link_now": link_now}
    s3, sout3, serr3 = await script_run(8, remove)
    check("an app the badge refuses (syntax error): 422 with its error, the badge keeps the app it ran",
          (s3.get("first") or [0])[0] == 200 and s3["syntax"][0] == 422 and "syntax error" in s3["syntax"][1].get("error", "")
          and s3["kept_hash"] == s3["first"][1].get("hash") != demo_hash
          and 'SHELL app_show ["sad",0,16777215]' in sout3, (s3.get("syntax"), s3.get("first")))
    check("the vault keeps an app the badge accepted and never one it refused",
          s3.get("vault_seen") == (False, True), s3.get("vault_seen"))
    check("an app gets the current link state at its start", s3.get("sticky_status") == 200 and s3.get("link_now") == "online",
          s3.get("link_now"))
    check("an app that fails as it starts is refused by the badge's check, with the error and its line",
          s3.get("bad", {}).get("sent") and "oops" in s3["bad"].get("error", "") and ":2:" in s3["bad"]["error"], s3.get("bad"))
    check("POST /api/script with empty code goes Home: the badge stops the app (it stays in Kept)",
          s3.get("gone", {}).get("ok") and s3.get("hash") == "" and "SHELL app_show [null,0,0]" in sout3, (s3, sout3[-4:]))
    from jarvis.scripts import MAX_CODE
    for code in ("x" * (MAX_CODE + 1), "棋" * (MAX_CODE // 3 + 1)):
        status, answer = await install(code)
        check(f"{len(code.encode())} source bytes refused before sending",
              status == 400 and f"at most {MAX_CODE}" in answer.get("error", ""), answer)
    # the rest of the API: the screen, sound, the battery, and what scripts ask of Jarvis
    rich = """
local ui = use 'ui'
ui.app{
  view = function()
    return ui.group{w = 240, h = 240, ui.circle{x = 120, y = 120, r = 60, color = 'orange', fill = true},
                    ui.label{x = 80, y = 110, text = 'Hi', color = 'white'}}
  end,
  update = function(s, e, fx)
    if e.type == 'start' then
      fx.show('Hello', 0)
      tone(880, 100)
      fx.send('battery', battery())
      fx.clock('clock')
      fx.remember('count', 41)
      fx.recall('count', 'recalled')
      fx.ask('what is 2+2?', 'asked')
      fx.jarvis('status_get', {}, 'status')
      fx.jarvis('laser_on', {}, 'refused')
      fx.say('Hello from the badge')
    elseif e.type == 'clock' then fx.send('clock', {hour = e.value and e.value.hour, err = e.error})
    elseif e.type == 'recalled' then fx.send('recalled', e.value)
    elseif e.type == 'asked' then fx.send('asked', {a = e.value, err = e.error})
    elseif e.type == 'status' then fx.send('status', e.value and e.value.battery)
    elseif e.type == 'refused' then fx.send('refused', e.error)
    end
  end,
}
"""
    async def rich_run(sess):
        await asyncio.sleep(0.3)
        async with http.post(f"http://127.0.0.1:{JV}/api/script",
                             json={"code": rich}) as r:
            st = r.status
        await asyncio.sleep(2.5)
        evs = {e["name"]: e["data"] for e in list(ctx["script_events"])[:40][::-1]}
        return {"status": st, "events": evs}
    rr, soutr, serrr = await script_run(6, rich_run)
    ev = rr.get("events", {})
    check("the screen, sound and battery from Lua: a text line, a drawing, a beep, the battery level",
          rr.get("status") == 200 and 'SHELL app_show ["Hello",0,16777215]' in soutr
          and any(l.startswith("SCREEN app") and l.endswith(" fce1") for l in soutr)       # the orange disc, drawn
          and "SOUND [[880,100,60]]" in soutr and ev.get("battery") == 64,
          (rr, [l for l in soutr if l.startswith(("SHELL app", "SCREEN", "SOUND"))]))
    check("scripts ask Jarvis: the time, a memory kept on the Mac, its language model, a badge tool; "
          "a tool not for programs is refused; say() is spoken, in phase speaking",
          isinstance((ev.get("clock") or {}).get("hour"), int) and ev.get("recalled") == 41
          and "Jarvis" in str((ev.get("asked") or {}).get("a")) and ev.get("status") == 64
          and "not a tool for programs" in str(ev.get("refused"))
          and (ev.get("call:say") or {}).get("ok") is True
          and "PHASE speaking" in soutr and "PHASE idle" in soutr[soutr.index("PHASE speaking"):]
          and json.loads((sdir / "memory.json").read_text())["apps"] == {"count": 41},
          {k: v for k, v in ev.items() if k in ("clock", "recalled", "asked", "status", "refused", "call:say")})

    # more abilities: commands Jarvis's LLM can call, the web through the Mac (never the Mac or the
    # LAN), a whole turn started by the script, the backlight and the microphone level
    from jarvis import scripts as jscripts
    real_ok = jscripts._address_ok
    jscripts.runtime._address_ok = lambda h, ip: h == "localhost" or real_ok(h, ip)     # the fake "web" on this machine
    web_url = f"http://localhost:{FAKE}/web"
    power = f"""
local ui = use 'ui'
local SENT = {{json = 'json', html = 'html', lan = 'lan', redirect = 'redirect', file = 'file'}}
ui.app{{
  commands = {{pomodoro = 'Start a focus timer'}},
  view = function(s) return ui.page{{s.pic and ui.image(s.pic) or ui.title 'Power'}} end,
  update = function(s, e, fx)
    if e.type == 'start' then
      fx.fetch('{web_url}/data.json', 'json')
      fx.fetch('{web_url}/page.html', 'html')
      fx.fetch('http://127.0.0.1:{JV}/api/status', 'lan')
      fx.fetch('{web_url}/to-lan?to=http://127.0.0.1:{JV}/api/status', 'redirect')
      fx.fetch('file:///etc/passwd', 'file')
      fx.fetch('{web_url}/big.txt', 'big')
      fx.fetch('{web_url}/deep.json', 'deep')
      brightness(30)
      fx.send('mic', mic_level())
      fx.status('focus timer: 12 min left')
      fx.picture('{web_url}/red.png', 'pic')
    elseif e.type == 'command' then
      fx.show('focus ' .. tostring(e.args), 0)
      return {{started = true, note = e.args}}
    elseif SENT[e.type] then fx.send(e.type, e.ok and e.value or e.error)
    elseif e.type == 'big' then
      fx.send('big', type(e.value) == 'string' and {{n = #e.value, head = e.value:sub(1, 2)}} or e.error)
    elseif e.type == 'deep' then          -- (JSON too deep for the badge comes as its text)
      fx.send('deep', e.ok and {{json = type(e.value) == 'table', n = type(e.value) == 'string' and #e.value or nil}} or e.error)
    elseif e.type == 'pic' then
      if e.ok then s.pic = e.value end
      fx.send('pic', e.ok and {{w = e.value.w, h = e.value.h}} or e.error)
    end
  end,
}}
"""
    # An app that would show its picture; the picture answers once the app is gone.
    late = ("local ui = use 'ui' ui.app{view = function(s) return ui.page{s.pic and ui.image(s.pic) or ui.title 'Late'} end, "
            "update = function(s, e, fx) if e.type == 'start' then "
            f"fx.picture('{web_url}/red.png', 'pic') elseif e.type == 'pic' and e.ok then s.pic = e.value end end}}")
    async def power_run(sess):
        await asyncio.sleep(0.3)
        async with http.post(f"http://127.0.0.1:{JV}/api/script",
                             json={"code": power}) as r:
            st = r.status
        await asyncio.sleep(1.5)
        cmds = list(sess.script_commands)
        from jarvis.turn import live_status
        from jarvis.badge import Badge as _H
        note = live_status(_H(ctx, sess), sess.caps)
        t0 = ctx["turn_seq"]
        async with http.post(f"http://127.0.0.1:{JV}/api/say", json={"session": sess.id, "text": "use command pomodoro"}) as r:
            pass
        for _ in range(300):
            if ctx["turn_seq"] > t0:
                break
            await asyncio.sleep(0.05)
        turn_cmd = ctx["turns"][0] if ctx["turn_seq"] > t0 else {}
        evs = {e["name"]: e["data"] for e in list(ctx["script_events"])[:60][::-1]}
        # tell(): the script starts a turn of its own; the old program's command is gone
        t1 = ctx["turn_seq"]
        async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"code": (
                "local ui = use 'ui' ui.app{view = function() return ui.page{ui.title 'Tell'} end, "
                "update = function(s, e, fx) if e.type == 'start' then fx.tell('hello from the badge') end end}")}) as r:
            pass
        for _ in range(300):
            if ctx["turn_seq"] > t1:
                break
            await asyncio.sleep(0.05)
        told = ctx["turns"][0] if ctx["turn_seq"] > t1 else {}
        # a name that passes the first check but resolves to this Mac when connecting (DNS
        # rebinding) is refused by the connection's own resolver
        saved = jscripts.runtime._public, jscripts.runtime._address_ok
        jscripts.runtime._public, jscripts.runtime._address_ok = (lambda h: True), real_ok
        try:
            await jscripts.fetch(ctx, f"http://localhost:{JV}/api/status")
            rebound = "fetched"
        except ValueError as e:
            rebound = str(e)
        jscripts.runtime._public, jscripts.runtime._address_ok = saved
        # removing the program takes its commands and status line from Jarvis too; a picture it asked
        # for that arrives after it is gone does not stick
        real_picture = jscripts.runtime.picture

        async def slow_picture(*args):
            await asyncio.sleep(0.6)
            return await real_picture(*args)
        jscripts.runtime.picture = slow_picture
        async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"code": late}) as r:
            pass
        sess.script_commands = [{"name": "stale", "description": "x"}]
        sess.script_status = "stale"
        async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"code": ""}) as r:
            pass
        removed = {"cmds": list(sess.script_commands), "status": sess.script_status}
        await asyncio.sleep(1.0)
        jscripts.runtime.picture = real_picture
        return {"rebound": rebound, "removed": removed, "status": st, "cmds": cmds, "turn": turn_cmd, "events": evs, "told": told, "note": note,
                "cmds_after": list(sess.script_commands)}
    pw, soutw, serrw = await script_run(14, power_run)
    jscripts.runtime._address_ok = real_ok
    ev = pw.get("events", {})
    tc = pw.get("turn", {})
    check("a script teaches Jarvis a command: its LLM gets the tool, calls it, the badge runs it and answers",
          pw.get("cmds") == [{"name": "pomodoro", "description": "Start a focus timer"}]
          and any(t["name"] == "cmd_pomodoro" and t["ok"] for t in tc.get("tools") or [])
          and "started" in (tc.get("reply") or "") and 'SHELL app_show ["focus until lunch",0,16777215]' in soutw,
          (pw.get("cmds"), tc.get("tools"), tc.get("reply")))
    check("fetch() through the Mac: JSON as a table, HTML as its text; the Mac and the LAN refused, also "
          "behind a redirect; only http(s)",
          ev.get("json") == {"temp": 21, "sky": "clear"} and "News All is well ." in str(ev.get("html"))
          and "not a public address" in str(ev.get("lan")) and "not a public address" in str(ev.get("redirect"))
          and "http:// or https://" in str(ev.get("file")),
          {k: ev.get(k) for k in ("json", "html", "lan", "redirect", "file")})
    check("tell(): the script starts a turn as if the wearer had said it; a new program's commands replace the old",
          pw.get("told", {}).get("transcript") == "(from the badge program) hello from the badge"
          and pw.get("cmds_after") == [],
          (pw.get("told", {}).get("transcript"), pw.get("cmds_after")))
    check("fetch() reads a page that arrives in pieces (not just the first 4 KB); JSON nested too deep "
          "for the badge comes as text; a name resolving to the Mac when connecting is refused",
          ev.get("big") == {"n": 15000, "head": "00"} and ev.get("deep", {}).get("json") is False
          and ev.get("deep", {}).get("n") == 600 and "not a public address" in str(pw.get("rebound")),
          (ev.get("big"), ev.get("deep"), pw.get("rebound")))
    screens = [x for x in soutw if x.startswith("SCREEN")]
    late_shown = [x for x in screens if x.startswith("SCREEN app")]          # (the last: the late app's)
    late_after = screens[len(screens) - screens[::-1].index(late_shown[-1]):] if late_shown else []
    check("removing the program takes its commands and status line from Jarvis; a late picture does not stick",
          pw.get("removed") == {"cmds": [], "status": None} and late_shown and not late_shown[-1].endswith(" f800")
          and late_after and all(l.startswith("SCREEN shell ") and not l.endswith(" f800") for l in late_after),
          (pw.get("removed"), late_shown[-1:], late_after[-8:]))
    check("status() puts a line in Jarvis's status note; picture() fits an image into 120 x 120 and the badge shows it",
          "badge script: focus timer: 12 min left" in pw.get("note", "")
          and ev.get("pic") == {"w": 120, "h": 120} and any(l.startswith("SCREEN app") and l.endswith(" f800") for l in soutw),
          (pw.get("note"), ev.get("pic"), [l for l in soutw if l.startswith("SCREEN")][-8:]))
    check("brightness() and mic_level() reach the badge's backlight and microphone",
          "BRIGHTNESS 30" in soutw and ev.get("mic") == 42, (ev.get("mic"), [l for l in soutw if "BRIGHT" in l]))

    # The libraries kept on the badge (badge_scripts/lib), the system shell among them: Jarvis sends the
    # files the badge does not have; the shell starts (the face, widgets), and badge_show puts widgets there
    import shutil
    from jarvis import scripts as js
    from jarvis.badge import Badge
    from jarvis.tools import execute
    shutil.copytree(ROOT / "badge_scripts" / "lib", sdir / "lib")
    files_dir = tmp / "badge_files"
    fenv = {"JV_FILES_DIR": str(files_dir)}
    # An app whose screen turns red on the message "mine" (and back on "release").
    prog = ("local ui = use 'ui'\n"
            "ui.app{\n"
            "  init = {mine = false},\n"
            "  view = function(s)\n"
            "    return ui.canvas{rev = s.mine and 1 or 0, draw = function() gfx.clear(s.mine and 'red' or 'black') end}\n"
            "  end,\n"
            "  update = function(s, e) if e.type == 'message' then s.mine = e.data.mine == true end end,\n"
            "}\n")

    def kept_files():
        """The libraries the badge keeps (its apps' records are dot files beside them)."""
        return sorted(p.name for p in files_dir.iterdir() if not p.name.startswith(".")) if files_dir.exists() else None

    async def home_run(sess):
        for _ in range(100):
            if sess.sync_task and sess.sync_task.done():
                break
            await asyncio.sleep(0.05)
        _, answer = await install(prog)
        for _ in range(100):
            if sess.script_hash == answer.get("hash") and "shell" in (sess.files or {}):
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.8)                                    # (the shell starts, says so)
        out = {"files": sorted(sess.files or {}), "hash_ok": bool(answer.get("hash")) and sess.script_hash == answer.get("hash"),
               "shell": "shell" in (sess.files or {})}
        seq = ctx["turn_seq"]
        async with http.post(f"http://127.0.0.1:{JV}/api/say", json={"session": sess.id, "text": "show a countdown"}):
            pass
        for _ in range(100):
            if ctx["turn_seq"] > seq:
                break
            await asyncio.sleep(0.05)
        out["turn"] = ctx["turns"][0] if ctx["turn_seq"] > seq else {}
        await asyncio.sleep(3.0)                                    # 2 s, then it rings and Jarvis speaks
        from jarvis.turn import live_status
        out["note"] = live_status(Badge(ctx, sess), sess.caps)
        out["events"] = {e["name"]: e["data"] for e in list(ctx["script_events"])[:30][::-1]}
        hv = Badge(ctx, sess)
        out["zh"] = await execute(hv, "badge_show", json.dumps({"title": "饕餮", "rows": [{"big": "饕餮"}]}, ensure_ascii=False))
        out["unsupported"] = await execute(hv, "badge_show", json.dumps({"title": "\U0010ffff", "rows": [{"text": "x"}]}, ensure_ascii=False))
        out["zh_ok"] = await execute(hv, "badge_show", json.dumps({"title": "专注时间到了", "rows": [{"text": "OK"}]}))
        out["bad"] = await execute(hv, "badge_show", json.dumps({"rows": [{"countdown": 0}]}))
        async with http.post(f"http://127.0.0.1:{JV}/api/script-msg",
                             json={"data": {"mine": True}}):
            pass
        await asyncio.sleep(0.3)
        out["card"] = await execute(hv, "badge_show", json.dumps({"title": "Hello", "rows": [{"text": "under the program"}]}))
        await asyncio.sleep(0.3)
        async with http.post(f"http://127.0.0.1:{JV}/api/script-msg",
                             json={"data": {"release": True}}):
            pass
        for _ in range(100):                                        # the tap comes at 9 s
            if sess.widget is None:
                break
            await asyncio.sleep(0.05)
        out["after_tap"] = sess.widget
        out["closed"] = [e["data"] for e in list(ctx["script_events"])[:10] if e["name"] == "widget_closed"]
        return out
    hr, south, serrh = await script_run(12, home_run, env=dict(fenv, JV_TAPS="9000"), linger=None)
    tc = hr.get("turn", {})
    msgs = [l for l in south if l.startswith("SHELL message")]
    check("the badge gets the libraries (the system UI: ui, check, facekit, gestures, halo, sfx, shell...; and motion, "
          "which Jarvis syncs); the shell starts (it draws the face) and the program runs beside it",
          hr.get("files") == sorted(set(js.SYSTEM_UI) | {"motion"}) and hr.get("hash_ok") and hr.get("shell")
          and kept_files() == ["motion"]
          and any(l.startswith("SCREEN shell") for l in south) and "script shell running" in serrh,
          (hr.get("files"), hr.get("hash_ok"), kept_files()))
    check("badge_show: Jarvis's LLM puts a countdown on the screen (large digits in a ring); it rings, "
          "Jarvis says what it was given, and the badge tells Jarvis",
          any(t["name"] == "badge_show" and t["ok"] for t in tc.get("tools") or [])
          and any('"countdown"' in l and '"Tea"' in l for l in msgs)
          and any(l.startswith("SOUND [[784,160") for l in south)
          and (hr.get("events", {}).get("call:say") or {}).get("args", {}).get("text") == "Tea is ready"
          and (hr.get("events", {}).get("widget_done") or {}).get("title") == "Tea",
          (tc.get("tools"), msgs[:3], [l for l in south if l.startswith("SOUND")], hr.get("events", {}).get("widget_done")))
    check("Jarvis's status note says what the badge shows", "the badge shows a screen 'Tea' (countdown), its countdown finished" in hr.get("note", ""),
          hr.get("note"))
    import re as _re
    def font_cps(p):
        return {int(x, 16) for x in _re.findall(r"/\* U\+([0-9A-F]{4,6}) ", (ROOT / p).read_text())}
    have = font_cps("firmware/ear-voice/main/fonts/si_yuan_black_icon_16.c") | \
        font_cps("firmware/ear-voice/main/fonts/badge_zh16.c")
    check("the font-derived coverage manifest matches every generated non-ASCII glyph",
          {ord(c) for c in js.BADGE_GLYPHS} == {c for c in have if c > 0x7e}
          and len(js.BADGE_GLYPHS) > 40000, len(js.BADGE_GLYPHS))
    check("badge_show accepts formerly missing text and reports genuinely unsupported glyphs",
          hr.get("zh_ok", {}).get("ok") and hr.get("zh", {}).get("ok")
          and not hr.get("unsupported", {}).get("ok")
          and "cannot draw" in hr.get("unsupported", {}).get("error", "")
          and "seconds is a number" in str(hr.get("bad")), (hr.get("zh_ok"), hr.get("zh"), hr.get("bad")))
    screens = [l.split()[1] for l in south if l.startswith("SCREEN")]
    held = screens[screens.index("app+shell"):] if "app+shell" in screens else []
    check("a program taking the screen takes it from an answer shown before (a line over it); a card "
          "that arrives while it holds the screen covers it until tapped, not a line whose words never show",
          hr.get("card", {}).get("ok") and "shell" in held, (hr.get("card"), screens[-12:]))
    check("a tap closes the widget, and Jarvis knows", hr.get("after_tap") is None and "TAP 120 120" in south
          and any(c.get("why") == "tap" for c in hr.get("closed") or []), (hr.get("after_tap"), hr.get("closed")))

    # again: nothing is sent (the badge names what it keeps); a changed library is sent, and the
    # shell keeps running; a library gone from the Mac (its file deleted) is removed from the badge
    def sent_files(err):
        return [l.split("jarvis: file ")[1].split(" (")[0] for l in err.splitlines() if "jarvis: file " in l]

    async def settle(sess):
        await asyncio.sleep(2.0)
        return {"files": dict(sess.files or {})}
    r2, out2, err2 = await script_run(4, settle, env=fenv)
    (sdir / "lib" / "sfx.lua").write_text((sdir / "lib" / "sfx.lua").read_text().replace("beep = {{880, 120}}", "beep = {{900, 120}}"))
    (sdir / "lib" / "extra.lua").write_text("return {x = 1}\n")
    r3, out3, err3 = await script_run(4, settle, env=fenv)
    (sdir / "lib" / "extra.lua").unlink()
    r4, out4, err4 = await script_run(4, settle, env=fenv)
    check("a badge syncs app libraries without restarting the shell; managed UI stays unchanged; "
          "a library deleted on the Mac is removed from the badge",
          sent_files(err2) == [] and sorted(sent_files(err3)) == ["extra"] and sent_files(err4) == ["extra"]
          and sum("script badge running" in l for l in err3.splitlines()) == 0
          and sum("script shell running" in l for l in err3.splitlines()) == 1
          and "extra" in r3.get("files", {}) and "extra" not in r4.get("files", {})
          and kept_files() == ["motion"],
          (sent_files(err2), sent_files(err3), sent_files(err4),
           [l for l in err3.splitlines() if "running" in l]))
    shutil.rmtree(sdir / "lib")

    # Permissions (server/jarvis/grants.py): what a program may do through Jarvis
    from jarvis import grants as jgrants
    asks_all = ("local ui = use 'ui'\n"
                "ui.app{\n"
                "  commands = {ping = 'answers pong'},\n"
                "  view = function() return ui.page{ui.title 'Asks'} end,\n"
                "  update = function(s, e, fx)\n"
                "    if e.type == 'start' then\n"
                "      fx.say('hi') fx.fetch('https://example.com/x', 'fetched') fx.tell('hello')\n"
                "      fx.picture('https://example.com/p.png', 'pic') fx.ask('what is 2+2', 'asked')\n"
                "      fx.remember('k', 1) fx.after(600, 'later')\n"
                "    elseif e.type == 'asked' then fx.send('asked', {a = e.value, e = e.error})\n"
                "    elseif e.type == 'later' then fx.send('done', {})\n"
                "    elseif e.type == 'command' then return 'pong' end\n"
                "  end,\n"
                "}\n")

    async def in_origin(who, allowed, fn):
        jgrants.origin.set((who, frozenset(allowed)))
        return await fn()

    def denied():
        return sorted({e["data"]["permission"] for e in ctx["script_events"] if e["name"] == "denied"})

    async def perms_run(sess):
        out = {}
        for _ in range(100):
            if sess.script_hash is not None and sess.sync_task and sess.sync_task.done():
                break
            await asyncio.sleep(0.05)
        hv = Badge(ctx, sess)
        for label, allow in (("none", []), ("all", list(jgrants.PERMS))):
            ctx["script_events"].clear()
            async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"code": asks_all, "allow": allow}) as r:
                out[label + "_push"] = r.status
            for _ in range(60):
                if any(e["name"] == "done" for e in ctx["script_events"]):
                    break
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.3)
            out[label] = denied()
            out[label + "_asked"] = next((e["data"] for e in ctx["script_events"] if e["name"] == "asked"), None)
            out[label + "_note"] = __import__("jarvis.turn", fromlist=["x"]).live_status(hv, sess.caps)
            out[label + "_cmds"] = [t["function"]["name"] for t in js.command_schemas(hv)]
            await sess.cancel_turn()
        # a turn the program started: only its own tools (its commands only with "commands"; never
        # badge_program or standing_add)
        for label, allow in (("talk", ["converse"]), ("talkcmd", ["converse", "commands"])):
            code = ("local ui = use 'ui' ui.app{commands = {ping = 'answers pong'}, "
                    "view = function() return ui.page{ui.title 'Talk'} end, "
                    "update = function(s, e, fx) if e.type == 'start' then fx.after(300, 'talk') "
                    "elseif e.type == 'talk' then fx.tell('make the badge show a happy face') "
                    "elseif e.type == 'command' then return 'pong' end end}\n")
            seq, n = ctx["turn_seq"], len(fake["llm_requests"])
            async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"code": code, "allow": allow}) as r:
                assert r.status == 200
            for _ in range(100):
                if ctx["turn_seq"] > seq:
                    break
                await asyncio.sleep(0.05)
            body = fake["llm_requests"][n] if len(fake["llm_requests"]) > n else {}
            out[label] = sorted(t["function"]["name"] for t in body.get("tools", []))
        async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"code": ""}) as r:
            pass
        # who may grant: badge_program's allow counts in the wearer's turn, not a standing instruction's
        # or a program's
        fake["program_requests"].clear()
        async def written(args):                 # (badge_program starts it; the job's end is the result)
            res = await execute(hv, "badge_program", json.dumps(args))
            return await ctx["making"].task if res.get("started") else res
        out["by_wearer"] = await asyncio.create_task(in_origin("wearer", jgrants.PERMS, lambda: written(
            {"action": "create", "request": "make the badge show a happy face", "allow": ["speak"]})))
        out["by_standing"] = await asyncio.create_task(in_origin("standing", jgrants.PERMS, lambda: written(
            {"action": "edit", "request": "make the badge show a happy face", "allow": ["internet"]})))
        for _ in range(100):                     # (each end is told in a turn of its own: let them pass)
            if not ctx.get("inbox") and (sess.turn_task is None or sess.turn_task.done()):
                break
            await asyncio.sleep(0.05)
        out["by_program"] = await asyncio.create_task(in_origin("program", jgrants.PERMS, lambda: execute(
            hv, "badge_program", json.dumps({"action": "edit", "request": "make the badge show a happy face", "allow": ["internet"]}))))
        out["gen_note"] = "does NOT have permission" in (fake["program_requests"][0]["system"] if fake["program_requests"] else "")
        # the running program's permissions: the wearer's next words decide a grant (decided by
        # Jarvis's code, not its model)
        async def wearer_says(text):
            seq = ctx["turn_seq"]
            async with http.post(f"http://127.0.0.1:{JV}/api/say", json={"session": sess.id, "text": text}):
                pass
            for _ in range(100):
                if ctx["turn_seq"] > seq:
                    break
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.2)
        async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"code": NET, "allow": ["internet", "speak"]}) as r:
            out["net_push"] = r.status
            net_app = (sess.programs or {}).get((await r.json()).get("hash"))     # NET as installed
        await asyncio.sleep(0.5)
        ctx["script_events"].clear()
        async with http.post(f"http://127.0.0.1:{JV}/api/script-msg", json={"data": {}}) as r:
            pass
        await asyncio.sleep(0.8)
        out["net_denied"] = denied()
        out["list"] = await execute(hv, "badge_permissions", json.dumps({"action": "list"}))
        out["revoke"] = await execute(hv, "badge_permissions", json.dumps({"action": "revoke", "permissions": ["internet"]}))
        ctx["script_events"].clear()
        async with http.post(f"http://127.0.0.1:{JV}/api/script-msg", json={"data": {}}) as r:
            pass
        await asyncio.sleep(0.8)
        out["revoked_denied"] = denied()
        out["grant_by_program"] = await asyncio.create_task(in_origin("program", ["internet"], lambda: execute(
            hv, "badge_permissions", json.dumps({"action": "grant", "permissions": ["internet"]}))))
        out["grant_asked"] = await execute(hv, "badge_permissions", json.dumps({"action": "grant", "permissions": ["internet"]}))
        out["grant_pending"] = sorted(jgrants.recorded(ctx, net_app) or ())
        agree = json.dumps({"action": "grant", "permissions": ["internet"], "agreed": True})
        out["agreed_too_soon"] = await execute(hv, "badge_permissions", agree)      # (no answer from the wearer yet)
        await wearer_says("不行")
        out["after_no"] = sorted(jgrants.recorded(ctx, net_app) or ())
        await execute(hv, "badge_permissions", json.dumps({"action": "grant", "permissions": ["internet"]}))
        await wearer_says("sure, let it go online")
        out["grant_back_call"] = await execute(hv, "badge_permissions", agree)     # (the model judged they agreed)
        out["grant_back"] = sorted(jgrants.recorded(ctx, net_app) or ())
        out["mem"] = sorted(p.name for p in sdir.glob("*memory.json"))
        # badge_show's spoken end is Jarvis's own words: said even for a program without speak
        shutil.copytree(ROOT / "badge_scripts" / "lib", sdir / "lib", dirs_exist_ok=True)
        async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"code": "local ui = use 'ui' ui.app{view = function() return ui.page{ui.title 'Home'} end}\n", "allow": []}) as r:
            out["home_push"] = r.status
        ctx["script_events"].clear()
        out["show"] = await execute(hv, "badge_show", json.dumps({"rows": [{"countdown": 1,
                                                                            "say_at_end": "Tea is ready"}]}))
        await asyncio.sleep(2.5)
        out["show_denied"] = denied()
        await asyncio.sleep(1.0)
        out["show_said"] = (next((e["data"] for e in ctx["script_events"] if e["name"] == "call:say"), {}) or {}).get("args")
        return out
    NET = ("local ui = use 'ui' ui.app{view = function() return ui.page{ui.title 'Net'} end, "
           "update = function(s, e, fx) if e.type == 'message' then fx.fetch('https://example.com/y', 'fetched') "
           "fx.remember('mine', 1) end end}\n")
    pr, pout, perr = await script_run(45, perms_run, env={"JV_FILES_DIR": str(tmp / 'perm_files')})
    check("a program granted nothing (the admin API naming none): say, fetch, a web picture, tell and "
          "commands are refused; ask() and remember() are free",
          pr.get("none_push") == 200 and pr.get("none") == ["commands", "converse", "internet", "speak"]
          and (pr.get("none_asked") or {}).get("a") and "may use: nothing beyond the badge" in pr.get("none_note", ""),
          {k: pr.get(k) for k in ("none_push", "none", "none_asked")})
    check("granted everything (the admin API's default): nothing refused, its voice command is Jarvis's",
          pr.get("all") == [] and pr.get("all_cmds") == ["cmd_ping"] and pr.get("none_cmds") == []
          and "may use: internet, speak, converse, commands" in pr.get("all_note", ""),
          {k: pr.get(k) for k in ("all", "all_cmds", "none_cmds")})
    check("a conversation a program starts offers only the tools its permissions allow: never badge_program, "
          "badge_permissions or standing_add; its own commands only with the commands permission",
          pr.get("talk") and "badge_show" in pr["talk"] and not {"badge_program", "badge_permissions",
                                                                    "standing_add", "cmd_ping"} & set(pr["talk"])
          and "cmd_ping" in (pr.get("talkcmd") or []) and "badge_program" not in (pr.get("talkcmd") or []),
          (pr.get("talk"), pr.get("talkcmd")))
    check("badge_program grants what the wearer asked for in the wearer's turn; not in a standing "
          "instruction's turn; a program's turn may not call it; the program writer is told what is missing",
          pr.get("by_wearer", {}).get("ok") and pr["by_wearer"].get("permissions") == ["speak"]
          and pr.get("by_standing", {}).get("permissions") == ["speak"]
          and not pr.get("by_program", {}).get("ok") and pr.get("gen_note"),
          {k: pr.get(k) for k in ("by_wearer", "by_standing", "by_program", "gen_note")})
    check("a program granted internet and speak: its fetch goes through; listed as granted",
          pr.get("net_push") == 200 and pr.get("net_denied") == [] and pr.get("list", {}).get("granted") == ["internet", "speak"],
          {k: pr.get(k) for k in ("net_push", "net_denied", "list")})
    check("the wearer takes internet back: refused again; a program cannot grant it back; asked again, "
          "agreed before their answer is refused, a no grants nothing, and the model's agreed after their "
          "answer brings it back",
          pr.get("revoke", {}).get("granted") == ["speak"] and pr.get("revoked_denied") == ["internet"]
          and not pr.get("grant_by_program", {}).get("ok") and pr.get("grant_asked", {}).get("asked") == ["internet"]
          and pr.get("grant_pending") == ["speak"] and not pr.get("agreed_too_soon", {}).get("ok")
          and pr.get("after_no") == ["speak"] and pr.get("grant_back_call", {}).get("ok")
          and pr.get("grant_back") == ["internet", "speak"],
          {k: pr.get(k) for k in ("revoke", "revoked_denied", "grant_by_program", "grant_asked", "grant_pending",
                                  "agreed_too_soon", "after_no", "grant_back_call", "grant_back")})
    check("the badge's programs keep their memory on the Mac (memory.json, namespace apps)", "memory.json" in pr.get("mem", []),
          pr.get("mem"))
    check("badge_show's spoken end (Jarvis's own words: the shell says it) is said even when the program has no speak",
          pr.get("home_push") == 200 and pr.get("show", {}).get("ok") and pr.get("show_denied") == []
          and (pr.get("show_said") or {}).get("text") == "Tea is ready",
          {k: pr.get(k) for k in ("home_push", "show", "show_denied", "show_said")})
    check("no memory errors with permissions", "ERROR: AddressSanitizer" not in perr and "runtime error" not in perr,
          perr[-400:])

    # The badge's IMU (motion): imu() for scripts; a shake (the shell sees it: gestures.lua) goes to the
    # script and to Jarvis, where a standing instruction on "shake" runs
    imu_app = (
        "local ui = use 'ui'\n"
        "ui.app{\n"
        "  init = {frames = 0},\n"
        "  view = function(s)\n"           # (it shows red only once its frames come)
        "    return ui.canvas{rev = s.frames > 0 and 1 or 0, draw = function() gfx.clear(s.frames > 0 and 'red' or 'black') end}\n"
        "  end,\n"
        "  update = function(s, e, fx)\n"
        "    if e.type == 'start' then\n"
        "      local p, r, y, gx, gy, gz, ax, ay, az, still = imu()\n"
        "      fx.send('imu', {ok = p ~= nil, p = p, r = r, g = p and math.sqrt(ax*ax + ay*ay + az*az), still = still})\n"
        "    elseif e.type == 'gesture' then fx.send('gesture', e.name)\n"
        "    elseif e.type == 'frame' then s.frames = s.frames + 1 end\n"
        "  end,\n"
        "  tick = function(s) return s.frames < 3 and 'frame' or nil end,\n"
        "}\n")
    from jarvis import standing as jstanding

    async def shake_run(sess):
        hv = Badge(ctx, sess)
        await js.settled(sess)
        _, installed = await install(imu_app)
        added = await execute(hv, "standing_add", json.dumps({"instruction": "Say: shaken.", "on": "shake"}))
        again = await execute(hv, "standing_add", json.dumps({"instruction": "say: shaken.", "on": "shake"}))
        jgrants.origin.set(("standing", frozenset()))                 # as in a turn an instruction started
        from_standing = await execute(hv, "standing_add", json.dumps({"instruction": "Say: more.", "on": "shake"}))
        jgrants.origin.set(("wearer", frozenset()))
        seq, n = ctx["turn_seq"], len(ctx.get("standing_events") or [])
        for _ in range(120):                                       # the shake comes at 2 s
            if len(ctx.get("standing_events") or []) > n:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(1.0)                                   # (its words reach the badge)
        evs = {e["name"]: e["data"] for e in list(ctx["script_events"])[:20][::-1]}
        items = len(jstanding.store(ctx).items)
        jstanding.store(ctx).items.clear()
        return {"added": added, "again": again, "from_standing": from_standing, "items": items,
                "model_turns": ctx["turn_seq"] - seq, "events": evs, "hash": installed.get("hash")}
    nr, outn, errn = await script_run(8, shake_run, env={"JV_SHAKE_AT": "2000"})
    ev = nr.get("events", {})
    check("the badge's IMU: imu() for scripts (held upright and still: pitch and roll 0, 1 g)",
          (ev.get("imu") or {}).get("ok") is True and abs((ev.get("imu") or {}).get("g", 0) - 1) < 0.01
          and abs((ev.get("imu") or {}).get("p", 99)) < 2 and abs((ev.get("imu") or {}).get("r", 99)) < 2
          and (ev.get("imu") or {}).get("still") is True, ev.get("imu"))
    check("a shake (the shell's detector) reaches the script and Jarvis, and a standing instruction on "
          "'shake' runs: \"Say: shaken.\" is said at once, without a model turn",
          "GESTURE shake" in outn and ev.get("gesture") == "shake" and nr.get("added", {}).get("ok")
          and nr.get("model_turns") == 0 and any("shaken." in l for l in outn if l.startswith("TEXT")),
          ([l for l in outn if "GESTURE" in l or l.startswith("TEXT")], ev.get("gesture"), nr.get("model_turns")))
    check("a program that draws only once its frames come gets them and shows (with the shell running)",
          any(l.startswith("SCREEN app") and l.endswith(" f9c6") for l in outn),         # (the named red)
          [l for l in outn if l.startswith("SCREEN")][-6:])
    check("the same instruction again is not added twice; carrying one out cannot add instructions",
          (nr.get("again") or {}).get("already") and nr.get("items") == 1
          and not (nr.get("from_standing") or {}).get("ok"), (nr.get("again"), nr.get("items"), nr.get("from_standing")))

    # Every gesture from the sensor up: the simulated IMU turns the badge as the chip would report it (gyro
    # rates, and gravity turning with them), so the real pose fusion, the shell's gestures.lua and the app
    # all run; claps raise the microphone level the app reads
    moves_app = (
        "local ui = use 'ui'\n"
        "ui.app{\n"
        "  init = {moves = {}, claps = 0, loud = false},\n"
        "  view = function(s) return ui.page{ui.title(#s.moves .. ' moves ' .. s.claps .. ' claps')} end,\n"
        "  update = function(s, e, fx)\n"
        "    if e.type == 'gesture' then\n"
        "      local p, r = imu()\n"
        "      s.moves[#s.moves + 1] = {name = e.name, p = p and math.floor(p + 0.5), r = r and math.floor(r + 0.5)}\n"
        "      fx.send('moves', s.moves)\n"
        "    elseif e.type == 'frame' then\n"
        "      local loud = mic_level() >= 70\n"
        "      if loud and not s.loud then s.claps = s.claps + 1 fx.send('claps', s.claps) end\n"
        "      s.loud = loud\n"
        "    end\n"
        "  end,\n"
        "  tick = function(s) return 'frame' end,\n"
        "}\n")
    MOVES = ["tilt_left", "tilt_right", "tip_forward", "tip_back", "face_down", "shake"]

    async def moves_run(sess):
        await js.settled(sess)
        _, installed = await install(moves_app)
        got = {}
        for _ in range(500):                                       # the moves run 4 s .. 18 s, the claps to 21 s
            evs = {e["name"]: e["data"] for e in list(ctx["script_events"])[:20][::-1]}
            got = {"moves": evs.get("moves") or [], "claps": evs.get("claps") or 0}
            if len(got["moves"]) >= len(MOVES) and got["claps"] >= 3:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(1.0)                                   # (nothing more comes)
        evs = {e["name"]: e["data"] for e in list(ctx["script_events"])[:20][::-1]}
        await install(imu_app)                                     # (the next run expects the IMU app back)
        return {"moves": evs.get("moves") or [], "claps": evs.get("claps") or 0, "ok": installed.get("ok", True)}
    plan = "4000:tilt_left,6500:tilt_right,9000:tip_forward,11500:tip_back,14000:face_down,17500:shake"
    mr, outm, _ = await script_run(30, moves_run, env={"JV_MOVES": plan, "JV_CLAPS": "19500,20000,20500"})
    names = [m.get("name") for m in mr.get("moves", [])]
    shell = [l.split(" ", 1)[1] for l in outm if l.startswith("GESTURE ")]
    check("each move the IMU reports is one gesture, named right, in order, through the pose fusion and the "
          "shell's detector to the app (tilt, tip, face down, shake)", names == MOVES and shell == MOVES, (names, shell))
    at = {m.get("name"): (m.get("p"), m.get("r")) for m in mr.get("moves", [])}
    check("the app's imu() agrees at each gesture: tilts roll (left -, right +), tips pitch (forward +, back -), "
          "face down pitch near -90",
          all(isinstance(v, int) for k in MOVES[:5] for v in (at.get(k) or (None, None)))
          and at["tilt_left"][1] < -20 < 20 < at["tilt_right"][1] and at["tip_forward"][0] > 20 > -20 > at["tip_back"][0]
          and at["face_down"][0] < -60, at)
    check("three claps are three loud moments in mic_level() for the app", mr.get("claps") == 3, mr.get("claps"))
    imu_hash = nr.get("hash")

    # Wi-Fi: Jarvis keeps and forgets networks on the badge (the admin page); swiping down opens Quick Controls and Wi-Fi opens the
    # setup hotspot (the shell asks the kernel: sys('wifi_setup')), and a tap closes it
    async def wifi_run(sess):
        await js.settled(sess)
        check("reconnect: the badge starts the IMU app again by itself", bool(imu_hash) and sess.script_hash == imu_hash)
        error = await js.install_app(sess, ctx, "")
        check("explicit stop exposes the Wi-Fi controls", error is None, error)
        out = {}
        for key, body in [("set", {"ssid": "Home net", "password": "correct horse"}), ("forget", {"forget": "Home net"}),
                          ("bad", {"forget": "x" * 33}), ("short", {"ssid": "Cafe", "password": "1234"})]:
            async with http.post(f"http://127.0.0.1:{JV}/api/wifi", json=body) as r:
                out[key] = r.status
            await asyncio.sleep(0.3)
        return out
    # On the badge alone: Quick Controls opens the Wi-Fi screen (a scan); Phone turns the hotspot on, Close off;
    # then a secured network, its password typed on the keypad (the key "abc", then "a", eight times), Join
    keys = ",".join(f"{8000 + i * 350}@{43 if i % 2 == 0 else 60}:{89 if i % 2 == 0 else 100}" for i in range(16))
    taps = f"3300@70:80,4000@120:220,4500@120:220,6000@70:80,7000@120:61,{keys},14000@197:216"
    wr, outw, errw = await script_run(18, wifi_run, env={"JV_TAPS": taps, "JV_FINGERS": "2800:1:120:-30,3000:0:120:210"}, linger=None)
    check("Wi-Fi from the admin page: a network is kept and joined, one is forgotten; a bad name or a short "
          "password is refused before the badge", "WIFI set Home net 13" in outw and "WIFI forget Home net" in outw
          and wr.get("set") == 200 and wr.get("forget") == 200 and wr.get("bad") == 400 and wr.get("short") == 400,
          (wr, [l for l in outw if l.startswith("WIFI")]))
    wl = [l for l in outw if l.startswith("WIFI")]
    on_at = outw.index("WIFI setup on") if "WIFI setup on" in outw else -1
    check("on the badge: Quick Controls opens Wi-Fi (a scan); Phone turns the hotspot on, Close turns it off",
          "WIFI scan" in outw and on_at > 0 and "WIFI setup off" in outw[on_at:], wl)
    check("on the badge: a secured network tapped, its password typed on the keypad, Join: kept and joined",
          "WIFI join Home net [aaaaaaaa]" in outw and outw.index("WIFI join Home net [aaaaaaaa]") > on_at, wl)

    # Jarvis writes the program itself (badge_program): the LLM's tool call, the programmer prompt,
    # the badge's check, a fix after an error, giving up and keeping the old one, and reset
    async def programmed(sess):
        await asyncio.sleep(0.5)
        out = {}
        for key, text in [("happy", "make the badge show a happy face"),
                          ("broken", "badge: broken first, then love while speaking"),
                          ("fails", "a badge program that fails"),
                          ("data", "a water counter as a data app"),
                          ("reset", "badge back to normal")]:
            n0, t0 = len(fake["program_requests"]), ctx["turn_seq"]
            async with http.post(f"http://127.0.0.1:{JV}/api/say", json={"session": sess.id, "text": text}) as r:
                assert r.status == 200
            for _ in range(600):
                if ctx["turn_seq"] > t0:
                    break
                await asyncio.sleep(0.05)
            asked = ctx["turns"][0] if ctx["turn_seq"] > t0 else {}
            # written in the background: the turn only starts it, and Jarvis says the result in a turn of its own
            for _ in range(900 if key not in ("reset", "data") else 0):   # (a data app is made within its turn)
                if ctx["turn_seq"] > t0 + 1:
                    break
                await asyncio.sleep(0.05)
            code = (sess.programs or {}).get(sess.script_hash) if sess.script_hash else None
            pending = list((tmp / "libraries").glob(".update-*"))
            out[key] = {"tools": asked.get("tools"), "first": asked.get("reply"),
                        "turns": [(str(t.get("transcript"))[:50], t.get("reply"), t.get("cancelled"), t.get("error"))
                                  for t in list(ctx["turns"])[:3]],
                        "made": (ctx.get("making").result if ctx.get("making") else None) if key not in ("reset", "data") else None,
                        "staged": [p.read_text().partition("\n")[2] for p in pending],
                        "reply": ctx["turns"][0].get("reply") if ctx["turn_seq"] > t0 else None,
                        "eyes": ctx["turns"][0].get("eyes") if ctx["turn_seq"] > t0 else None,
                        "history": [type(m.get("content")).__name__ for m in sess.history],
                        "attempts": len(fake["program_requests"]) - n0,
                        "file": code, "hash": sess.script_hash}
        return out
    fake["program_requests"].clear()
    asked_before = len(fake["llm_requests"])
    pg, soutp, serrp = await script_run(60, programmed)
    hp, br, fl, rs, da = (pg.get(k, {}) for k in ("happy", "broken", "fails", "reset", "data"))
    check("app creation and reset: Jarvis says only the model's words about the result (nothing canned)",
          all((item.get("reply") or "").startswith("Done") for item in (hp, br, rs))
          and all(item.get("first") == "Writing it." for item in (hp, br, fl))
          and (fl.get("reply") or "").startswith("It did not work"), [(i.get("reply"), i.get("turns")) for i in (hp, br, fl, rs)])
    # Jarvis looks at what it wrote (jarvis/eyes.py): the kernel's own picture of the app's layer goes
    # with the turn that tells the wearer, and only with it.
    seen = [b["messages"][-1]["content"] for b in fake["llm_requests"][asked_before:]
            if isinstance(b["messages"][-1].get("content"), list)]
    words = [" ".join(p.get("text", "") for p in c) for c in seen]
    shots = []
    for c in seen:
        import base64
        import io
        from PIL import Image
        url = next(p["image_url"]["url"] for p in c if p.get("type") == "image_url")
        img = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
        shots.append((img.size, len(img.convert("RGB").getcolors(1 << 16) or ()) > 1))
    check("a finished app's turn carries the badge's picture of its screen; a failed app's does not, and the "
          "conversation keeps the words alone",
          hp.get("eyes") and br.get("eyes") and not fl.get("eyes") and len(seen) == 3
          and all("is finished" in w and "The picture is that app's screen" in w for w in words[:2])
          and shots == [((360, 360), True)] * 3 and (hp.get("reply") or "").endswith("I see it on the badge.")
          and (br.get("reply") or "").endswith("I see it on the badge.")     # (an edit of an app that keeps nothing)
          and set(rs.get("history") or ["?"]) <= {"str", "NoneType"}
          and not any(isinstance(m.get("content"), list) for b in fake["llm_requests"] for m in b["messages"][:-1]),
          (hp.get("eyes"), br.get("eyes"), fl.get("eyes"), words, shots, rs.get("history")))
    check("an app made within a turn (a data app): the model sees its screen before it speaks of it, once",
          da.get("tools") and [t["name"] for t in da["tools"]] == ["badge_app"] and da["tools"][0]["ok"]
          and (da.get("eyes") or {}).get("looks") == 1 and words[2:] and words[2].startswith("(The picture is the app's screen")
          and (da.get("reply") or "").endswith("I see it on the badge."), (da.get("tools"), da.get("eyes"), da.get("reply"), words[2:]))
    check("'make the badge show a happy face': Jarvis calls badge_program, its LLM writes the Lua, the badge runs it",
          hp.get("tools") and hp["tools"][0]["name"] == "badge_program" and hp["tools"][0]["ok"]
          and hp["attempts"] == 1 and "happy face and arcs" in (hp.get("file") or "")
          and any(l.startswith('SHELL app_show ["arcs 99') for l in soutp)
          and hp["hash"] == hashlib.sha256(hp["file"].encode()).hexdigest(), (hp, soutp[-6:]))
    check("a syntax error goes back to the writer; the repaired edit of the app on screen replaces it in place",
          br.get("attempts") == 2 and not br["staged"] and "love while speaking" in (br.get("file") or "")
          and br["file"].partition("\n")[0] == hp["file"].partition("\n")[0]          # the same app
          and br["hash"] == hashlib.sha256(br["file"].encode()).hexdigest()
          and "syntax error" in fake["program_requests"][2]["last"]
          and "happy face and arcs" not in fake["program_requests"][1]["system"]
          and any("happy face and arcs" in m["content"] for m in fake["program_requests"][1]["input"] if m["role"] == "user"), (br, [r["attempt"] for r in fake["program_requests"]]))
    check("a program that keeps failing: the writer's budget, then the old one stays (file and badge) and Jarvis says so",
          fl.get("attempts") == __import__("jarvis.scripts", fromlist=["x"]).ANSWERS and fl.get("file") == br.get("file") and fl.get("hash") == br.get("hash")
          and fl["tools"][0]["ok"] and fl["made"]["ok"] is False and "did not work" in (fl.get("reply") or ""), fl)
    kept = sorted((sdir / ".revisions").glob("[0-9a-f]" * 64)) if (sdir / ".revisions").exists() else []
    check("'back to normal': the badge goes Home (the app stays in Kept); Jarvis keeps every version it installed",
          rs.get("tools") and rs["tools"][0]["ok"] and rs.get("file") is None and rs.get("hash") == ""
          and any(k.name == hp.get("hash") for k in kept) and any(k.name == br.get("hash") for k in kept),
          (rs, [k.name[:12] for k in kept]))
    check("no memory errors with scripts", all("ERROR: AddressSanitizer" not in e and "runtime error" not in e
                                               for e in (serr1, serr2, serr3, serrc, serrp, serrr, serrw, errw)), (serr1 + serr2 + serr3 + serrc + serrp + serrr + serrw + errw)[-600:])

    # revoked on the admin page: the badge says so, keeps its key and does not pair by itself
    async with http.post(f"http://127.0.0.1:{JV}/api/device", json={"device": dev, "revoke": True}) as r:
        assert r.status == 200
    out2, _ = await run_badge(4)
    check("revoked: the badge reports it, keeps its key and does not pair again by itself",
          any(l == "LINK OFFLINE unregistered" for l in out2) and not any(l.startswith("LINK PAIRING") for l in out2)
          and key_file.read_text() == stored, out2[:5])
    out3, _ = await run_badge(12, env={"JV_AUTO_FORGET": "1"})
    dev3, _, key3 = key_file.read_text().partition(":")
    check("an explicit reset forgets the pairing; the badge pairs again and comes back online",
          any(l.startswith("LINK PAIRING") for l in out3) and any(l.startswith("LINK ONLINE") for l in out3)
          and dev3 != dev and ctx["devices"].key_for(dev3) == key3, out3[:8])

    # a rogue "Jarvis": answers discovery first (its own WebSocket port), then the real one's
    seen = {"hello": None, "after": []}

    async def rogue_ws(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        first = True
        async for m in ws:                    # every connection: hello, then anything else
            if m.type == WSMsgType.TEXT and first:
                first = False
                seen["hello"] = json.loads(m.data)
                await ws.send_str(json.dumps({"v": 1, "type": "challenge", "snonce": auth.new_nonce(),
                                              "proof": "0" * 64}))
            else:
                seen["after"].append(json.loads(m.data).get("type") if m.type == WSMsgType.TEXT else m.type.name)
        return ws
    rapp = web.Application()
    rapp.router.add_get("/badge", rogue_ws)
    rr = await start(rapp, ROGUE_WS)
    loop = asyncio.get_running_loop()

    class RogueDiscovery(asyncio.DatagramProtocol):
        def connection_made(self, tr):
            self.tr = tr

        def datagram_received(self, data, addr):
            self.tr.sendto(json.dumps({"v": 1, "type": "here", "port": ROGUE_WS}).encode(), addr)
            if self.real:
                self.tr.sendto(json.dumps({"v": 1, "type": "here", "port": JV}).encode(), addr)
    rd_tr, rd = await loop.create_datagram_endpoint(RogueDiscovery, local_addr=("127.0.0.1", ROGUE_UDP))
    rd.real = False
    out4, err4 = await run_badge(3, port=ROGUE_UDP)
    hello = seen["hello"] or {}
    check("a rogue answering discovery gets no key: the hello carries only an id and a nonce",
          hello.get("type") == "hello" and "key" not in hello and hello.get("device") == dev3
          and len(hello.get("cnonce", "")) == 32, hello)
    check("its fake proof is refused: no auth, no audio, nothing more is sent to it",
          not [t for t in seen["after"] if t not in ("CLOSE", "CLOSED", "CLOSING")]
          and any(l == "LINK OFFLINE impostor" for l in out4)
          and not any(l.startswith("LINK ONLINE") for l in out4), (seen["after"], out4[:5]))
    seen.update(hello=None, after=[])
    rd.real = True
    out5, err5 = await run_badge(4, port=ROGUE_UDP)
    check("with the real Jarvis answering too, the badge skips the rogue and connects to the one that proves the key",
          seen["hello"] is not None and any(l == "LINK ONLINE 127.0.0.1" for l in out5), out5[:6])
    check("no memory errors in these runs either", all("ERROR: AddressSanitizer" not in e and "runtime error" not in e
                                                     for e in (err4, err5)), (err4 + err5)[-400:])
    rd_tr.close()
    await rr.cleanup()

    disc.close()
    await http.close()
    await jr.cleanup()
    await fr.cleanup()


if __name__ == "__main__":
    t = time.time()
    asyncio.run(main())
    ok = sum(r for _, r in results)
    print(f"\n{ok}/{len(results)} passed in {time.time() - t:.1f}s")
    sys.exit(0 if ok == len(results) else 1)
