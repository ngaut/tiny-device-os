"""Make the badge kernel's C header from abi/kernel.toml.

  python3 scripts/gen_abi.py            write firmware/common/kernel_abi/include/kernel_abi.h
  python3 scripts/gen_abi.py --check    exit 1 if that file is not what this would write

Run it after changing abi/kernel.toml (tests/test_abi.py checks it was).
"""
import pathlib
import re
import sys
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SPEC = ROOT / "abi" / "kernel.toml"
HEADER = ROOT / "firmware" / "common" / "kernel_abi" / "include" / "kernel_abi.h"


def load():
    with open(SPEC, "rb") as f:
        return tomllib.load(f)


def _id(name):
    return re.sub(r"[^A-Za-z0-9]", "_", name).upper()


def _strings(names):
    return "{" + ", ".join(f'"{n}"' for n in names) + "}"


def header(spec):
    w, lua, names, limits = spec["wire"], spec["lua"], spec["names"], spec["limits"]
    out = [
        "/* The badge kernel's interface: made by scripts/gen_abi.py from abi/kernel.toml. Do not edit:",
        "   change abi/kernel.toml and run python3 scripts/gen_abi.py. */",
        "#pragma once",
        "",
        f"#define KABI_VERSION {int(spec['version'])}",
        "",
        "/* the wire: audio, binary frame kinds */",
        f"#define KABI_AUDIO_RATE {int(w['audio']['rate'])}",
        f"#define KABI_AUDIO_FRAME_MS {int(w['audio']['frame_ms'])}",
    ]
    out += [f"#define KABI_BIN_{_id(k)} {int(v)}" for k, v in w["binary"].items()]
    out += [f'#define KABI_WS_PATH "{w["names"]["path"]}"', f'#define KABI_NODE "{w["names"]["node"]}"']
    for part, title in (("up", "badge -> Jarvis"), ("down", "Jarvis -> badge"), ("udp", "discovery")):
        out += ["", f"/* message types, {title} */"]
        out += [f'#define KABI_MSG_{_id(k)} "{k}"' for k in w[part]]
    out += ["", "/* Lua: the events scripts get with on() */"]
    out += [f'#define KABI_EVENT_{_id(k)} "{k}"' for k in lua["events"]]
    out += ["", "/* names: KABI_<LIST> is an initializer {\"a\", \"b\", ...}, KABI_<LIST>_COUNT its length */"]
    for k, v in names.items():
        out += [f"#define KABI_{_id(k)} {_strings(v)}", f"#define KABI_{_id(k)}_COUNT {len(v)}"]
    out += ["", "/* each gesture on its own (the firmware sends them by name) */"]
    out += [f'#define KABI_GESTURE_{_id(g)} "{g}"' for g in names["gestures"] + names["system_gestures"]]
    out += ["", "/* limits */"]
    out += [f"#define KABI_LIMIT_{_id(k)} {int(v)}" for k, v in limits.items()]
    return "\n".join(out) + "\n"


def main():
    text = header(load())
    if "--check" in sys.argv[1:]:
        ok = HEADER.is_file() and HEADER.read_text() == text
        if not ok:
            print(f"{HEADER.relative_to(ROOT)} is out of date: run python3 scripts/gen_abi.py")
        sys.exit(0 if ok else 1)
    HEADER.parent.mkdir(parents=True, exist_ok=True)
    HEADER.write_text(text)
    print(f"wrote {HEADER.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
