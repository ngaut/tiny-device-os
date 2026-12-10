"""Generate apps the way Jarvis does and look at them in the native badge simulator.

  .venv/bin/python scripts/app_lab.py OUT [CASE ...]        (default: every case below)
  .venv/bin/python scripts/app_lab.py OUT --code DIR        (DIR's hand-written .lua apps: no model)

Each case is written by the configured LLM ([llm] in config.toml: billed) with Jarvis's own
writer prompt, lint and retries; a startup error in the simulator goes back to the model as
the badge's would. No badge, no Jarvis server and no Vercel are involved. For each case OUT/<case>/
holds app.lua, screen-0.png (as started), screen-1..3.png (after tapping its first, last and middle control),
and report.json with the tap targets and any layout problems; OUT/sheet.png shows them all.
Build the simulator first: firmware/ear-voice/tests/host/build.sh (tests/run_all.sh does).
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "server")]

import aiohttp                                                   # noqa: E402
from jarvis import config, scripts as S                          # noqa: E402
from jarvis.backends import LLM                                  # noqa: E402
from scripts.badge_screen import decode_screen, png              # noqa: E402
from scripts.checkout_tmp import SIM                             # noqa: E402
from scripts.journeys.simulator import Simulator                 # noqa: E402
from scripts.update_badge_ui import package, LIB                 # noqa: E402

# What the wearer might ask for, as Jarvis would pass it to badge_program: (request, interaction, allow).
CASES = {
    "pomodoro": ("A pomodoro timer: 25 minute focus, 5 minute break, start, pause and reset.", "animated", ()),
    "capitals": ("A quiz on world capitals with four possible answers per question and a score.", "static", ()),
    "tip": ("A tip calculator: enter the bill amount with a number pad, choose 10, 15 or 20 percent, "
            "show tip and total.", "static", ()),
    "todo": ("A to-do checklist for today with six chores I can tick off.", "static", ()),
    "habits": ("A habit tracker for water, exercise and reading over the last seven days.", "static", ()),
    "dice": ("Roll two dice and show the total, with a history of the last five rolls.", "static", ()),
    "converter": ("A unit converter for length: km and miles, kg and pounds, Celsius and Fahrenheit.",
                  "static", ()),
    "stopwatch": ("A stopwatch with start, stop, lap and reset, showing the last three laps.", "animated", ()),
    "tictactoe": ("Tic-tac-toe against the badge.", "static", ()),
    "flashcards": ("Japanese hiragana flashcards: show a character, tap to reveal its reading, "
                   "then mark it known or not yet.", "static", ()),
    # The wearer mostly speaks Chinese: wider glyphs, other habits.
    "ledger": ("做一個記帳 app：輸入金額，選擇餐飲、交通、購物或其他，顯示今天和本月的總支出。", "static", ()),
    "idioms": ("成語接龍小遊戲：顯示一個成語，給我三個選項選出能接上的下一個成語，答對加分。", "static", ()),
    "water": ("喝水提醒：每天目標八杯，點一下記一杯，顯示進度圈，可以撤銷上一杯。", "static", ()),
    "breathe": ("呼吸練習：吸氣四秒、停住七秒、呼氣八秒，用動畫圓圈引導，可以開始和暫停。", "animated", ()),
    # Animations and games: where a minimal app shows most (2026-12-10: "the outcome is not good quality").
    "battle": ("给我一个猪八戒大战杨戬的动画。", "animated", ()),
    "aquarium": ("An aquarium: fish swim around, bubbles rise, and a tap drops food the fish chase.", "animated", ()),
    "fireworks": ("Tap to launch fireworks that burst into colourful sparks and fade.", "animated", ()),
    "snake": ("A snake game: tap the left or right half to turn, eat the dots, show the score.", "animated", ()),
}
MIN = 40                  # display.lua zones.tap; hit-map boxes are screen pixels at the same scale


def problems(boxes):
    """Small, overlapping or crowded tap targets in a hit map ([x0, y0, x1, y1, id] boxes)."""
    out = []
    for x0, y0, x1, y1, ident in boxes:
        if x1 - x0 < MIN or y1 - y0 < MIN:
            out.append(f"small {ident!r}: {x1 - x0}x{y1 - y0}")
    for i, a in enumerate(boxes):
        for b in boxes[i + 1:]:
            ox = min(a[2], b[2]) - max(a[0], b[0])
            oy = min(a[3], b[3]) - max(a[1], b[1])
            if ox > 0 and oy > 0:
                out.append(f"overlap {a[4]!r}/{b[4]!r}: {ox}x{oy}")
    return out


class Badge:
    """One app run in a fresh native simulator."""

    def __init__(self, code, folder):
        self.code, self.folder = code, folder

    def __enter__(self):
        files = self.folder / "files"
        files.mkdir(parents=True, exist_ok=True)
        (files / ".system-ui").write_bytes(package())
        code = self.code
        if S.LENIENT not in code:          # it runs as Kept, which skips the layout rules: as a try-on does
            head, _, body = code.partition("\n")
            code = head + "\ndisplay_strict=true -- app lab: layout flaws fail as in a try-on\n" + body
        (files / "key.lua").write_bytes(code.encode())
        env = {k: v for k, v in os.environ.items() if not k.startswith("JV_")}
        env.update(JV_FILES_DIR=str(files), JV_KEY_FILE=str(files / "key"), JV_JOURNEY_IO="1",
                   ASAN_OPTIONS="detect_leaks=0")
        self.a, b = socket.socketpair()
        self.a.settimeout(10)
        self.log = open(self.folder / "simulator.log", "wb")
        self.stream = self.a.makefile("rwb")
        self.proc = subprocess.Popen([str(SIM), "127.0.0.1", "1", "-", "0"], env=env, stdin=b,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        b.close()
        self.sim = Simulator(self.stream, "")
        time.sleep(1.5)
        return self

    def __exit__(self, *_):
        try:
            self.a.shutdown(socket.SHUT_WR)
            self.proc.wait(timeout=5)
        except Exception:                                        # noqa: BLE001
            self.proc.kill()
        self.stream.close()
        self.a.close()
        self.log.close()

    def error(self):
        """The app's first error, as the badge reports it, or None."""
        self.log.flush()
        for line in (self.folder / "simulator.log").read_text(errors="replace").splitlines():
            head = line.split(":", 1)[0]
            if head in ("[jv] script kept", "[jv] script") and "running" not in line:
                return line.split(": ", 1)[-1]
            if line.startswith("[jv] [kept] display: "):          # a layout flaw after the first tap
                return line[len("[jv] [kept] "):]
        return None

    def capture(self, name):
        fmt, data = self.sim.request("screen")
        (self.folder / f"{name}.png").write_bytes(png(decode_screen(fmt, data)))
        status, hits = self.sim.status(), self.sim.hit_map()
        return {"running": status.get("app_running"), "surface": hits.get("surface"),
                "boxes": hits.get("boxes") or [], "problems": problems(hits.get("boxes") or [])}

    def tap(self, box):
        x, y = (box[0] + box[2]) // 2, (box[1] + box[3]) // 2
        self.sim.gesture(x, y, x, y, 120)
        time.sleep(1.4)                 # (a timer shows its first second)


def run(code, folder):
    """Start `code` in a fresh simulator, then tap its first, last and middle control:
    (the first error or None, the captured states)."""
    (folder / "app.lua").write_text(code)
    states = []
    with Badge(code, folder) as badge:
        err = badge.error()
        if not err:
            states.append(badge.capture("screen-0"))
            for n, pick in enumerate((0, -1, None), 1):        # first, last, middle control
                boxes = states[-1]["boxes"]
                if err or not boxes:
                    break
                box = boxes[len(boxes) // 2] if pick is None else boxes[pick]
                badge.tap(box)
                err = badge.error()
                states.append(badge.capture(f"screen-{n}"))
                if (folder / f"screen-{n}.png").read_bytes() == (folder / f"screen-{n - 1}.png").read_bytes():
                    states[-1]["problems"].append(f"dead tap {box[4]!r}")   # nothing changed: a stale view?
    return err, states


def render(sources, out):
    """Hand-written apps (no model, nothing billed): OUT/<name>/ as for a generated case."""
    names = []
    for src in sources:
        name = src.stem
        folder = out / name
        folder.mkdir(parents=True, exist_ok=True)
        err, states = run(src.read_text(), folder)
        flags = sorted({p for s in states for p in s["problems"]})
        print(f"{name:11} {err or 'ok'}  {'; '.join(flags)}", flush=True)
        names.append(name)
    sheet(out, names)


async def make(llm, name, request, interaction, allow, out):
    folder = out / name
    folder.mkdir(parents=True, exist_ok=True)
    allowed = set(allow)
    libs = S.program_libraries({"cfg": {"server": {"scripts_dir": str(LIB.parent)}}})
    system = S.gen_system(allowed, interaction=interaction)
    messages = [{"role": "system", "content": system + "\nCreate a separate app."},
                {"role": "user", "content": request + "\n\n" + S.language_note(request)}]
    report = {"request": request, "interaction": interaction, "attempts": []}
    app_id = secrets.token_hex(16)
    for attempt in range(S.GEN_TRIES):
        t0 = time.monotonic()
        text, _ = await llm.stream(messages, None, lambda s: None,
                                   overrides={"temperature": S.GEN_TEMPERATURES[attempt]})
        code = S._code_of(text)
        if code:
            title = " ".join((S._what(code) or name).split())[:60]
            code = f"-- jarvis-app {app_id} {title}\n" + code
        err = (S.check(code) or S.lint(code, allowed, libs, needs_screen=interaction != "background")) \
            if code else "Return one complete Lua script and close its code block."
        states = []
        if not err:
            err, states = run(code, folder)
        report["attempts"].append({"error": err, "seconds": round(time.monotonic() - t0, 1), "states": states})
        print(f"{name} attempt {attempt + 1}: {err or 'running'}", flush=True)
        if not err:
            break
        messages += [{"role": "assistant", "content": text},
                     {"role": "user", "content": f"The badge could not run it: {err}\nFix the cause and return the whole script."}]
    last = report["attempts"][-1]
    if last["error"] and (S.LAYOUT in last["error"] or last["error"].startswith("display: ")) and (folder / "app.lua").exists():
        # As Jarvis does: install the last layout with the rules relaxed rather than nothing.
        code = (folder / "app.lua").read_text()
        head, _, body = code.partition("\n")
        code = head + "\n" + S.LENIENT + body
        with Badge(code, folder) as badge:
            err = badge.error()
            states = [] if err else [badge.capture("screen-0")]
        report["relaxed"] = {"error": err, "states": states}
        print(f"{name} relaxed: {err or 'running'}", flush=True)
    (folder / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    return report


def sheet(out, names):
    """All captured screens side by side, one row per case."""
    from PIL import Image, ImageDraw
    rows = [(n, [out / n / f"screen-{i}.png" for i in range(4)]) for n in names]
    img = Image.new("RGB", (4 * 370 + 140, 370 * len(rows)), "white")
    draw = ImageDraw.Draw(img)
    for r, (n, shots) in enumerate(rows):
        draw.text((8, r * 370 + 170), n, fill="black")
        for c, p in enumerate(shots):
            if p.exists():
                img.paste(Image.open(p), (140 + c * 370, r * 370 + 5))
    img.save(out / "sheet.png")


async def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("cases", nargs="*", help=", ".join(CASES))
    ap.add_argument("--code", type=Path, help="render the .lua apps in this folder instead (no model)")
    a = ap.parse_args()
    if a.code:
        a.out.mkdir(parents=True, exist_ok=True)
        return render(sorted(a.code.glob("*.lua")), a.out)
    names = a.cases or list(CASES)
    unknown = [n for n in names if n not in CASES]
    if unknown:
        raise SystemExit(f"unknown cases: {', '.join(unknown)}")
    cfg = config.load(ROOT / "config.toml")
    if not cfg["llm"].get("api_key"):
        raise SystemExit("No LLM key: set [llm] api_key or JARVIS_LLM_API_KEY")
    a.out.mkdir(parents=True, exist_ok=True)
    async with aiohttp.ClientSession() as http:
        llm = LLM(cfg["llm"], http)
        reports = await asyncio.gather(*(make(llm, n, *CASES[n], a.out) for n in names))
    sheet(a.out, names)
    for n, r in zip(names, reports):
        last = r["attempts"][-1]
        flags = sorted({p for s in last["states"] for p in s["problems"]})
        outcome = "ok" if not last["error"] else (
            "relaxed" if r.get("relaxed") and not r["relaxed"]["error"] else last["error"])
        print(f"{n:11} {len(r['attempts'])} tries  {outcome}  {'; '.join(flags)}")


if __name__ == "__main__":
    asyncio.run(main())
