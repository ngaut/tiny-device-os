"""One command for the badge on USB (macOS): firmware, status, screen, input, logs, UI and apps.

  python3 scripts/badge.py inspect               read-only: chip, flash, partition table, installed app
  python3 scripts/badge.py flash                 Jarvis's firmware (firmware/ear-voice): plan, confirm, back up
  python3 scripts/badge.py status                the badge's status as JSON (apps, link, screen, memory)
  python3 scripts/badge.py screen /tmp/b.png     save the screen; tap X Y, swipe X Y X2 Y2, key double ...
  python3 scripts/badge.py logs --seconds 10     the badge's log
  python3 scripts/badge.py ui-install            install badge_scripts/lib as the system UI
  python3 scripts/badge.py app-send app.lua      send an app to Inbox (--replace: a Kept app in place)
  python3 scripts/badge.py COMMAND --help        each command's options

Commands that return data print JSON on stdout (progress goes to stderr). inspect and flash need
esptool (.venv-flash, made by 7-badge-inspect.command), the others pyserial (.venv-usb, made by
27-usb-badge.command, or .venv-flash): run from another Python, this re-runs itself under that venv.
The older tools (badge_debug.py, update_badge_ui.py, send_app_to_inbox.py) still work as before.

Flashing writes nothing without a typed confirmation. A badge running the multi-app launcher needs a
second, explicit confirmation, because writing a full firmware replaces the launcher and its
partition table (the apps it installed stop being reachable; their data partition is untouched).
Backups are private (they can hold Wi-Fi credentials): logs/backups/, never commit them.
"""
import argparse
import contextlib
import datetime
import glob
import hashlib
import importlib
import importlib.util
import json
import os
import re
import struct
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIRMWARE = "ear-voice"           # firmware/<this>/dist
BACKUPS = os.path.join(ROOT, "logs", "backups")
CHIP = "esp32s3"
BAUD = "921600"
FLASH_BYTES = 32 * 1024 * 1024

TYPES = {0: "app", 1: "data"}
APP_SUB = {0x00: "factory", 0x20: "test", **{0x10 + i: f"ota_{i}" for i in range(16)}}
DATA_SUB = {0x00: "ota", 0x01: "phy", 0x02: "nvs", 0x03: "coredump", 0x04: "nvs_keys", 0x06: "undefined",
            0x81: "fat", 0x82: "spiffs", 0x83: "littlefs"}


# ---------------------------------------------------------------- pure helpers (tested in the cloud)
def image_layout(data):
    """An ESP-IDF app image: (offset of its checksum byte, whether a SHA-256 follows it, [(offset, length)]
    of the segments' data). Header 24 bytes; each segment an 8-byte header and its data; then padding
    so the checksum is the last byte of a 16-byte block."""
    if len(data) < 24 or data[0] != 0xE9:
        raise ValueError("not an ESP-IDF app image")
    n, pos, segs = data[1], 24, []
    for _ in range(n):
        _, length = struct.unpack("<II", data[pos:pos + 8])
        segs.append((pos + 8, length))
        pos += 8 + length
    chk = pos + (15 - pos % 16)
    return chk, bool(data[23]), segs


def image_ok(data):
    """True when the image's checksum (and its SHA-256, if appended) are right."""
    chk, hashed, segs = image_layout(data)
    x = 0xEF
    for off, length in segs:
        for b in data[off:off + length]:
            x ^= b
    if data[chk] != x:
        return False
    return not hashed or hashlib.sha256(data[:chk + 1]).digest() == data[chk + 1:chk + 33]


def parse_partitions(raw):
    """ESP-IDF partition table: 32-byte entries, magic bytes AA 50, ends at 0xFFFF or the MD5 entry (0xEBEB)."""
    out = []
    for i in range(0, len(raw) - 31, 32):
        if raw[i:i + 2] != b"\xaa\x50":
            break
        typ, sub, off, size, label, flags = struct.unpack("<BBII16sI", raw[i + 2:i + 32])
        out.append({"label": label.split(b"\0")[0].decode("ascii", "replace"),
                    "type": TYPES.get(typ, hex(typ)),
                    "subtype": (APP_SUB if typ == 0 else DATA_SUB).get(sub, hex(sub)),
                    "offset": off, "size": size})
    return out


def app_name(header):
    """Project name of an ESP-IDF app image (esp_app_desc_t starts at byte 32, name at +48)."""
    if len(header) < 112 or header[0] != 0xE9:
        return None
    if struct.unpack("<I", header[32:36])[0] != 0xABCD5432:     # esp_app_desc magic
        return None
    return header[80:112].split(b"\0")[0].decode("ascii", "replace")


def is_launcher(parts, factory_name):
    labels = {p["label"] for p in parts}
    otas = {p["subtype"] for p in parts if p["type"] == "app" and p["subtype"].startswith("ota_")}
    return factory_name == "SDGOODS_LAUNCHER" or "pt_guard" in labels or len(otas) >= 16


def read_flash_args(path):
    """IDF's flash_args file -> (options, [(offset, file)])."""
    lines = open(path).read().split("\n")
    opts = lines[0].split()
    files = []
    for line in lines[1:]:
        if line.strip():
            off, name = line.split()
            files.append((int(off, 16), os.path.join(os.path.dirname(path), name)))
    return opts, files


def plan(parts_dev, parts_new, launcher, app_off):
    """'app' when the layout matches and the app slot is where we expect, else 'full'."""
    same = [(p["label"], p["type"], p["subtype"], p["offset"], p["size"]) for p in parts_dev] == \
           [(p["label"], p["type"], p["subtype"], p["offset"], p["size"]) for p in parts_new]
    factory = [p for p in parts_dev if p["type"] == "app" and p["subtype"] == "factory"]
    if same and not launcher and factory and factory[0]["offset"] == app_off:
        return "app"
    return "full"


# ---------------------------------------------------------------- device access
def esptool(port, *args, capture=False):
    cmd = [sys.executable, "-m", "esptool", "--chip", CHIP, "-p", port, "-b", BAUD,
           "--before", "default_reset", "--after", "hard_reset", *args]
    print("$ esptool " + " ".join(cmd[3:]))
    if capture:
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            print(r.stdout[-2000:], r.stderr[-2000:])
            sys.exit("esptool failed; is the badge plugged in with a data cable, and nothing else using the port?")
        return r.stdout
    if subprocess.run(cmd).returncode:
        sys.exit("esptool failed. The badge may be in an unknown state: do not retry blindly, check the log above.")
    return ""


def pick_port(given):
    if given:
        return given
    ports = sorted(glob.glob("/dev/cu.usbmodem*") + glob.glob("/dev/cu.usbserial*") + glob.glob("/dev/cu.wchusbserial*"))
    if not ports:
        sys.exit("No badge found. Plug it in with a USB data cable (some cables only charge) and try again.")
    if len(ports) == 1:
        return ports[0]
    for i, p in enumerate(ports, 1):
        print(f"  {i}. {p}")
    choice = input("Which port is the badge? ").strip()
    if not choice.isdigit() or not 1 <= int(choice) <= len(ports):
        sys.exit("No port chosen.")
    return ports[int(choice) - 1]


def read(port, off, size):
    with tempfile.NamedTemporaryFile(delete=False) as f:
        path = f.name
    esptool(port, "read_flash", hex(off), hex(size), path, capture=True)
    data = open(path, "rb").read()
    os.unlink(path)
    return data


def inspect(port):
    info = esptool(port, "flash_id", capture=True)
    mac = (re.search(r"MAC:\s*([0-9a-f:]{17})", info) or [None, "unknown"])[1]
    chip = (re.search(r"Chip is ([^\n]+)", info) or [None, "unknown"])[1]
    size = (re.search(r"Detected flash size:\s*(\S+)", info) or [None, "unknown"])[1]
    parts = parse_partitions(read(port, 0x8000, 0xC00))
    factory = next((p for p in parts if p["type"] == "app" and p["subtype"] == "factory"), None)
    name = app_name(read(port, factory["offset"], 0x100)) if factory else None
    launcher = is_launcher(parts, name)
    print(f"\nChip: {chip}\nMAC: {mac}\nFlash: {size}")
    print("Partitions:")
    for p in parts:
        print(f"  {p['label']:<12} {p['type']:<5} {p['subtype']:<10} 0x{p['offset']:07x}  {p['size'] // 1024} KiB")
    print(f"Factory app: {name or 'none / unreadable'}")
    if launcher:
        n = len([p for p in parts if p['type'] == 'app' and p['subtype'].startswith('ota_')])
        print(f"This badge runs the multi-app launcher ({n} app slots in the table).")
    return {"mac": mac, "chip": chip, "size": size, "parts": parts, "app": name, "launcher": launcher}


def backup(port, dev):
    os.makedirs(BACKUPS, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(BACKUPS, f"badge-{dev['mac'].replace(':', '')}-{stamp}.bin")
    print(f"\nBacking up the whole flash (32 MiB, a few minutes) to {path}")
    esptool(port, "read_flash", "0", hex(FLASH_BYTES), path)
    digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
    with open(path + ".txt", "w") as f:
        f.write(f"mac {dev['mac']}\nchip {dev['chip']}\nflash {dev['size']}\napp {dev['app']}\n"
                f"date {stamp}\nsha256 {digest}\n")
    print(f"Backup sha256 {digest}")


def verify_dist(dist):
    """The files to write must be the ones built: compare them with dist/SHA256SUMS."""
    sums = os.path.join(dist, "SHA256SUMS")
    if not os.path.exists(sums):
        sys.exit(f"Missing {sums}: cannot check the firmware files. Nothing written.")
    for line in open(sums):
        parts = line.split()
        if len(parts) != 2:
            continue
        want, name = parts
        path = os.path.join(dist, name.lstrip("*"))
        if not os.path.exists(path) or hashlib.sha256(open(path, "rb").read()).hexdigest() != want:
            sys.exit(f"{name} does not match SHA256SUMS (changed or damaged). Nothing written.")


def flash(port, skip_backup):
    os.umask(0o077)
    firmware = FIRMWARE
    dist = os.path.join(ROOT, "firmware", firmware, "dist")
    args = os.path.join(dist, "flash_args")
    if not os.path.exists(args):
        sys.exit(f"Missing {args}: firmware/{firmware} has not been built into dist/.")
    opts, files = read_flash_args(args)
    verify_dist(dist)
    app_name = "helmet_" + firmware.replace("-", "_")
    app_off = next(off for off, f in files if os.path.basename(f) == app_name + ".bin")
    new_parts = parse_partitions(open(next(f for off, f in files if off == 0x8000), "rb").read())

    dev = inspect(port)
    if "esp32-s3" not in dev["chip"].lower() or dev["size"] not in ("32MB", "unknown"):
        sys.exit(f"This does not look like the Sugarat badge (chip {dev['chip']}, flash {dev['size']}). Stopping.")
    how = plan(dev["parts"], new_parts, dev["launcher"], app_off)
    if how == "app":
        writes = [(off, f) for off, f in files if off == app_off]
        print(f"\nPlan: write only the app at 0x{app_off:x} (the partition layout already matches).")
    else:
        writes = files
        print("\nPlan: write the full firmware: bootloader, partition table, app, boot selection.")
        print("  The partition table changes, so the current app" + (" and the launcher" if dev["launcher"] else "")
              + " will be replaced. The app data partition is not written.")
    for off, f in writes:
        print(f"  0x{off:07x}  {os.path.relpath(f, ROOT)}  ({os.path.getsize(f)} bytes)")
    if dev["launcher"]:
        print("\nThis badge runs the multi-app launcher. Writing this firmware REPLACES the launcher;"
              "\nthe apps it installed will no longer start until the launcher is reinstalled.")
        if input('Type "replace launcher" to accept that: ').strip().lower() != "replace launcher":
            sys.exit("Nothing written.")
    print("This flash trusts the current Mac account for USB debugging and updates.")
    if input("Type \"yes\" to enroll this Mac and write: ").strip().lower() != "yes":
        sys.exit("Nothing written.")
    if not skip_backup:
        backup(port, dev)
    if __package__:
        from .usb_identity import keychain, personalize
    else:
        from usb_identity import keychain, personalize
    with tempfile.TemporaryDirectory() as private:
        flat=[]
        for off,f in writes:
            if off==app_off:
                source=open(f,"rb").read()
                image=personalize(source,keychain(dev["mac"],create=True))
                f=os.path.join(private,"app.bin")
                with open(f,"wb") as out:
                    out.write(image)
            flat.extend((hex(off),f))
        esptool(port, "write_flash", *opts, *flat)
    print("\nWritten and verified; the badge restarted.")


@contextlib.contextmanager
def port_released(port):
    """esptool needs the port itself: the on-demand USB owner lets go until this ends."""
    if __package__:
        from .usb_debug_transport import DebugConnection
    else:
        from usb_debug_transport import DebugConnection
    try:
        owner = DebugConnection(port)
    except OSError:
        yield                       # nothing owns it
        return
    try:
        owner.control(b"hold")
    except (OSError, RuntimeError):
        owner.close()
        sys.exit("The USB bridge is using the badge. Close it (27-usb-badge) before flashing. Nothing written.")
    try:
        yield
    finally:
        owner.close()               # the owner reconnects when the badge is back


# ---------------------------------------------------------------- the command line
def _module(name):
    """A sibling script's module, whether this runs as scripts/badge.py or python -m scripts.badge."""
    return importlib.import_module(f"{__package__}.{name}" if __package__ else name)


# The Python each command needs: esptool lives in .venv-flash (7-badge-inspect.command makes it),
# pyserial in .venv-usb (27-usb-badge.command) and in .venv-flash.
VENVS = {"esptool": (".venv-flash",), "serial": (".venv-usb", ".venv-flash")}
MADE_BY = {".venv-flash": "7-badge-inspect.command", ".venv-usb": "27-usb-badge.command"}


def need(module, command):
    """Run on: this Python if it has the module, else re-run this command under the venv that has it."""
    if importlib.util.find_spec(module) is not None:
        return
    if not os.environ.get("BADGE_VENV"):                # (once: no loop if the venv lacks it too)
        for venv in VENVS[module]:
            python = os.path.join(ROOT, venv, "bin", "python")
            if os.path.exists(python):
                os.environ["BADGE_VENV"] = venv
                os.execv(python, [python, os.path.abspath(__file__), *sys.argv[1:]])
    venv = VENVS[module][0]
    sys.exit(f"`badge.py {command}` needs {module}: open {MADE_BY[venv]} once (it makes {venv}), "
             f"or run it as {venv}/bin/python scripts/badge.py {command}")


def parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", help="inspect/flash: the serial port (default: the only badge)")
    ap.add_argument("--skip-backup", action="store_true", help="flash: do not save a full flash backup first")
    ap.add_argument("--badge", default="", help="USB commands: badge ID or suffix, e.g. A1:B2 (default: the only badge)")
    sub = ap.add_subparsers(dest="command", required=True, metavar="command")
    port = argparse.ArgumentParser(add_help=False)
    port.add_argument("--port", default=argparse.SUPPRESS, help="the serial port (default: the only badge)")
    badge = argparse.ArgumentParser(add_help=False)
    badge.add_argument("--badge", default=argparse.SUPPRESS,
                       help="badge ID or suffix, e.g. A1:B2 (default: the only badge on USB)")

    p = sub.add_parser("inspect", parents=[port], help="Read-only: chip, flash, partition table, installed app (.venv-flash)")
    p.add_argument("--json", action="store_true", help="print the result as JSON (the progress goes to stderr)")
    p = sub.add_parser("flash", parents=[port], help="Write Jarvis's firmware: shows the plan, asks, backs up first (.venv-flash)")
    p.add_argument("--skip-backup", action="store_true", default=argparse.SUPPRESS,
                   help="do not save a full flash backup first")
    _module("badge_debug").add_commands(sub, parents=[badge])
    p = sub.add_parser("ui-install", parents=[badge],
                       help="Install badge_scripts/lib as the badge's system UI (update_badge_ui.py)")
    _module("update_badge_ui").add_arguments(p)
    p = sub.add_parser("app-send", parents=[badge], help="Send Lua apps to the badge's Inbox, or --replace "
                       "a Kept app in its slot (send_app_to_inbox.py)")
    _module("send_app_to_inbox").add_arguments(p)
    sub.add_parser("keep-online", parents=[badge],
                   help="Keep a USB owner running for the plugged-in badge, relaying Jarvis Cloud (badge_usb.py)")
    return ap


def run(args, ap):
    """One parsed command; returns its result as data (None: it printed its own output)."""
    if args.command in ("inspect", "flash"):
        need("esptool", args.command)
        port = pick_port(args.port)
        with port_released(port):
            if args.command == "flash":
                flash(port, args.skip_backup)
                return None
            if not args.json:
                inspect(port)
                return None
            with contextlib.redirect_stdout(sys.stderr):
                return inspect(port)
    need("serial", args.command)
    usb = _module("badge_usb")
    if args.command == "keep-online":
        try:
            usb.keep_online(args.badge)
        except KeyboardInterrupt:
            pass
        return None
    if args.command == "ui-install":
        digest = _module("update_badge_ui").update(args.badge, args.recover)
        return {"recovered": True} if args.recover else {"installed": True, "sha256": digest}
    if args.command == "app-send":
        inbox = _module("send_app_to_inbox")
        inbox.check(args, ap.error)
        with usb.connection(args.badge) as device:
            return inbox.send(device, args, say=lambda _: None)
    tools = _module("badge_debug")
    tools.check(args, ap.error)
    with usb.connection(args.badge) as device:
        return tools.run(args, usb.Client(device), say=lambda _: None, note=print)


def main(argv=None):
    ap = parser()
    args = ap.parse_args(argv)
    out = sys.stdout
    # Progress goes to stderr, so stdout holds only the result: JSON, or the text of `logs`.
    with contextlib.redirect_stdout(sys.stderr) if args.command not in ("inspect", "flash") else contextlib.nullcontext():
        result = run(args, ap)
    if isinstance(result, str):
        print(result, file=out)
    elif result is not None:
        print(json.dumps(result, indent=2, ensure_ascii=False), file=out)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, TimeoutError) as error:
        raise SystemExit(str(error))
