"""Install a matched system UI on one badge over USB. No reboot or Wi-Fi."""
import argparse
import sys
import tomllib
from pathlib import Path
import time

LIB = Path(__file__).resolve().parents[1] / "badge_scripts/lib"
sys.path.insert(0, str(LIB.parents[1] / "server"))
from jarvis.lua_source import compact  # noqa: E402

ABI = tomllib.loads((LIB.parents[1] / "abi/kernel.toml").read_text())
NAMES = ABI["names"]["system_ui"]                # in package order
FILE_BYTES, UI_BYTES = ABI["limits"]["file_bytes"], ABI["limits"]["ui_bytes"]
RECOVER = b"JUI1-recover\0"


def package(directory=LIB):
    """The release: each library compacted as Jarvis would sync it (comments and indentation gone,
    line for line, so an error's line still points at the source)."""
    fields = [b"JUI1"]
    for name in NAMES:
        source = compact((directory / (name + ".lua")).read_bytes())
        if not source.strip() or len(source) > FILE_BYTES or b"\0" in source or source.startswith(b"\x1b"):
            raise ValueError(f"Invalid source for {name}")
        source.decode("utf-8")
        fields.extend((name.encode(), source))
    data = b"\0".join(fields) + b"\0"
    if len(data) > UI_BYTES:
        raise ValueError(f"System UI is {len(data)} bytes, over {UI_BYTES}")
    return data


WAIT_SECONDS = 120
REASONS = dict(panel="a panel is open", finger="a finger is on the screen", key="the button is held",
               voice="a voice turn is running", playback="audio is playing", storage="apps are being saved")


def wait_until_idle(device, limit=WAIT_SECONDS, say=print):
    """Wait, instead of failing, while the badge is in a state that refuses a UI swap."""
    if __package__:
        from .badge_usb import Client
    else:
        from badge_usb import Client
    client, told, deadline = Client(device), None, time.monotonic() + limit
    while True:
        busy = client.status().get("ui_update_busy") or []
        if not busy:
            return
        if time.monotonic() > deadline:
            raise RuntimeError("The badge stayed busy: " + ", ".join(REASONS.get(b, b) for b in busy) + ".")
        if busy != told:
            say("Waiting: " + ", ".join(REASONS.get(b, b) for b in busy) + " on the badge.")
            told = busy
        time.sleep(1)


def install(device, data, wait=0):
    if __package__:
        from .badge_usb import transfer
    else:
        from badge_usb import transfer
    deadline = time.monotonic() + wait
    while True:
        if wait:
            wait_until_idle(device, max(1, deadline - time.monotonic()))
        messages = bytearray()
        status, digest = transfer(device, b"U", b"V", b"JUI1", data, messages.extend)
        # 252 refused the package before changing anything: wait for the panel or button again.
        if status != 252 or not wait or time.monotonic() > deadline:
            break
    for line in messages.decode(errors="replace").splitlines():
        if "system UI:" in line or "the shell does not run" in line:
            print(line)
    if status != (2 if data == RECOVER else 1):
        raise RuntimeError({
            252: "Close the badge panels and release the button before updating.",
            253: "Shell startup failed. Check the Lua code.",
            254: "Could not save the UI. Check badge storage.",
        }.get(status, "Badge refused this package. Check version, size and checksum."))
    return digest


def add_arguments(parser):
    parser.add_argument("--recover", action="store_true",
                        help="Remove the writable UI and load the built-in UI")


def update(badge, recover=False):
    """Install badge_scripts/lib as one release (or recover the built-in UI); returns its SHA-256."""
    if __package__:
        from .badge_usb import connection
    else:
        from badge_usb import connection
    data = RECOVER if recover else package()
    with connection(badge) as device:
        return install(device, data, WAIT_SECONDS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--badge", default='', help="Badge ID or suffix, e.g. A1:B2 (default: the only badge on USB)")
    add_arguments(parser)
    args = parser.parse_args()
    digest = update(args.badge, args.recover)
    print("Built-in UI restored." if args.recover else f"Installed and verified UI {digest[:12]}.")


if __name__ == "__main__":
    main()
