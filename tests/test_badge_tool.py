"""Test the badge flash helpers with the local distribution when present.
Fresh checkouts use a synthetic ESP image. No hardware or flash writes.

    python3 tests/test_badge_tool.py
"""
import hashlib
import struct
import sys
import tempfile
from functools import reduce
from operator import xor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import badge                              # noqa: E402

results = []


def check(name, cond, info=""):
    results.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (f"  [{info}]" if info and not cond else ""))


def test_inputs():
    dist = ROOT / "firmware/ear-voice/dist"
    if dist.exists():
        badge.verify_dist(dist)
        return (dist / "helmet_ear_voice.bin").read_bytes(), badge.read_flash_args(dist / "flash_args")

    # One 80-byte segment containing an ESP app descriptor. Keep this
    # synthetic image in memory so it cannot be mistaken for firmware.
    header = bytearray(24)
    header[0], header[1], header[23] = 0xE9, 1, 1
    segment = struct.pack("<I44x32s", 0xABCD5432, b"helmet_ear_voice")
    image = bytes(header) + struct.pack("<II", 0, len(segment)) + segment
    image += bytes(15) + bytes([reduce(xor, segment, 0xEF)])
    image += hashlib.sha256(image).digest()
    with tempfile.TemporaryDirectory() as directory:
        args = Path(directory) / "flash_args"
        args.write_text("--flash_mode dio\n0x10000 helmet_ear_voice.bin\n")
        return image, badge.read_flash_args(args)


img, (opts, files) = test_inputs()
check("the ear-voice image is valid (checksum and SHA-256)", badge.image_ok(img))
check("one flipped byte makes it invalid", not badge.image_ok(img[:100] + bytes([img[100] ^ 1]) + img[101:]))
check("its app name is helmet_ear_voice (kept: the badge's stored data lives under it)",
      badge.app_name(img[:112]) == "helmet_ear_voice", badge.app_name(img[:112]))
try:
    badge.image_ok(b"\x00" * 64)
    check("something that is not an app image is refused", False)
except ValueError:
    check("something that is not an app image is refused", True)

app_off = next((off for off, f in files if f.endswith("helmet_ear_voice.bin")), None)
check("flash_args names the app image and where it goes", app_off is not None and opts, files)
parts = [{"label": "nvs", "type": "data", "subtype": "nvs", "offset": 0x9000, "size": 0x6000},
         {"label": "factory", "type": "app", "subtype": "factory", "offset": 0x10000, "size": 0x400000}]
check("same layout, factory app where expected: only the app is written",
      badge.plan(parts, parts, False, 0x10000) == "app")
check("another layout, a launcher on the badge, or the app elsewhere: a full flash",
      badge.plan(parts, parts[:1], False, 0x10000) == "full" and badge.plan(parts, parts, True, 0x10000) == "full"
      and badge.plan(parts, parts, False, 0x20000) == "full")

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
