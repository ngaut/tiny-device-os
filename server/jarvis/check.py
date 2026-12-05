"""Self-check: python -m jarvis.check
Checks the LLM settings (url, model, key; the cloud model itself is not called), and tests TTS and ASR
(transcribing the synthesized sentence back), printing latencies."""
import argparse
import asyncio
import time
from pathlib import Path

import aiohttp

from . import config
from .audio import pcm_to_wav
from .backends import ASR, TTS

ROOT = Path(__file__).resolve().parents[2]
SENT = "Make a happy face, then tell me what time it is."      # TTS -> ASR round trip


async def main(cfg):
    ok = True
    async with aiohttp.ClientSession() as http:
        tts, asr = TTS(cfg["tts"], http), ASR(cfg["asr"], http)

        # The LLM is a paid cloud service: only its settings are checked here, no request is made.
        c = cfg["llm"]
        print(f"1. LLM  {c['url']}  {c['model'] or '(no model)'}  extra={c.get('extra')}")
        problems = [p for p, bad in (("[llm] model is not set in config.toml", not c.get("model")),
                                     ("[llm] url is not an https address", not str(c.get("url", "")).startswith("https://")),
                                     ("no API key: set JARVIS_LLM_API_KEY (e.g. in ~/.zprofile)", not c.get("api_key")))
                    if bad]
        for p in problems:
            print(f"   FAIL {p}")
        if not problems:
            print(f"   settings OK, key set ({len(c['api_key'])} characters; not checked with the service)")
        ok &= not problems

        print(f"2. TTS  {cfg['tts']['backend']}  {cfg['tts']['url']}  {cfg['tts']['model']}  voice {cfg['tts']['voice']}")
        pcm = b""
        try:
            t0 = time.monotonic()
            await tts.warmup()
            print(f"   load / warm-up {(time.monotonic() - t0) * 1000:.0f} ms, sample rate {tts.rate or '-'}")
            t0, first = time.monotonic(), None
            async for chunk in tts.synth(SENT):
                first = first or time.monotonic()
                pcm += chunk
            print(f"   first audio {(first - t0) * 1000:.0f} ms, {len(pcm) / 32000:.1f} s of audio "
                  f"in {(time.monotonic() - t0) * 1000:.0f} ms")
            out = ROOT / "logs" / "check_tts.wav"
            out.parent.mkdir(exist_ok=True)
            out.write_bytes(pcm_to_wav(pcm, 16000))
            print(f"   saved {out} (play it with afplay)")
        except Exception as e:
            ok = False
            print(f"   FAIL {e!r}")

        print(f"3. ASR  {cfg['asr']['backend']}  {cfg['asr']['url']}  {cfg['asr']['model']}")
        if pcm:
            try:
                t0 = time.monotonic()
                await asr.transcribe(b"\0\0" * 8000)              # the first request loads the model
                print(f"   load / warm-up {(time.monotonic() - t0) * 1000:.0f} ms")
                t0 = time.monotonic()
                text = await asr.transcribe(pcm)
                norm = lambda x: "".join(ch for ch in x.lower() if ch.isalnum())
                same = norm(text) == norm(SENT)
                print(f"   heard: {text} ({(time.monotonic() - t0) * 1000:.0f} ms, "
                      f"{'matches' if same else 'differs from'} the original: {SENT})")
            except Exception as e:
                ok = False
                print(f"   FAIL {e!r}")
        else:
            print("   skipped (no synthesized audio)")
    print("\nall OK" if ok else "\nproblems found, see FAIL above")
    return ok


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.toml"))
    a = ap.parse_args()
    raise SystemExit(0 if asyncio.run(main(config.load(a.config))) else 1)
