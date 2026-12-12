"""Generate the offline Lua library include during the firmware build."""
import argparse
import re
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "badge_scripts" / "lib"
# The system UI and the app libraries Jarvis syncs, as the firmware's offline copy: {name, code, system}
# rows (lua_runtime.c bundled). The list and limit come from kernel_abi.h (abi/kernel.toml, generated): the ESP-IDF build's Python has no tomllib.
_ABI = (LIB.parents[1] / "firmware/common/kernel_abi/include/kernel_abi.h").read_text()
FILE_BYTES = int(re.search(r"#define KABI_LIMIT_FILE_BYTES (\d+)", _ABI)[1])
SYSTEM = set(re.findall(r'"([a-z]+)"', re.search(r"#define KABI_SYSTEM_UI (\{.*\})", _ABI)[1]))
REQUIRED = SYSTEM | {"motion"}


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
        if not data.strip() or b"\0" in data or len(data) > FILE_BYTES:
            raise ValueError(f"Invalid Lua source: {p}")
        rows.append('{%s,%s,%s},\n' % (literal(p.stem.encode()), literal(data), "true" if p.stem in SYSTEM else "false"))
    return ''.join(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("sources", nargs="+", type=Path)
    args = parser.parse_args()
    args.output.write_text(bundle(args.sources), encoding="ascii")


if __name__ == "__main__":
    main()
