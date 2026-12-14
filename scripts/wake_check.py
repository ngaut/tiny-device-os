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
    "before": dict(gain_q8=256, threshold_milli=0),
    "auto-gain": dict(gain_q8=0, threshold_milli=0),
    "auto-gain 0.58": dict(gain_q8=0, threshold_milli=580),
    "auto-gain 0.55": dict(gain_q8=0, threshold_milli=550),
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


def fixture(clips, seed=1):
    """Lead-in, then each clip and a gap, all over steady noise: 16-bit PCM bytes."""
    rnd = random.Random(seed)
    out = [0.0] * (RATE * LEAD_MS // 1000)
    for c in clips:
        out += c + [0.0] * (RATE * GAP_MS // 1000)
    pcm = [max(-32768, min(32767, int(s + rnd.gauss(0, NOISE_RMS)))) for s in out]
    return struct.pack(f"<{len(pcm)}h", *pcm)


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
