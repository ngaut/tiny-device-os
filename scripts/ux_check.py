"""Measure the app on a badge's screen against the UX budgets (badge_scripts/UX.md), over USB.

  .venv-usb/bin/python scripts/ux_check.py [--badge B9F4] [--soak SECONDS]

The badge's check judged the app when Jarvis installed it, from instruction counts and made-up events.
This measures it on the real screen: it taps each of its controls, twice round, and reports for each
tap the handler's time and instructions, the scene's repaint and present time, the pixels repainted
and whether the screen changed: a tap's handler and present within 100 ms and 1.5 M instructions
(ux-slow), and a control whose taps never change the screen (ux-dead). --soak then leaves the app
running and reads the script task's share of a core from the badge's 30 s CPU reports (25% at most
for a screen that updates by itself). Exits 1 when a budget is broken. No model, no Jarvis needed.
"""
import argparse
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from badge_usb import Client, connection  # noqa: E402

TAP_MS = 100            # a tap's handler and its present
TAP_STEPS = 1_500_000   # Lua instructions in one event (the check's ux-slow)
CPU_PERCENT = 25        # the script task, while an app runs by itself
LOG = Path(__file__).resolve().parents[1] / "logs" / "badge_usb.log"


def screen(client):
    return client.request("screen")[1]


def check(client, rounds=2):
    """[(control, ms, instructions, present_ms, pixels, changed)] for each tap, and the controls never
    changed. A control is the app's hit target (its number in the hit map); 0 is an area without one."""
    boxes = {b[4]: b for b in client.hit_map().get("boxes") or [] if b[4]}
    taps, live = [], {}
    for _ in range(rounds):
        for cid, b in boxes.items():
            before = screen(client)
            x, y = (b[0] + b[2]) // 2, (b[1] + b[3]) // 2
            client.gesture(x, y, x, y, 120)
            time.sleep(0.6)
            call = client.status().get("app_last_call") or {}
            changed = screen(client) != before
            live[cid] = live.get(cid, False) or changed
            taps.append((cid, call.get("ms", 0), call.get("instructions", 0), call.get("present_ms", 0),
                         call.get("pixels", 0), changed))
    return taps, [c for c, ok in live.items() if not ok]


def soak(seconds):
    """The script task's share of a core in the badge's CPU reports logged during the next `seconds`."""
    start = LOG.stat().st_size if LOG.exists() else 0
    time.sleep(seconds)
    with LOG.open("rb") as f:
        f.seek(start)
        text = f.read().decode(errors="replace")
    return [int(m) for m in re.findall(r"kernel: cpu: .*?\bscript (\d+)%", text)]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--badge", default=None)
    ap.add_argument("--soak", type=int, default=0, help="seconds to leave the app running (60 gives two reports)")
    ap.add_argument("--no-taps", action="store_true", help="only --soak: leave the app as it is (a running timer)")
    a = ap.parse_args()
    broken = []
    with connection(a.badge) as device:
        client = Client(device)
        status = client.status()
        print(f"app in slot {status.get('active_slot')}, running: {status.get('app_running')}")
        if not status.get("app_running") or status.get("panel"):
            sys.exit("Open the app first: no app runs, or a panel covers it (tap Resume).")
        taps, dead = ([], []) if a.no_taps else check(client)
    if taps:
        print(f"{'control':<10}{'handler ms':>11}{'instructions':>13}{'present ms':>11}{'pixels':>9}  changed")
    for cid, ms, steps, pms, px, changed in taps:
        slow = ms + pms > TAP_MS or steps > TAP_STEPS
        print(f"{str(cid):<10}{ms:>11.1f}{steps:>13}{pms:>11.1f}{px:>9}  {'yes' if changed else 'no'}"
              f"{'   ux-slow' if slow else ''}")
        if ms + pms > TAP_MS:
            broken.append(f"ux-slow: {cid} took {ms + pms:.0f} ms (budget {TAP_MS})")
        if steps > TAP_STEPS:
            broken.append(f"ux-slow: {cid} took {steps} instructions (budget {TAP_STEPS})")
    broken += [f"ux-dead: {cid} never changed the screen" for cid in dead]
    if a.soak:
        shares = soak(a.soak)
        print(f"script task while running: {shares or 'no CPU report yet (wait 30 s or more)'} % of a core")
        if shares and max(shares) > CPU_PERCENT:
            broken.append(f"ux-slow: the script task used {max(shares)}% of a core (budget {CPU_PERCENT}%)")
    print("\n".join(broken) if broken else "within budget")
    sys.exit(1 if broken else 0)


if __name__ == "__main__":
    main()
