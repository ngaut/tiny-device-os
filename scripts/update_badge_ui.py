"""Install a matched system UI on one badge over USB. No reboot or Wi-Fi."""
import argparse
from pathlib import Path
import time

LIB = Path(__file__).resolve().parents[1] / "badge_scripts/lib"
NAMES = "apps chrome display keyboard settings shell widgets wifi facekit gestures sfx ui".split()
RECOVER = b"JUI1-recover\0"


def package(directory=LIB):
    fields = [b"JUI1"]
    for name in NAMES:
        source = (directory / (name + ".lua")).read_bytes()
        if not source.strip() or len(source) > 65536 or b"\0" in source or source.startswith(b"\x1b"):
            raise ValueError(f"Invalid source for {name}")
        source.decode("utf-8")
        fields.extend((name.encode(), source))
    data = b"\0".join(fields) + b"\0"
    if len(data) > 192 * 1024:
        raise ValueError("System UI exceeds 192 KiB")
    return data


WAIT_SECONDS = 120
REASONS = dict(panel="a panel is open", finger="a finger is on the screen", key="the button is held",
               voice="a voice turn is running", playback="audio is playing", storage="apps are being saved")


def wait_until_idle(device, limit=WAIT_SECONDS, say=print):
    """Wait, instead of failing, while the badge is in a state that refuses a UI swap."""
    if __package__:
        from .badge_debug import Client
    else:
        from badge_debug import Client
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
        from .send_app_to_inbox import transfer
    else:
        from send_app_to_inbox import transfer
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


def main():
    if __package__:
        from .send_app_to_inbox import connection
    else:
        from send_app_to_inbox import connection
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--badge", default='', help="Badge ID or suffix, e.g. A1:B2 (default: the only badge on USB)")
    parser.add_argument("--recover", action="store_true",
                        help="Remove the writable UI and load the built-in UI")
    args = parser.parse_args()
    data = RECOVER if args.recover else package()
    with connection(args.badge) as device:
        digest = install(device, data, WAIT_SECONDS)
    print("Built-in UI restored." if args.recover else f"Installed and verified UI {digest[:12]}.")


if __name__ == "__main__":
    main()
