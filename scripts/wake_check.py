"""How well the badge hears "Jarvis", in silence: no speaker plays and no turn starts.

macOS speech synthesis writes each phrase to a file (nothing is played aloud). Each clip is scaled to
a level this badge's microphone really delivers (speech a metre off peaks near 2000 of 32768, soft
speech near 700, over a room at about 900) with steady noise under it, and joined with gaps longer
than the detector's cooldown. A set goes to the badge once (voice.test begin/chunk) and is fed to the
wake detector as microphone input (listen) under each setting (wake.tune): a detection is counted on
the badge and starts no turn, so no model is called. badge.py wake-check.
"""
import base64
import json
import sys
from pathlib import Path
import random
import secrets
import struct
import subprocess
import tempfile
import time
import wave

RATE = 16_000
VOICES = ["Samantha", "Daniel", "Karen", "Moira", "Rishi", "Fred", "Tessa", "Eddy (English (US))",
          "Reed (English (US))", "Tingting"]
NEGATIVE = ["Travis, could you pass the salt?", "The service was nervous and jarring.",
            "Let's start the meeting at nine.", "Harvest is coming, check the garden.",
            "Is it raining in Paris?"]
GAP_MS, LEAD_MS, NOISE_RMS = 2600, 1800, 180
SETTINGS = {                                    # name: wake.tune fields (gain_q8 0: automatic)
    "before": dict(gain_q8=256, threshold_milli=0, gate=2),
    "auto-gain": dict(gain_q8=0, threshold_milli=0, gate=1, above_x10=0),     # (the firmware's default)
    "auto-gain 0.58": dict(gain_q8=0, threshold_milli=580, gate=1, above_x10=0),
    "auto-gain 0.55": dict(gain_q8=0, threshold_milli=550, gate=1, above_x10=0),
    # the gate (wake_gate.h): the VAD alone, as before 2026-12-15, or with the room's floor at a margin
    "gate vad": dict(gain_q8=0, threshold_milli=0, gate=2),
    "gate room x1.5": dict(gain_q8=0, threshold_milli=0, gate=1, above_x10=15),
    "gate room x2": dict(gain_q8=0, threshold_milli=0, gate=1, above_x10=20),
    "gate room x3": dict(gain_q8=0, threshold_milli=0, gate=1, above_x10=30),
}


def synth(voice, words, directory):
    aiff = Path(directory) / f"{secrets.token_hex(4)}.aiff"
    wav = aiff.with_suffix(".wav")
    subprocess.run(["say", "-v", voice, "-o", str(aiff), "--", words], check=True)
    subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(wav)], check=True)
    with wave.open(str(wav), "rb") as w:
        return list(struct.unpack(f"<{w.getnframes()}h", w.readframes(w.getnframes())))


def at_level(samples, peak):
    top = max(1, max(abs(s) for s in samples))
    return [s * peak / top for s in samples]


def room(n, seed):
    """n samples of room noise at NOISE_RMS: low-passed, as a room's hum is (white noise this loud
    reads as speech to the badge's voice detector, and no quiet room did)."""
    rnd, y, out = random.Random(seed), 0.0, []
    for _ in range(n):
        y = 0.96 * y + rnd.gauss(0, 1)
        out.append(y)
    scale = NOISE_RMS / max(1e-9, (sum(v * v for v in out) / max(1, n)) ** .5)
    return [v * scale for v in out]


def mix(out, seed):
    noise = room(len(out), seed)
    pcm = [max(-32768, min(32767, int(s + e))) for s, e in zip(out, noise)]
    return struct.pack(f"<{len(pcm)}h", *pcm)


def fixture(clips, seed=1):
    """Lead-in, then each clip and a gap, all over room noise: 16-bit PCM bytes."""
    out = [0.0] * (RATE * LEAD_MS // 1000)
    for c in clips:
        out += c + [0.0] * (RATE * GAP_MS // 1000)
    return mix(out, seed)


def sets():
    """name -> (clip count, PCM): the name and a request at two levels, and look-alikes at the louder."""
    out = {}
    with tempfile.TemporaryDirectory() as d:
        names = [synth(v, "Jarvis", d) for v in VOICES]
        asks = [synth(v, "Jarvis, what time is it?", d) for v in VOICES]
        others = [synth(v, t, d) for v in VOICES[:4] for t in NEGATIVE]
    for level, peak in (("soft", 700), ("normal", 2000)):
        out[f"'Jarvis' {level}"] = (10, fixture([at_level(c, peak) for c in names]))
        out[f"'Jarvis, what time is it?' {level}"] = (10, fixture([at_level(c, peak) for c in asks]))
    for i in range(0, len(others), 10):
        out[f"look-alikes {i // 10 + 1} normal"] = (10, fixture([at_level(c, 2000) for c in others[i:i + 10]]))
    return out


def follow_check(client, say=print):
    """Follow-ups (wake_follow.h): right after an answer, words without the name start a turn; quiet, a
    short noise, or words after the window do not. One clip a listen, each opening one window."""
    with tempfile.TemporaryDirectory() as d:
        words = [at_level(synth(v, "And what about tomorrow?", d), 2000) for v in VOICES[:5]]
    rnd = random.Random(2)
    burst = [rnd.gauss(0, 3000) for _ in range(RATE // 10)]            # 100 ms of a cough-like noise
    cases = [("words", w, 0) for w in words] + [("quiet", [], 0), ("a short noise", burst, 0),
                                                ("words 6 s later", words[0], 6000)]
    results = {}
    for name, clip, wait_ms in cases:
        pcm = fixture_once(clip, wait_ms)
        test_id = upload(client, pcm)
        try:
            command(client, test_id, "listen", follow=True)
            heard = wait_listen(client, test_id, len(pcm) // 2 / RATE)
        finally:
            try:
                command(client, test_id, "cancel")
            except (RuntimeError, OSError, TimeoutError):
                pass
        results.setdefault(name, []).append(heard)
        say(f"follow-up, {name}: {'turn' if heard else 'nothing'}")
        sys.stdout.flush()
    return {k: f"{sum(1 for h in v if h)}/{len(v)} started a turn" for k, v in results.items()}


def fixture_once(clip, wait_ms):
    """One clip after wait_ms of room noise, then 1.5 s more: a follow-up's first words."""
    out = [0.0] * (RATE * wait_ms // 1000 + RATE // 5) + list(clip) + [0.0] * (RATE * 3 // 2)
    return mix(out, 3)


def command(client, test_id, action, **fields):
    fmt, data = client.request("voice.test", action=action, id=test_id, **fields)
    if fmt != "json":
        raise RuntimeError("Invalid voice-test response")
    return json.loads(data)


def upload(client, pcm):
    test_id = secrets.randbelow(2**31 - 1) + 1
    command(client, test_id, "begin", samples=len(pcm) // 2)
    for offset in range(0, len(pcm), 672):
        command(client, test_id, "chunk", offset=offset // 2,
                pcm=base64.b64encode(pcm[offset:offset + 672]).decode("ascii"))
    return test_id


def listen(client, test_id, seconds):
    command(client, test_id, "listen")
    return wait_listen(client, test_id, seconds)


def wait_listen(client, test_id, seconds):
    deadline = time.monotonic() + seconds + 20
    while time.monotonic() < deadline:
        r = command(client, test_id, "status")
        if r["state"] in ("held", "done"):
            if r.get("error"):
                raise RuntimeError(r["error"])
            return r["detections"]
        time.sleep(.5)
    raise TimeoutError("listen did not finish")


def run(client, settings=None, say=print):
    """{set: {setting: detections}} and the table, each set uploaded once."""
    settings = settings or list(SETTINGS)
    results = {}
    shown = say

    def say(text):                     # (each line as it comes: badge.py may re-run under a buffered Python)
        shown(text)
        sys.stdout.flush()
    for name, (count, pcm) in sets().items():
        started = time.monotonic()
        test_id = upload(client, pcm)
        say(f"{name}: uploaded {len(pcm) // 2 / RATE:.0f} s in {time.monotonic() - started:.0f} s")
        try:
            for s in settings:
                client.request("wake.tune", **SETTINGS[s])
                heard = listen(client, test_id, len(pcm) // 2 / RATE)
                results.setdefault(name, {})[s] = f"{heard}/{count}"
                say(f"  {s:16} {heard}/{count}")
        finally:
            try:
                command(client, test_id, "cancel")
            except (RuntimeError, OSError, TimeoutError):
                pass
    client.request("wake.tune", **SETTINGS["auto-gain"])          # (the firmware's default)
    return results
