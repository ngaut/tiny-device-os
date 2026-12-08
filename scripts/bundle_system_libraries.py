"""Generate the offline Lua library include during the firmware build."""
import argparse
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "badge_scripts" / "lib"
REQUIRED = set("apps chrome core display facekit gestures keyboard motion picker settings sfx shell ui widgets wifi".split())


def literal(data):
    return '"' + ''.join('\\%03o' % c for c in data) + '"'


def bundle(files):
    if {p.stem for p in files} != REQUIRED or len(files) != len(REQUIRED):
        raise ValueError("Offline library list changed. Check dependencies and update REQUIRED.")
    rows = []
    for p in sorted(files):
        if p.resolve() != LIB / (p.stem + ".lua"):
            raise ValueError(f"Not a shared library: {p}")
        data = p.read_bytes()
        if not data.strip() or b"\0" in data or len(data) > 65536:
            raise ValueError(f"Invalid Lua source: {p}")
        rows.append('{%s,%s},\n' % (literal(p.stem.encode()), literal(data)))
    return ''.join(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("sources", nargs="+", type=Path)
    args = parser.parse_args()
    args.output.write_text(bundle(args.sources), encoding="ascii")


if __name__ == "__main__":
    main()
