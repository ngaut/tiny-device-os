"""The kernel's interface (abi/kernel.toml) against the code on both sides: the generated C header,
the badge's client and Lua runtime, the Lua libraries, Jarvis and the docs. Reads files only (no
build, no network).

  python3 tests/test_abi.py
"""
import pathlib
import re
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "server"))
import gen_abi                              # noqa: E402
from jarvis import protocol as P            # noqa: E402

FW = ROOT / "firmware"
MAIN = FW / "ear-voice" / "main"
results = []


def check(name, cond, info=""):
    results.append((name, bool(cond)))
    print(("  ✓ " if cond else "  ✗ ") + name + (f"  [{info}]" if info and not cond else ""))


def read(*parts):
    return (ROOT.joinpath(*parts)).read_text(encoding="utf-8")


def c_sources(*dirs):
    text = ""
    for d in dirs:
        for f in sorted(pathlib.Path(d).rglob("*.c")):
            if "tests" not in f.parts and "fonts" not in f.parts:
                text += f.read_text(encoding="utf-8", errors="replace")
    return text


def server_sources():
    return "".join(f.read_text(encoding="utf-8") for f in sorted((ROOT / "server" / "jarvis").glob("*.py"))
                   if f.name != "protocol.py")


def main():
    t = time.time()
    spec = gen_abi.load()
    wire, lua, names = spec["wire"], spec["lua"], spec["names"]

    # ---- the C header is the spec's
    check("kernel_abi.h is what scripts/gen_abi.py makes from abi/kernel.toml (run it after a change)",
          gen_abi.HEADER.read_text() == gen_abi.header(spec))

    # ---- the wire
    client = read("firmware", "ear-voice", "main", "jarvis", "jv_client.c")
    raw = re.findall(r'(?:msg_new\(|is_type\(\w+, |strcmp\(type, |strcmp\(t->valuestring, |"type", )"([a-z_]+)"', client)
    check("the badge's client names message types only through kernel_abi.h (no bare strings)", not raw, raw)
    server = server_sources()
    used_c = set(re.findall(r"KABI_MSG_([A-Z_]+)", client))
    used_py = set(re.findall(r"\bP\.([A-Z_]+)\b", server))
    up, down = [m.upper() for m in wire["up"]], [m.upper() for m in wire["down"]]
    check("every badge -> Jarvis message is one the badge sends", not [m for m in up if m not in used_c],
          [m for m in up if m not in used_c])
    check("every badge -> Jarvis message is one Jarvis knows", not [m for m in up if m not in used_py],
          [m for m in up if m not in used_py])
    # PAIRING is reserved for older v1 servers that waited for approval.
    check("badge recognizes legacy server approval waits", "PAIRING" in used_c)
    down.remove("PAIRING")
    unread = {"METRICS", "AUDIO_END", "PAIRING"}
    check("every Jarvis -> badge message is one Jarvis sends", not [m for m in down if m not in used_py],
          [m for m in down if m not in used_py])
    check("every Jarvis -> badge message is one the badge reads (but metrics, audio_end, pairing)",
          not [m for m in down if m not in used_c and m not in unread], [m for m in down if m not in used_c and m not in unread])
    check("Jarvis uses no message type the spec does not list",
          not [m for m in used_py if m.isupper() and m not in ("WS_PATH", "NODE") and isinstance(getattr(P, m, None), str)
               and getattr(P, m) not in wire["up"] and getattr(P, m) not in wire["down"]
               and getattr(P, m) not in wire["udp"]])
    check("the badge's hello says its interface version (abi)", re.search(r'"abi",\s*KABI_VERSION', client))
    check("the WebSocket path and the badge's name come from the spec on both sides",
          "KABI_WS_PATH" in client and client.count("connect_jarvis(c)") == 2 and ".node = KABI_NODE" in read("firmware", "ear-voice", "main", "voice.c")
          and "P.WS_PATH" in read("server", "jarvis", "gateway.py") and '"/helmet"' not in client + server)

    # ---- Lua: the kernel's calls
    bs = read("firmware", "common", "badge_script", "badge_script.c")
    api = re.search(r"static const luaL_Reg api\[\] = \{(.*?)\{NULL", bs, re.S).group(1)
    gfx = re.search(r"static const luaL_Reg gfx\[\] = \{(.*?)\{NULL", bs, re.S).group(1)
    have_api = re.findall(r'\{"([a-z_]+)", l_', api) + re.findall(r'lua_pushcfunction\(L, l_sys\);\s*lua_setfield\(L, -2, "(sys)"\)', bs)
    have_gfx = re.findall(r'\{"([a-z_]+)", l_', gfx)
    check("the Lua calls badge_script.c registers are the spec's", sorted(have_api) == sorted(lua["calls"]),
          (sorted(set(have_api) ^ set(lua["calls"]))))
    check("the gfx calls are the spec's", sorted(have_gfx) == sorted(lua["gfx"]), sorted(set(have_gfx) ^ set(lua["gfx"])))
    store = re.search(r"static const luaL_Reg store\[\] = \{(.*?)\{NULL", bs, re.S).group(1)
    have_store = re.findall(r'\{"([a-z_]+)", l_', store)
    check("the store calls are the spec's", sorted(have_store) == sorted(lua["store"]), sorted(set(have_store) ^ set(lua["store"])))

    # services: the prelude's function name(...) ... call('op' ...) against the spec and Jarvis
    prelude = re.search(r"static const char PRELUDE\[\] =(.*?);\n", bs, re.S).group(1)
    text = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', prelude))          # the Lua, without C's quotes
    defined = set(re.findall(r"(?<!local )function ([a-z_]+)\(", text))
    calls = set(re.findall(r"call\('([a-z_]+)'", text))
    want_fns = set(lua["services"]) | set(lua["prelude"])
    check("the prelude's functions are the spec's (services and Lua like draw), and the ops they call",
          defined == want_fns and set(lua["services"].values()) | {"result"} == calls,
          (sorted(defined ^ want_fns), sorted(calls ^ (set(lua["services"].values()) | {"result"}))))
    script_c = read("firmware", "ear-voice", "main", "lua_runtime.c")
    sys_fn = script_c[script_c.index("static char *h_sys("):script_c.index("/* ------------------------------------------------------------------ the libraries")]
    sys_ops = set(re.findall(r'!strcmp\(op, "([a-z_]+)"\)', sys_fn))
    check("the shell's sys() ops in lua_runtime.c are the spec's", sys_ops == set(lua["sys"]), sorted(sys_ops ^ set(lua["sys"])))
    shell = read("badge_scripts", "lib", "shell.lua")
    modules = "\n".join(p.read_text() for p in (ROOT / "badge_scripts/lib").glob("*.lua"))
    used_ops = set(re.findall(r"sys\('([a-z_]+)'", modules))
    check("the shell uses only sys() ops the spec has", used_ops <= set(lua["sys"]), sorted(used_ops - set(lua["sys"])))
    ops = set(re.findall(r'\bop == "([a-z_]+)"', read("server", "jarvis", "scripts.py")))
    want_ops = set(lua["services"].values()) | {"result"}
    check("Jarvis answers every service op (and result)", want_ops <= ops, sorted(want_ops - ops))

    # events: each one the firmware sends (start and frame come from the runtime itself)
    fw = c_sources(MAIN, FW / "common" / "badge_script")
    sent = set(re.findall(r"KABI_EVENT_([A-Z_]+)", fw))
    want = {e.upper() for e in lua["events"]}
    check("the firmware sends every Lua event, through kernel_abi.h", want <= sent, sorted(want - sent))
    bare = re.findall(r'script_(?:event|strings)\("([a-z_]+)"', fw)
    check("no Lua event is sent by a bare string", not bare, bare)

    # ---- names
    check("no face in C: the kernel draws none (the shell does)",
          not (FW / "ear-voice" / "main" / "apps").exists() and "ui_face" not in read("firmware", "ear-voice", "main", "CMakeLists.txt"))
    lua_moods = re.findall(r"'([a-z]+)'", re.search(r"local MOODS = \{([^}]*)\}", shell).group(1))
    check("shell.lua's moods are the spec's", lua_moods == names["moods"], lua_moods)
    kit = read("badge_scripts", "lib", "facekit.lua")
    kit_moods = re.findall(r"^  ([a-z]+) = function", re.search(r"local MOODS = \{(.*?)\n\}", kit, re.S).group(1), re.M)
    check("facekit.lua draws every mood of the spec", sorted(kit_moods) == sorted(names["moods"]), kit_moods)
    # (the motion detectors only: the touch decisions below them name taps, not gestures)
    gest = read("badge_scripts", "lib", "gestures.lua").split("touches and status")[0]
    seen = set(re.findall(r"'(shake|face_down|tilt_left|tilt_right|tip_forward|tip_back|[a-z]+_[a-z]+)'", gest))
    check("gestures.lua's gestures are the spec's", seen == set(names["gestures"]), sorted(seen ^ set(names["gestures"])))
    check("Jarvis's moods, gestures and limits come from the spec",
          P.MOODS == tuple(names["moods"]) and P.GESTURES == tuple(names["gestures"])
          and "P.MOODS" in read("server", "jarvis", "tools.py") and "P.GESTURES" in read("server", "jarvis", "standing.py")
          and 'P.LIMITS["script_code"]' in read("server", "jarvis", "scripts.py"))
    for k in ("phases", "links"):
        check(f"the firmware's {k} come from the spec", f"KABI_{k.upper()}" in fw)

    # ---- docs: the API the LLM is shown (scripts.py) and the README name every call
    # (the prompts leave out on purpose: imu(), since programs use the motion library on top of it;
    #  gfx.face, which only a face style uses: the face prompt, faces.py, names it)
    prompt = read("server", "jarvis", "scripts.py") + read("server", "jarvis", "faces.py")
    readme = read("badge_scripts", "README.md")
    public = [c for c in lua["calls"] if not c.startswith("_") and c != "sys"] + list(lua["services"]) + list(lua["prelude"])
    for where, text, skip in (("Jarvis's prompts (scripts.py, faces.py)", prompt, {"imu"}),
                              ("badge_scripts/README.md", readme, set())):
        missing = [c for c in public if c not in skip and not re.search(rf"\b{c}\(", text)]
        missing += [f"gfx.{c}" for c in lua["gfx"] if f"gfx.{c}" not in text]
        missing += [f"store.{c}" for c in lua["store"] if f"store.{c}(" not in text]
        check(f"{where} name every Lua call", not missing, missing)

    bad = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed in {time.time() - t:.1f}s")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
