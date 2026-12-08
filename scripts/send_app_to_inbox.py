"""Send a Lua app to a badge's Inbox over USB. Never rewrites the source file."""
import argparse
import hashlib
import os
from pathlib import Path
import secrets
import signal
import subprocess
import time
from contextlib import contextmanager

import serial
from serial.tools.list_ports import comports
if __package__:
    from .gen_abi import load as load_abi
    from .usb_bridge import Deframer, crc16, frame, is_bridge_command
    from .usb_secure import open_secure
else:
    from gen_abi import load as load_abi
    from usb_bridge import Deframer, crc16, frame, is_bridge_command
    from usb_secure import open_secure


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
def connection(suffix, *, pause_bridge=True):
    port = target(suffix)
    owners = subprocess.run(["lsof", "-t", port], capture_output=True, text=True)
    paused = []
    try:
        for pid in set(owners.stdout.split()):
            proc = subprocess.check_output(["ps","-p",pid,"-o","args="],text=True).strip()
            if not is_bridge_command(proc):
                raise RuntimeError("Close the serial monitor before installing")
            if not pause_bridge:
                raise RuntimeError("Restart the USB bridge to enable shared debugging; it will not be paused")
            os.kill(int(pid), signal.SIGSTOP)
            paused.append(int(pid))
        if target(suffix) != port:
            raise RuntimeError("Badge changed")
        with serial.Serial(port,115200,timeout=0.1,write_timeout=3) as device:
            secure=open_secure(device)
            try:
                yield secure
            finally:
                secure.finish()
    finally:
        for pid in paused:
            try:
                os.kill(pid,signal.SIGCONT)
            except ProcessLookupError:
                pass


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
        until = time.monotonic() + (8 if payload else 20)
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
    p.add_argument("files",type=Path,nargs="+")
    args=p.parse_args()
    with connection(args.badge) as device:
        for path in args.files:
            slot,digest=install(device,path.stem,path.read_bytes())
            print(f"{path.name} verified as app #{slot} ({digest[:12]})")


if __name__ == "__main__":
    main()
