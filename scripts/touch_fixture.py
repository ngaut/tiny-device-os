"""Turn a physical touch recording into a regression fixture that replays in the native simulator.

  .venv-usb/bin/python scripts/badge_debug.py record-touches /tmp/rec --seconds 30
  .venv-usb/bin/python -m scripts.touch_fixture /tmp/rec --app tests/fixtures/xiangqi_full.lua \\
      --expect "1=Chariot A1" --expect "2=Chariot A1 to A2" -o tests/fixtures/touches/low-chariot.json

Start the recording with the app at its starting position: tests/test_recorded_touches.py boots the
app fresh and replays the contacts in order. Each --expect names a contact (1-based) and the text the
app shows after it (optionally "@size,fg", default 20 and ink), checked on the simulator's screen.
Look at each contact's -after.png in the recording to choose it. Contacts without --expect still
replay (they set up the state for later ones). Only touch paths are kept: no screens, no hit maps.
"""
import argparse
import json
from pathlib import Path

PHASES = (0, 1, 2, 3)          # up, down, move, cancel (badge touch.capture)


def expectation(spec):
    number, _, rest = spec.partition("=")
    text, _, style = rest.partition("@")
    size, _, fg = style.partition(",")
    if not number.isdigit() or not text:
        raise argparse.ArgumentTypeError(f"Expected N=TEXT[@size,fg], got {spec!r}")
    return int(number), dict(text=text, size=int(size or 20), fg=fg or "ink")


def validate(fixture):
    """Raise ValueError unless the fixture is replayable."""
    contacts = fixture.get("contacts")
    if not isinstance(fixture.get("app"), str) or not isinstance(contacts, list) or not contacts:
        raise ValueError("A fixture needs an app and at least one contact")
    for i, contact in enumerate(contacts, 1):
        samples = contact.get("samples")
        if not isinstance(samples, list) or len(samples) < 2 or len(samples) > 400:
            raise ValueError(f"Contact {i}: 2-400 samples")
        last = None
        for s in samples:
            if (not isinstance(s, list) or len(s) != 4 or any(type(v) is not int for v in s)
                    or s[1] not in PHASES or not (0 <= s[2] < 360 and 0 <= s[3] < 360)
                    or (last is not None and s[0] < last)):
                raise ValueError(f"Contact {i}: samples are [ms, phase, x, y], time increasing")
            last = s[0]
        if samples[0][1] != 1 or samples[-1][1] not in (0, 3):
            raise ValueError(f"Contact {i}: starts down, ends up or cancelled")
        want = contact.get("expect")
        if want is not None and not (isinstance(want, dict) and isinstance(want.get("text"), str)):
            raise ValueError(f"Contact {i}: expect is {{text, size, fg}}")
    return fixture


def convert(recording, app, expects, note=""):
    data = json.loads((Path(recording) / "contacts.json").read_text())
    if data.get("lost") or data.get("incomplete"):
        raise ValueError("The recording lost samples or ended mid-contact; record again")
    contacts = []
    for c in data.get("contacts", []):
        start = c["samples"][0][0]
        contact = dict(samples=[[ms - start, phase, x, y] for ms, phase, x, y in c["samples"]])
        if c["contact"] in expects:
            contact["expect"] = expects[c["contact"]]
        contacts.append(contact)
    unknown = set(expects) - {c["contact"] for c in data.get("contacts", [])}
    if unknown:
        raise ValueError(f"No contact numbered {sorted(unknown)} in the recording")
    return validate(dict(app=str(app), source="badge record-touches", note=note, contacts=contacts))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("recording", type=Path, help="A record-touches directory")
    p.add_argument("--app", required=True, help="The app the recording used, relative to the repo")
    p.add_argument("--expect", action="append", type=expectation, default=[], metavar="N=TEXT[@size,fg]")
    p.add_argument("--note", default="", help="What the finger aimed at, and what went wrong if anything")
    p.add_argument("-o", "--output", type=Path, required=True)
    args = p.parse_args()
    fixture = convert(args.recording, args.app, dict(args.expect), args.note)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(fixture, indent=1) + "\n")
    print(f"{len(fixture['contacts'])} contacts, {len(args.expect)} checked: {args.output}")


if __name__ == "__main__":
    main()
