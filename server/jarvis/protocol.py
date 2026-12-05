"""Messages between the badge and Jarvis, from the kernel's interface: abi/kernel.toml (the one list
the badge's C header is made from too; tests/test_abi.py checks both sides against it).

Text frames: JSON with at least {"v": 1, "type": ...}. Binary frames: first byte is the frame kind,
the rest is audio (pcm16: 16 kHz, mono, 16-bit little-endian). Each message type is a constant here
named after it: HELLO = "hello", SCRIPT_STATUS = "script_status" ... (abi/kernel.toml says what each
carries).
"""
import pathlib
import tomllib

ABI_FILE = pathlib.Path(__file__).resolve().parents[2] / "abi" / "kernel.toml"
with open(ABI_FILE, "rb") as _f:
    ABI = tomllib.load(_f)

ABI_VERSION = int(ABI["version"])   # the badge's hello says its own ("abi")
VERSION = 1                         # every text frame's "v"

AUDIO_RATE = int(ABI["wire"]["audio"]["rate"])
FRAME_MS = int(ABI["wire"]["audio"]["frame_ms"])
FRAME_BYTES = AUDIO_RATE * FRAME_MS // 1000 * 2      # 640

WS_PATH = ABI["wire"]["names"]["path"]       # "/badge"
NODE = ABI["wire"]["names"]["node"]          # "badge"

AUDIO_UP = int(ABI["wire"]["binary"]["audio_up"])
AUDIO_DOWN = int(ABI["wire"]["binary"]["audio_down"])

UP = tuple(ABI["wire"]["up"])            # badge -> Jarvis
DOWN = tuple(ABI["wire"]["down"])        # Jarvis -> badge
for _name in UP + DOWN + tuple(ABI["wire"]["udp"]):
    globals()[_name.upper()] = _name
del _name

NAMES = ABI["names"]
PHASES = tuple(NAMES["phases"])
LINKS = tuple(NAMES["links"])
GESTURES = tuple(NAMES["gestures"])                 # the badge's motion gestures
SYSTEM_GESTURES = tuple(NAMES["system_gestures"])   # the wearer's: "home"
MOODS = tuple(NAMES["moods"])

LIMITS = {k: int(v) for k, v in ABI["limits"].items()}
LUA_CALLS = dict(ABI["lua"]["calls"])
LUA_GFX = dict(ABI["lua"]["gfx"])
LUA_SERVICES = dict(ABI["lua"]["services"])        # Lua function -> its script_call op
LUA_EVENTS = dict(ABI["lua"]["events"])
