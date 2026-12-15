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
    path = ROOT.joinpath(*parts)
    if path.is_dir():                     # a package (server/jarvis/scripts): all its modules
        return "\n".join(p.read_text(encoding="utf-8") for p in sorted(path.glob("*.py")))
    return path.read_text(encoding="utf-8")


def c_sources(*dirs):
    text = ""
    for d in dirs:
        for f in sorted(pathlib.Path(d).rglob("*.c")):
            if "tests" not in f.parts and "fonts" not in f.parts:
                text += f.read_text(encoding="utf-8", errors="replace")
    return text


def server_sources():
    return "".join(f.read_text(encoding="utf-8") for f in sorted((ROOT / "server" / "jarvis").rglob("*.py"))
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
    typed = {"TEXT"}                       # (test clients only: tests/fake_badge.py)
    check("every badge -> Jarvis message is one the badge sends (but typed text)",
          not [m for m in up if m not in used_c and m not in typed], [m for m in up if m not in used_c and m not in typed])
    check("the badge never sends typed text", "TEXT" not in used_c)
    check("every badge -> Jarvis message is one Jarvis knows", not [m for m in up if m not in used_py],
          [m for m in up if m not in used_py])
    unread = {"AUDIO_END"}                 # (the test clients play to it)
    check("every Jarvis -> badge message is one Jarvis sends", not [m for m in down if m not in used_py],
          [m for m in down if m not in used_py])
    check("every Jarvis -> badge message is one the badge reads (but audio_end)",
          not [m for m in down if m not in used_c and m not in unread], [m for m in down if m not in used_c and m not in unread])
    check("Jarvis uses no message type the spec does not list",
          not [m for m in used_py if m.isupper() and m not in ("WS_PATH", "NODE") and isinstance(getattr(P, m, None), str)
               and getattr(P, m) not in wire["up"] and getattr(P, m) not in wire["down"]
               and getattr(P, m) not in wire["udp"]])
    check("the badge's hello says its interface version (abi)", re.search(r'"abi",\s*KABI_VERSION', client))
    check("the WebSocket path and the badge's name come from the spec on both sides",
          "KABI_WS_PATH" in client and client.count("connect_jarvis(c, ") == 2 and ".node = KABI_NODE" in read("firmware", "ear-voice", "main", "voice.c")
          and "P.WS_PATH" in read("server", "jarvis", "gateway.py") and '"/helmet"' not in client + server)

    # ---- Lua: the kernel's calls
    bs = read("firmware", "common", "badge_script", "badge_script.c")
    def registered(table):
        body = re.search(rf"static const luaL_Reg {table}\[\] = \{{(.*?)\{{NULL", bs, re.S).group(1)
        return sorted(re.findall(r'\{"([a-z0-9_]+)", l_', body))
    check("the Lua calls badge_script.c registers are the spec's", registered("api") == sorted(lua["calls"]),
          sorted(set(registered("api")) ^ set(lua["calls"])))
    check("the gfx calls are the spec's", registered("gfx") == sorted(lua["gfx"]), sorted(set(registered("gfx")) ^ set(lua["gfx"])))
    check("the store calls are the spec's", registered("store") == sorted(lua["store"]),
          sorted(set(registered("store")) ^ set(lua["store"])))
    runtime = set(registered("runtime")) - {"_call", "_hooks"}
    runtime |= set(re.findall(r'lua_setfield\(L, -2, "(sys|trial)"\)', bs))
    check("the runtime badge_script.c builds is the spec's (never globals)", runtime == set(lua["runtime"]),
          sorted(runtime ^ set(lua["runtime"])))
    kinds = re.search(r"static const char \*const KIND\[\] = \{(.*?)NULL", bs, re.S).group(1)
    check("gfx.scene's node kinds are the spec's", sorted(re.findall(r'"([a-z]+)"', kinds)) == sorted(lua["scene"]))

    # services: the prelude's function rt.name(...) ... call('op' ...) against the spec and Jarvis
    prelude = re.search(r"static const char PRELUDE\[\] =(.*?);\n", bs, re.S).group(1)
    text = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', prelude))          # the Lua, without C's quotes
    defined = set(re.findall(r"function rt\.([a-z_]+)\(", text))
    calls = set(re.findall(r"call\('([a-z_]+)'", text))
    check("the prelude's services are the spec's, and the ops they call",
          defined == set(lua["services"]) and set(lua["services"].values()) | {"result"} == calls,
          (sorted(defined ^ set(lua["services"])), sorted(calls ^ (set(lua["services"].values()) | {"result"}))))
    script_c = read("firmware", "ear-voice", "main", "lua_runtime.c")
    sys_fn = script_c[script_c.index("static char *h_sys("):script_c.index("/* ------------------------------------------------------------------ the libraries")]
    sys_ops = set(re.findall(r'!strcmp\(op, "([a-z_]+)"\)', sys_fn))
    check("the shell's sys() ops in lua_runtime.c are the spec's", sys_ops == set(lua["sys"]), sorted(sys_ops ^ set(lua["sys"])))
    shell = read("badge_scripts", "lib", "shell.lua")
    modules = "\n".join(p.read_text() for p in (ROOT / "badge_scripts/lib").glob("*.lua"))
    used_ops = set(re.findall(r"rt\.sys\('([a-z_]+)'", modules))
    check("the shell uses only sys() ops the spec has", used_ops <= set(lua["sys"]), sorted(used_ops - set(lua["sys"])))
    check("every sys() op in the spec is used by the shell (no dead kernel ops)", set(lua["sys"]) <= used_ops,
          sorted(set(lua["sys"]) - used_ops))
    ops = set(re.findall(r'\bop == "([a-z_]+)"', read("server", "jarvis", "scripts")))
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
    shell_moods = set(re.findall(r"return '([a-z]+)'|or '([a-z]+)'", shell[shell.index("local function mood()"):]
                                 .split("\nend\n")[0])) - {("", "")}
    shell_moods = {a or b for a, b in shell_moods}
    check("the moods shell.lua shows are the spec's", shell_moods and shell_moods <= set(names["moods"]), shell_moods)
    kit = read("badge_scripts", "lib", "facekit.lua")
    kit_moods = re.findall(r"^  ([a-z]+) = function", re.search(r"local MOODS = \{(.*?)\n\}", kit, re.S).group(1), re.M)
    check("facekit.lua draws every mood of the spec", sorted(kit_moods) == sorted(names["moods"]), kit_moods)
    # (the motion detectors only: the touch decisions below them name taps, not gestures)
    gest = read("badge_scripts", "lib", "gestures.lua").split("touches and status")[0]
    seen = set(re.findall(r"'(shake|face_down|tilt_left|tilt_right|tip_forward|tip_back|[a-z]+_[a-z]+)'", gest))
    check("gestures.lua's gestures are the spec's", seen == set(names["gestures"]), sorted(seen ^ set(names["gestures"])))
    check("Jarvis's gestures and limits come from the spec",
          P.GESTURES == tuple(names["gestures"])
          and "P.GESTURES" in read("server", "jarvis", "standing.py")
          and 'P.LIMITS["script_code"]' in read("server", "jarvis", "scripts"))
    # why it is offline, why Wi-Fi failed: the codes C reports are the spec's, and the shell words each one
    client = read("firmware", "ear-voice", "main", "jarvis", "jv_client.c")
    offline = set(re.findall(r'"([a-z_]+)"', " ".join(re.findall(r"report\(c, JV_OFFLINE,[^;]*;", client, re.S))))
    offline |= set(re.findall(r'failure = (?:[^;]*?)"([a-z_]+)"', client))
    offline |= set(re.findall(r'[?:] "([a-z_]+)"', client[client.index("static bool pair("):client.index("/* -------", client.index("static bool pair("))]))
    check("jv_client.c reports the spec's offline reasons", offline == set(names["offline_reasons"]),
          sorted(offline ^ set(names["offline_reasons"])))
    wifi_c = read("firmware", "ear-voice", "main", "wifi.c")
    problems = set(re.findall(r'retry\((?:[a-z_]+ \? )?"([a-z_]+)"(?: : "([a-z_]+)")?', wifi_c))
    problems = {p for pair in problems for p in pair if p} | set(re.findall(r's_problem="([a-z_]+)"', wifi_c))
    check("wifi.c reports only the spec's Wi-Fi problems", problems == set(names["wifi_problems"]),
          sorted(problems ^ set(names["wifi_problems"])))
    status = read("badge_scripts", "lib", "gestures.lua")
    def worded(table):
        return set(re.findall(r"([a-z_]+) = '", re.search(table + r" = \{(.*?)\}", status, re.S).group(1)))
    check("gestures.lua words every offline reason", worded("G.OFFLINE") == set(names["offline_reasons"]),
          sorted(worded("G.OFFLINE") ^ set(names["offline_reasons"])))
    check("gestures.lua words every Wi-Fi problem", worded("G.WIFI_PROBLEMS") == set(names["wifi_problems"]),
          sorted(worded("G.WIFI_PROBLEMS") ^ set(names["wifi_problems"])))
    for k in ("phases", "links"):
        check(f"the firmware's {k} come from the spec", f"KABI_{k.upper()}" in fw)

    # ---- docs: what the writer is shown (scripts/) and the README name every call an app can make
    prompt = read("server", "jarvis", "scripts")
    readme = read("badge_scripts", "README.md")
    device = [c for c in lua["calls"] if c not in ("use", "perf", "imu", "tone", "melody")]
    drawing = [f"gfx.{c}" for c in lua["gfx"] if c not in ("scene", "canvas", "decode64")]
    requests = [f"fx.{c}" for c in lua["services"] if c not in ("command",)] + ["fx.after", "fx.sound"]
    for where, text in (("Jarvis's prompts (scripts/)", prompt), ("badge_scripts/README.md", readme)):
        missing = [c for c in device if not re.search(rf"\b{c}\(", text)]
        missing += [c for c in drawing + requests if c not in text]
        missing += [f"store.{c}" for c in lua["store"] if f"store.{c}(" not in text]
        check(f"{where} name every call an app can make", not missing, missing)

    bad = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed in {time.time() - t:.1f}s")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
