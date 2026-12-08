"""Send a Lua app to a badge's Inbox over USB, or replace a Kept app in place.

--replace overwrites the Kept app with the file's name (or --slot N) in its own
slot: same number, title, folder and name, relaunched if it was running. Only
this Mac's owner USB channel can do that; network apps still arrive in Inbox.
Never rewrites the source file."""
import argparse
import hashlib
from pathlib import Path
import secrets
import time
from contextlib import contextmanager

from serial.tools.list_ports import comports
if __package__:
    from .gen_abi import load as load_abi
    from .usb_bridge import Deframer, crc16, frame
    from .usb_debug_transport import open_channel
else:
    from gen_abi import load as load_abi
    from usb_bridge import Deframer, crc16, frame
    from usb_debug_transport import open_channel


class BadgeAbsent(ValueError):
    """No matching badge on USB right now (unplugged or re-enumerating)."""


ESPRESSIF = 0x303A


def only_badge():
    """The suffix of the one badge on USB, for tools run without --badge."""
    found = {(p.serial_number or "").replace(":", "").lower() for p in comports()
             if p.vid == ESPRESSIF and len((p.serial_number or "").replace(":", "")) == 12}
    if not found:
        raise BadgeAbsent("Connect a badge over USB")
    if len(found) != 1:
        raise ValueError("Several badges are connected. Choose one with --badge (its last four hex digits)")
    return found.pop()


def target(suffix):
    suffix = (suffix or "").replace(":", "").lower() or only_badge()
    if len(suffix) < 4 or any(c not in "0123456789abcdef" for c in suffix):
        raise ValueError("Specify at least the last four hex digits of the badge ID")
    ports = [p.device for p in comports() if
             (p.serial_number or "").replace(":", "").lower().endswith(suffix)]
    if not ports:
        raise BadgeAbsent("Connect exactly one matching badge")
    if len(ports) != 1:
        raise ValueError("Connect exactly one matching badge")
    return ports[0]


@contextmanager
def connection(suffix, wait=15):
    """The badge through the one process that owns its USB reader. Transfers wait their turn."""
    device = open_channel(target(suffix), wait)
    try:
        yield device
    finally:
        device.close()


def install(device, title, code):
    limit = load_abi()["limits"]["script_code"]
    if not 1 <= len(code) <= limit or b"\0" in code:
        raise ValueError(f"Expected 1–{limit} bytes of Lua source")
    code.decode("utf-8")
    title = title.encode("utf-8")[:80].decode("utf-8",errors="ignore").encode("utf-8")
    slot, digest = transfer(device, b"L", b"R", title, code)
    if not 1 <= slot <= 64:
        raise RuntimeError("Badge refused the import. Check storage or wait for pending changes.")
    return slot, digest


REPLACE_REFUSED = {
    255: "Badge refused the new version: it did not start (or compile), or storage failed. The old version is unchanged.",
    254: "The badge app directory is busy. Finish the action on the badge and retry.",
    253: "That app is no longer in Kept.",
    252: "This exact version is already on the badge in Inbox or Trash. Remove it there first.",
}


def kept_app(apps, name, slot=None):
    """The one Kept USB app to replace: by slot, else by its title or badge name."""
    kept = [a for a in apps if a.get("state") == 1 and len(a.get("id") or "") == 64]
    if slot is not None:
        found = [a for a in kept if a.get("slot") == slot]
        if not found:
            raise ValueError(f"App #{slot} is not a Kept app sent over USB")
        return found[0]
    found = [a for a in kept if name in ((a.get("title") or [None])[0], a.get("name"))]
    if len(found) != 1:
        names = ", ".join(f"#{a['slot']} {a.get('name') or (a.get('title') or ['?'])[0]}" for a in kept)
        why = "Several Kept apps are" if found else "No Kept app is"
        raise ValueError(f"{why} called {name!r}. Choose one with --slot. Kept: {names or 'none'}")
    return found[0]


def replace(device, app, code, wait=30):
    limit = load_abi()["limits"]["script_code"]
    if not 1 <= len(code) <= limit or b"\0" in code:
        raise ValueError(f"Expected 1–{limit} bytes of Lua source")
    code.decode("utf-8")
    old = app["id"].encode()
    deadline = time.monotonic() + wait
    while True:
        status, digest = transfer(device, b"W", b"R", old, code)
        if status != 254 or time.monotonic() > deadline:   # 254: the app directory was busy; nothing changed
            break
        time.sleep(1)
    if status in REPLACE_REFUSED:
        raise RuntimeError(REPLACE_REFUSED[status])
    if status != app["slot"]:
        raise RuntimeError(f"Badge answered app #{status}, expected #{app['slot']}")
    return status, digest


def transfer(device, kind, ack, title, code, log=lambda _: None):
    digest = hashlib.sha256(code).hexdigest()
    packets = [digest.encode()+title]
    packets.extend(code[i:i+1024] for i in range(0,len(code),1024))
    packets.append(b"")
    cid = secrets.randbelow(255)+1
    replies = {}

    def accept(data):
        if (len(data)==7 and data[:3]==b"J"+ack+bytes([cid]) and
                crc16(data[:-2]) == int.from_bytes(data[-2:],"big")):
            replies[data[3]] = data[4]

    decoder = Deframer(accept,log)
    for seq,payload in enumerate(packets):
        device.write(frame(kind,cid,payload,seq))
        # The first frame may wait behind other tools' requests; the last for the badge's checks.
        until = time.monotonic() + (45 if not seq else 8 if payload else 25)
        while seq not in replies:
            if time.monotonic()>until:
                raise TimeoutError("No badge acknowledgement. Retrying the whole file is safe.")
            decoder.feed(device.read(device.in_waiting or 1))
        status = replies.pop(seq)
        if payload and status != 0:
            raise RuntimeError("Badge refused the import. Check storage or wait for pending changes.")
    return status, digest


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--badge",default="",help="Badge ID or suffix, e.g. A1:B2 (default: the only badge on USB)")
    p.add_argument("--replace",action="store_true",help="Overwrite the Kept app with the file's name in place")
    p.add_argument("--slot",type=int,help="With --replace: the Kept app's number")
    p.add_argument("files",type=Path,nargs="+")
    args=p.parse_args()
    if args.slot is not None and not args.replace:
        p.error("--slot needs --replace")
    if args.replace and len(args.files) != 1:
        p.error("--replace takes one file")
    with connection(args.badge) as device:
        if args.replace:
            if __package__:
                from .badge_debug import Client
            else:
                from badge_debug import Client
            path = args.files[0]
            app = kept_app(Client(device).status().get("apps", []), path.stem, args.slot)
            slot, digest = replace(device, app, path.read_bytes())
            print(f"{path.name} replaced Kept app #{slot} ({digest[:12]})")
            return
        for path in args.files:
            slot,digest=install(device,path.stem,path.read_bytes())
            print(f"{path.name} verified as app #{slot} ({digest[:12]})")


if __name__ == "__main__":
    main()
