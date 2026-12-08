"""Start the badge's USB owner at login, so a plugged-in badge is online through the Mac.

  .venv-usb/bin/python scripts/usb_login.py install     # a LaunchAgent for this macOS user
  .venv-usb/bin/python scripts/usb_login.py status
  .venv-usb/bin/python scripts/usb_login.py uninstall

The agent runs `scripts/badge_usb.py keep-online`: whenever a badge is plugged in and nothing
serves it, it starts usb_broker.py, which relays Jarvis Cloud (the badge verifies TLS itself) and
queues the Mac tools. The Cloud bridge still takes over when you run it. Nothing runs as root.
"""
import argparse
import os
from pathlib import Path
import plistlib
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LABEL = "os.tiny-device.usb-owner"
AGENT = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"


def plist(python=None, badge=""):
    args = [str(python or ROOT / ".venv-usb/bin/python"), "-m", "scripts.badge_usb", "keep-online"]
    if badge:
        args += ["--badge", badge]
    log = str(ROOT / "logs/usb_login.log")
    return dict(Label=LABEL, ProgramArguments=args, WorkingDirectory=str(ROOT), RunAtLoad=True,
                KeepAlive=True, ProcessType="Background", StandardOutPath=log, StandardErrorPath=log)


def launchctl(*args):
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def install(badge=""):
    python = ROOT / ".venv-usb/bin/python"
    if not python.exists():
        sys.exit("Run 27-usb-badge.command once first: it creates .venv-usb.")
    (ROOT / "logs").mkdir(exist_ok=True)
    AGENT.parent.mkdir(parents=True, exist_ok=True)
    launchctl("bootout", f"gui/{os.getuid()}", str(AGENT))       # (replace an older copy)
    AGENT.write_bytes(plistlib.dumps(plist(python, badge)))
    r = launchctl("bootstrap", f"gui/{os.getuid()}", str(AGENT))
    if r.returncode:
        sys.exit(f"launchctl refused the agent: {r.stderr.strip()}")
    print(f"Installed {AGENT}. The badge's USB owner now starts at login.")


def uninstall():
    launchctl("bootout", f"gui/{os.getuid()}", str(AGENT))
    AGENT.unlink(missing_ok=True)
    print("Removed. Studio and the USB tools still start the owner while they run.")


def status():
    loaded = launchctl("print", f"gui/{os.getuid()}/{LABEL}").returncode == 0
    print(f"{AGENT}: {'installed' if AGENT.exists() else 'not installed'}, {'running' if loaded else 'not loaded'}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["install", "uninstall", "status"])
    p.add_argument("--badge", default="", help="Badge ID suffix when several badges may be plugged in")
    a = p.parse_args()
    install(a.badge) if a.command == "install" else uninstall() if a.command == "uninstall" else status()


if __name__ == "__main__":
    main()
