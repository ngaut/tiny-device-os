"""Replay one spoken wake phrase and request through the trusted USB voice debugger."""
import base64
import json
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
import wave

RATE = 16_000
MAX_SECONDS = 20


def read_pcm(path):
    with wave.open(str(path), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) != (1, 2, RATE, "NONE"):
            raise ValueError("Use a mono, 16-bit PCM WAV at 16000 Hz")
        frames = wav.getnframes()
        if not 0 < frames <= MAX_SECONDS * RATE:
            raise ValueError("Voice fixture must contain 1 sample to 20 seconds")
        data = wav.readframes(frames)
        if len(data) != 2 * frames:
            raise ValueError("Truncated voice fixture")
        return data


def fixture(text=None, wav=None, wake=None):
    def silence(ms):
        return bytes(RATE * ms // 1000 * 2)
    if wav:
        audio = read_pcm(wav)
    else:
        if not text or not text.strip():
            raise ValueError("Provide a spoken request or a complete WAV fixture")
        with tempfile.TemporaryDirectory() as directory:
            def synth(label, voice, words):
                aiff = Path(directory) / (label + ".aiff")
                pcm = aiff.with_suffix(".wav")
                subprocess.run(["say", "-v", voice, "-r", "165", "-o", str(aiff), "--", words], check=True)
                subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1",
                                str(aiff), str(pcm)], check=True)
                return read_pcm(pcm)
            phrase = read_pcm(wake) if wake else synth("wake", "Daniel", "Jarvis")
            audio = phrase + silence(450) + synth("request", "Samantha", text)
    # Clear the normal pre-roll and let WakeNet's previous-turn cooldown expire.
    pcm = silence(1800) + audio + silence(1100)
    if len(pcm) > MAX_SECONDS * RATE * 2:
        raise ValueError("Voice fixture plus lead-in and silence exceeds 20 seconds")
    return pcm


def command(client, test_id, action, **fields):
    fmt, data = client.request("voice.test", action=action, id=test_id, **fields)
    if fmt != "json":
        raise RuntimeError("Invalid voice-test response")
    return json.loads(data)


def start(client, pcm):
    test_id = secrets.randbelow(2**31 - 1) + 1
    try:
        # The badge may already own the upload when its acknowledgement is lost.
        command(client, test_id, "begin", samples=len(pcm) // 2)
        for offset in range(0, len(pcm), 672):
            chunk = pcm[offset:offset + 672]
            command(client, test_id, "chunk", offset=offset // 2,
                    pcm=base64.b64encode(chunk).decode("ascii"))
        command(client, test_id, "play")
        return test_id
    except BaseException:
        cancel(client, test_id)
        raise


def cancel(client, test_id):
    try:
        command(client, test_id, "cancel")
    except (RuntimeError, OSError, TimeoutError):
        pass  # USB ownership loss and the device deadline also clean up.


def finish(client, test_id):
    deadline = time.monotonic() + 185
    try:
        while time.monotonic() < deadline:
            result = command(client, test_id, "status")
            if result["state"] == "done":
                if result.get("error"):
                    raise RuntimeError(result["error"])
                if (result["phases"] != 14 or not result["transcript"] or not result["reply_peak"]
                        or not result["reply_samples"] or not result.get("muted_frames")):
                    raise RuntimeError("Incomplete wake, transcription or audible reply PCM: " + str(result))
                return result
            time.sleep(.18)
        raise TimeoutError("Voice verification timed out")
    finally:
        cancel(client, test_id)
