"""Send a Lua app to a badge's Inbox over USB, or replace a Kept app in place.

--replace overwrites the Kept app with the file's name (or --slot N) in its own
slot: same number, title, folder and name, relaunched if it was running. Only
this Mac's owner USB channel can do that; network apps still arrive in Inbox.
Never rewrites the source file."""
import argparse
from pathlib import Path
import time

if __package__:
    from .gen_abi import load as load_abi
else:
    from gen_abi import load as load_abi

# Re-exported from badge_usb, which needs pyserial: imported on first use, so that scripts/badge.py
# can show this command's --help in any Python.
USB_NAMES = ("BadgeAbsent", "Client", "connection", "target", "transfer")


def usb():
    """The badge_usb module (pyserial)."""
    if __package__:
        from . import badge_usb
    else:
        import badge_usb
    return badge_usb


def __getattr__(name):
    if name in USB_NAMES:
        return getattr(usb(), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def install(device, title, code):
    limit = load_abi()["limits"]["script_code"]
    if not 1 <= len(code) <= limit or b"\0" in code:
        raise ValueError(f"Expected 1–{limit} bytes of Lua source")
    code.decode("utf-8")
    title = title.encode("utf-8")[:80].decode("utf-8",errors="ignore").encode("utf-8")
    slot, digest = usb().transfer(device, b"L", b"R", title, code)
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
    kept = [a for a in apps if a.get("folder") == 1 and len(a.get("id") or "") == 64]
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
        status, digest = usb().transfer(device, b"W", b"R", old, code)
        if status != 254 or time.monotonic() > deadline:   # 254: the app directory was busy; nothing changed
            break
        time.sleep(1)
    if status in REPLACE_REFUSED:
        raise RuntimeError(REPLACE_REFUSED[status])
    if status != app["slot"]:
        raise RuntimeError(f"Badge answered app #{status}, expected #{app['slot']}")
    return status, digest


def add_arguments(p):
    p.add_argument("--replace", action="store_true", help="Overwrite the Kept app with the file's name in place")
    p.add_argument("--slot", type=int, help="With --replace: the Kept app's number")
    p.add_argument("files", type=Path, nargs="+")


def check(args, error):
    """Refuse bad arguments before connecting (error: argparse's parser.error)."""
    if args.slot is not None and not args.replace:
        error("--slot needs --replace")
    if args.replace and len(args.files) != 1:
        error("--replace takes one file")


def send(device, args, say=print):
    """Send each file (or replace one Kept app); returns [{file, slot, sha256, replaced}]."""
    if args.replace:
        path = args.files[0]
        app = kept_app(usb().Client(device).status().get("apps", []), path.stem, args.slot)
        slot, digest = replace(device, app, path.read_bytes())
        say(f"{path.name} replaced Kept app #{slot} ({digest[:12]})")
        return [dict(file=str(path), slot=slot, sha256=digest, replaced=True)]
    sent = []
    for path in args.files:
        slot, digest = install(device, path.stem, path.read_bytes())
        say(f"{path.name} verified as app #{slot} ({digest[:12]})")
        sent.append(dict(file=str(path), slot=slot, sha256=digest, replaced=False))
    return sent


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--badge",default="",help="Badge ID or suffix, e.g. A1:B2 (default: the only badge on USB)")
    add_arguments(p)
    args=p.parse_args()
    check(args, p.error)
    with usb().connection(args.badge) as device:
        send(device, args)


if __name__ == "__main__":
    main()
