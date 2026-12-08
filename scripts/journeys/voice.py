"""Exercise the voice pipeline over USB, with optional physical acoustic checks."""

import re
import subprocess
import time
from ..badge_debug import Client
from .. import quiet_voice
from .driver import cloud_route, case, require, unchanged


def start_question(r, asleep):
    require(r.status()["cloud_link"] == 3, "Jarvis must be online for speech")
    if asleep:
        r.until(lambda s: not s["backlight"], "Badge never reached standby", 46)
    if not r.args.acoustic:
        pcm = quiet_voice.fixture("What is two plus three?", wake=r.args.wake_file)
        r.c.logs.clear()
        test_id = quiet_voice.start(r.c, pcm)
        try:
            r.until(lambda s: s["backlight"] and s["voice_phase"] == 1, "No quiet wake detection", 12)
            r.metrics["listening"] = True
            r.until(lambda s: s["voice_phase"] == 2, "No Thinking phase", 16)
        except BaseException:
            quiet_voice.cancel(r.c, test_id)
            raise
        return test_id
    # Local speech synthesis. Do not record microphone audio or save transcripts.
    wake = r.args.wake_file or r.tmp / "wake.wav"
    if not r.args.wake_file:
        source = r.tmp / "wake.aiff"
        subprocess.run(["say", "-v", "Daniel", "-o", str(source), "Jarvis"], check=True)
        subprocess.run(
            ["afconvert", "-f", "WAVE", "-d", "LEI16@16000", str(source), str(wake)], check=True
        )
    speech = r.tmp / "ask.aiff"
    subprocess.run(
        ["say", "-v", "Samantha", "-r", "165", "-o", str(speech), "What is two plus three?"],
        check=True,
    )
    # WakeNet deliberately suppresses detection immediately after a turn.
    time.sleep(1.6)
    require(
        r.status()["voice_phase"] == 0 and r.status()["cloud_link"] == 3, "Voice or link changed"
    )
    r.c.logs.clear()
    r.metrics["playback_gain"] = r.args.gain
    play = ["afplay", "-v", str(r.args.gain)]
    r.metrics["listening"] = False
    subprocess.run([*play, str(wake)], check=True)
    r.until(
        lambda s: s["backlight"] and s["voice_phase"] == 1, "Wake word did not start Listening", 6
    )
    r.metrics["listening"] = True
    subprocess.run([*play, str(speech)], check=True)
    r.until(lambda s: s["voice_phase"] == 2, "No Thinking phase", 9)


@case("interruption", "interrupt")
def interruption(r):
    """Break USB Cloud during Thinking, verify Link lost and Ask again, then time recovery."""
    from ..send_app_to_inbox import connection as maintenance

    with r.connect():
        require(r.status()["link_detail"].startswith("usb:"), "Requires active USB Cloud bridge")
        start_question(r, False)
    start = time.monotonic()
    with maintenance(r.args.badge) as dev:
        r.c = Client(dev)
        r.until(lambda s: s["cloud_link"] != 3 and s["voice_phase"] == 0, "Voice did not cancel", 6)
        r.expect("Link lost", 14, "bg", "danger", band=(0, 40))
    recover_usb(r, start, r.before["link_detail"])
    with r.connect():
        r.metrics["reconnect_s"] = round(time.monotonic() - start, 2)
        require(r.status()["voice_phase"] == 0, "Request replayed or voice stuck")
        r.expect("Ask again", 14, "bg", "danger", band=(0, 40))


@case("voice", "voice")
def voice(r):
    """Wake from standby and verify a new request, speech playback and idle."""
    spoken_turn(r, True)


def spoken_turn(r, asleep):
    route = r.status()["link_detail"]
    r.metrics.update(request_completed=False, via_usb=route.startswith("usb:"))
    test_id = start_question(r, asleep)
    if test_id:
        result = quiet_voice.finish(r.c, test_id)
        lines = r.c.logs.decode(errors="replace")
        playback = re.findall(r"stream reply: (\d+) ms played, (\d+) underruns", lines)
        require(r.status()["link_detail"] == route, "Voice route changed")
        require(re.search(r"\b(five|5)\b|五", result["reply"], re.IGNORECASE),
                "Unexpected answer to the arithmetic question")
        require(lines.count("detected Jarvis") == 1 and len(playback) == 1,
                "Expected one wake and one reply playback")
        r.metrics.update(request_completed=True, quiet=True, reply_samples=result["reply_samples"],
                         reply_peak=result["reply_peak"], muted_frames=result["muted_frames"],
                         played_ms=int(playback[0][0]), underruns=int(playback[0][1]))
        require(r.metrics["underruns"] == 0, "Reply playback underrun")
        return
    end = time.monotonic() + 40
    while time.monotonic() < end:
        lines = r.c.listen(0.3)
        played = re.search(r"stream reply: (\d+) ms played, (\d+) underruns", lines)
        if played and "phase idle" in lines:
            break
    else:
        raise RuntimeError("No reply playback and idle within 40 seconds")
    require(int(played[1]) > 0 and int(played[2]) == 0, "Silent or interrupted playback")
    for key in ("render_ms", "first_audio_ms", "total_ms"):
        m = re.search(key + r"=(\d+)", lines)
        if m:
            r.metrics[key] = int(m[1])
    r.metrics["played_ms"] = int(played[1])
    require(
        "detected Jarvis" in lines and "phase speaking" in lines,
        "Missing acoustic or speech evidence",
    )
    r.until(lambda s: not s["ui_update_busy"], "Speaker still busy after playback")
    require(
        r.status()["link_detail"] == route and r.status()["cloud_link"] == 3, "Voice route changed"
    )
    r.metrics.update(
        detections=lines.count("detected Jarvis"), playbacks=lines.count("stream reply:")
    )
    require(r.metrics["detections"] == r.metrics["playbacks"] == 1, "Duplicate wake or playback")
    r.metrics["request_completed"] = True


def recover_usb(r, start, route):
    # Only reconnect/read operations are retried. Never replay the utterance.
    while time.monotonic() - start < 30:
        time.sleep(0.35)
        try:
            with r.connect():
                s = r.c.status()
        except (RuntimeError, OSError):
            continue
        unchanged(r.before, s)
        if s["cloud_link"] == 3 and s["link_detail"] == route:
            break
    else:
        raise RuntimeError("Jarvis did not recover within 30 seconds")


@case("wifi-handoff", "handoff")
def wifi_handoff(r):
    """Pause USB relay, authenticate and complete a spoken turn over Wi-Fi, then verify USB recovery."""
    from ..send_app_to_inbox import connection as maintenance

    with r.connect():
        s = r.status()
        host = s["wifi"].get("jarvis")
        require(
            host
            and s["wifi"]["status"] == "connected"
            and cloud_route(s) == "usb",
            "Start on USB Cloud with associated Wi-Fi",
        )
    r.metrics.update(wifi_authenticated=False, request_completed=False, usb_restored=False)
    try:
        with maintenance(r.args.badge) as dev:
            r.c = Client(dev)
            r.until(
                lambda v: cloud_route(v) == "wifi" and v["link_detail"] == host,
                "No authenticated direct Cloud session within 30 seconds",
                30,
            )
            r.metrics["wifi_authenticated"] = True
            spoken_turn(r, False)
    finally:
        start = time.monotonic()
        recover_usb(r, start, s["link_detail"])
        r.metrics.update(usb_restored=True, reconnect_s=round(time.monotonic() - start, 2))
