"""Exercise the real C catalog, Lua shell and a Jarvis app together, offline.
Run after firmware/ear-voice/tests/host/build.sh.
"""
import os
import re
from pathlib import Path
import sys
import subprocess
import tempfile

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "server"))
from jarvis.lua_source import compact
from jarvis.scripts import MOTION_EXAMPLE, _code_of
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.checkout_tmp import SIM  # noqa: E402 (this checkout's simulator)
from scripts.journeys.fixture import PICKER  # noqa: E402
from scripts.journeys.simulator import JarvisApp  # noqa: E402
from scripts.update_badge_ui import NAMES  # noqa: E402

LIB = REPO / "badge_scripts" / "lib"


def simulate(args, **kwargs):
    # Exercise the same verified package used on hardware, including test hooks.
    files = Path(kwargs["env"]["JV_FILES_DIR"])
    fields = [b"JUI1"]
    for name in NAMES:
        fields.extend((name.encode(), (files / name).read_bytes()))
    (files / ".system-ui").write_bytes(b"\0".join(fields) + b"\0")
    return subprocess.run(args, **kwargs)


# A green square: an app whose pixels the probe recognises.
GREEN = ("local ui=use 'ui' ui.app{view=function() return ui.canvas{w=240,h=240,"
         "draw=function() gfx.clear(0x00ff00) end} end}\n")


def traced(app, fields, start=""):
    """app, with a line on stderr after every event but frames and ticks:
    "event <type> <tap or phase> <each field of the state>". start: Lua run on the state s after its
    start event (to put it somewhere a tap should bring it back from)."""
    shown = " .. ' ' .. ".join(f"tostring(s.{f})" for f in fields)
    return f"""local ui = use 'ui'
local run = ui.app
ui.app = function(spec)
  local update = spec.update
  spec.update = function(s, e, fx)
    local result = update(s, e, fx)
    if e.type == 'start' then {start} end
    if e.type ~= 'frame' and e.type ~= 'tick' then
      print('event ' .. e.type .. ' ' .. tostring(e.tap or e.phase) .. ' ' .. {shown})
    end
    return result
  end
  run(spec)
end
""" + app


def events(stderr):
    return [line.split("[kept] event ", 1)[1].split() for line in stderr.splitlines() if "[kept] event " in line]


COUNTER = """local ui = use 'ui'
ui.app{
  init = {count = 0},
  view = function(s)
    return ui.group{w = 240, h = 240,
      ui.label{x = 120, y = 44, text = tostring(s.count), size = 60, align = 'center'},
      ui.button{id = 'add', x = 30, y = 156, w = 180, h = 52, label = 'Add', main = true}}
  end,
  update = function(s, e)
    if e.tap == 'add' then s.count = s.count + 1 print(e.type .. ' count=' .. s.count) end
  end,
}
"""


def counter_example(saved, env):
    # A button app through the system shell. The second short tap may be a
    # double_tap and must still add exactly one; a tap beside the button adds none.
    saved.write_text(COUNTER)
    env = dict(env, JV_TAPS="1000@120:180,1250@120:180,1600@90:100", JV_IP_DELAY_MS="5000")
    env.pop("JV_HOME_AT")
    run = simulate([str(SIM), "127.0.0.1", "1", "-", "3"],
                         capture_output=True, text=True, check=True, timeout=8, env=env)
    counts = re.findall(r"count=(\d+)", run.stderr)
    assert counts == ["1", "2"] and "runtime error" not in run.stderr, run.stderr
    print("A button app counts taps on the button only.")


def picker_example(saved, env):
    # The stops app the finger journey replays: an off-centre tap picks the stop, a tap between two
    # stops asks which, a long press on the edge of a choice picks it, a drag across the choices
    # picks nothing and Cancel keeps the selection.
    saved.write_text(traced(PICKER, ("selected", "choosing")))
    env = dict(env, JV_FINGERS="2000:1:225:90,2720:0:225:90,3300:1:45:105,3450:2:170:105,3600:0:170:105",
               JV_TAPS="900@208:120,1500@44:84,3050@44:80,3900@120:170",
               JV_IP_DELAY_MS="5000")
    env.pop("JV_HOME_AT", None)
    run = simulate([str(SIM), "127.0.0.1", "1", "-", "5"],
                   capture_output=True, text=True, check=True, timeout=10, env=env)
    seen = [(e[2], e[3] != "nil") for e in events(run.stderr) if e[0] in ("tap", "double_tap")]
    assert seen == [("pier", False), ("pier", True), ("east", False), ("east", True), ("east", False)], run.stderr
    assert "runtime error" not in run.stderr, run.stderr
    print("Stops: selected off-centre, asked on a crowded tap, ignored a drag and kept the selection on Cancel.")


LIVE = """-- Press, adjust and release: a press marks the cell under the finger and follows it; lifting on an
-- open cell picks it; a cancelled press, or a lift on a closed cell, picks nothing.
local ui = use 'ui'
local CELLS = {{'c', 'Dock', 65}, {'a', 'Pier', 100}, {'b', 'Closed', 135, closed = true}}
ui.app{
  init = {selected = nil, preview = nil},
  view = function(s)
    local g = {w = 240, h = 240, id = 'cells', drag = true}
    for _, c in ipairs(CELLS) do
      g[#g + 1] = ui.rect{x = 20, y = c[3], w = 200, h = 30, radius = 8,
                          color = c[1] == s.preview and ui.colors.edge or ui.colors.surface}
      g[#g + 1] = ui.label{x = 120, y = c[3] + 6, text = c[2], align = 'center',
                           color = c.closed and ui.colors.dim or ui.colors.ink}
    end
    g[#g + 1] = ui.label{x = 120, y = 184, text = s.selected or 'Pick one', size = 20, align = 'center'}
    return ui.group(g)
  end,
  update = function(s, e)
    if e.type ~= 'drag' then return end
    local at
    for _, c in ipairs(CELLS) do if e.ly >= c[3] and e.ly < c[3] + 30 then at = c end end
    if e.phase == 'down' or e.phase == 'move' then s.preview = at and at[1]
    elseif e.phase == 'up' and at and not at.closed and at[1] == s.preview then s.selected, s.preview = at[1], nil
    else s.preview = nil end
  end,
}
"""


def live_picker_example(saved, env):
    # Drags through the shell and the app's input queue: down on B, correct onto A and lift (A);
    # down on C and cancel (still A); down and up on the closed B (still A).
    saved.write_text(traced(LIVE, ("selected", "preview")))
    env = dict(env, JV_FINGERS="650:1:80:142,950:2:80:123,1200:0:80:123,"
               "1650:1:80:80,1800:3:80:80,2150:1:80:157,2350:0:80:157", JV_TAPS="", JV_IP_DELAY_MS="5000")
    env.pop("JV_HOME_AT", None)
    run = simulate([str(SIM), "127.0.0.1", "1", "-", "3"],
                   capture_output=True, text=True, env=env, check=True, timeout=10)
    drags = [e[1:] for e in events(run.stderr) if e[0] == "drag"]
    assert drags == [["down", "nil", "b"], ["move", "nil", "a"], ["up", "a", "nil"],
                     ["down", "a", "c"], ["cancel", "a", "nil"],
                     ["down", "a", "b"], ["up", "a", "nil"]], run.stderr
    assert "runtime error" not in run.stderr, run.stderr
    print("A press previewed and followed the finger, picked on lift and nothing when cancelled or closed.")


def motion_example(saved, env):
    # Jarvis's motion example renders, and one tap on Center brings the ball back.
    saved.write_text(traced(_code_of(MOTION_EXAMPLE), ("x", "y"), "s.x, s.y = 45, 55"))
    env = dict(env, JV_FINGERS="", JV_TAPS="1200@120:213", JV_IP_DELAY_MS="5000")
    env.pop("JV_HOME_AT", None)
    run = simulate([str(SIM), "127.0.0.1", "1", "-", "3"],
                   capture_output=True, text=True, check=True, timeout=8, env=env)
    seen = [e for e in events(run.stderr) if e[0] in ("start", "tap", "double_tap")]
    assert seen == [["start", "nil", "45", "55"], ["tap", "center", "120", "110"]], run.stderr
    assert "runtime error" not in run.stderr and "SCREEN app" in run.stdout, run.stderr
    print("Jarvis's motion example renders and recenters on one tap.")


def sliding_panels(saved, env):
    original = b"""local ui = use 'ui'
ui.app{
  full = true,
  init = function() return {n = 0, started = now()} end,
  view = function(s) return ui.canvas{w = 360, h = 360, rev = s.n, draw = function() gfx.clear(0x00ff00) end} end,
  update = function(s, e)
    if e.type == 'frame' then s.n = s.n + 1 print('frame_ms ' .. (e.now - s.started))
    elseif e.type == 'tap' or e.type == 'double_tap' then print('stray_tap') end
  end,
  tick = function() return 'frame' end,
}
"""
    saved.write_bytes(original)
    # Pull Kept past the screen midpoint, then drag it back down.
    # Repeat from above with controls. Probe away from any text or icon.
    gestures = ("900:1:120:270,1000:2:120:170,1250:2:120:30,1500:0:120:30,"
                "2400:1:120:0,2600:2:120:220,2800:0:120:220,"
                "3200:1:120:-35,3300:2:120:70,3550:2:120:210,3800:0:120:210,"   # (from the rim)
                "4700:1:120:260,4900:2:120:40,5100:0:120:40")
    env = dict(env, JV_FINGERS=gestures, JV_PROBE="32,180", JV_IP_DELAY_MS="8000")
    env.pop("JV_TAPS")
    env.pop("JV_HOME_AT")
    run = simulate([str(SIM), "127.0.0.1", "1", "-", "6"],
                         capture_output=True, text=True, check=True, timeout=12, env=env)
    pixels, t = {}, 0
    for line in run.stdout.splitlines():
        if line.startswith("FINGER"):
            t = int(line.split()[1])
        elif line.startswith("SCREEN"):
            pixels[t] = line.split()[-1]
    for t in (1000, 2600, 2800, 3300, 4900, 5100):
        assert pixels.get(t) == "07e0", pixels
    for t in (1250, 1500, 3550, 3800):
        assert t in pixels and pixels[t] != "07e0", pixels
    frames = [int(n) for n in re.findall(r"frame_ms (\d+)", run.stderr)]
    for start in (1800, 4100):
        # A fully covered app runs at 15 Hz. Leave margin for host jitter.
        assert 3 <= sum(start < n < start + 400 for n in frames) <= 9, frames
    assert run.stderr.count("script kept running") == 1
    assert run.stdout.count("LINK OFFLINE no_wifi") == 1, "stable offline state was rebroadcast"
    assert "stray_tap" not in run.stderr and "ACTION home" not in run.stdout
    assert "runtime error" not in run.stderr and saved.read_bytes() == original
    print("Both panels crossed the probe during the drag. The same app kept drawing underneath.")


def slow_display(saved, env):
    # Deliberately stall transfers. Touch and timers must be serviced even
    # while the previous foreground frame is waiting for the compositor.
    saved.write_bytes(b"""local ui = use 'ui'
ui.app{
  init = {n = 0},
  view = function(s)
    return ui.canvas{w = 240, h = 240, rev = s.n, draw = function()
      if s.n % 2 == 1 then gfx.clear(0x00ff00) else gfx.rect(1, 3, 7, 8, 0x0000ff) end
      print('rendered')
    end}
  end,
  update = function(s, e, fx)
    if e.type == 'frame' then s.n = s.n + 1
    elseif e.type == 'start' or e.type == 'timer' then print('tick80') fx.after(80, 'timer')
    elseif e.type == 'tap' or e.type == 'double_tap' then print('contact') end
  end,
  tick = function() return 'frame' end,
}
""")
    env = dict(env, JV_IP_DELAY_MS="5000", JV_DISPLAY_MS="250",
               JV_FINGERS="620:1:120:110,660:0:120:110,710:1:120:110,750:0:120:110")
    env.pop("JV_TAPS")
    env.pop("JV_HOME_AT")
    run = simulate([str(SIM), "127.0.0.1", "1", "-", "2"],
                         capture_output=True, text=True, check=True, timeout=6, env=env)
    assert run.stderr.count("contact") == 2, run.stderr
    assert run.stderr.count("tick80") >= 15, run.stderr
    assert 4 <= run.stderr.count("rendered") <= 12, run.stderr
    assert "runtime error" not in run.stderr and "07e0" in run.stdout
    print("Delayed display preserved two short taps and timers without queuing stale frames.")


def slow_preview(saved, files, env):
    # Hold the worker until after selection and Remove. Use physical finger events and the real
    # shell. The icon arrives while the dialog shows: it must never paint over the dialog, and the
    # grid shows it once the dialog is cancelled. The probe sits inside the first tile's icon.
    src = GREEN.encode()
    saved.write_bytes(src)
    shell = files / "shell"
    original = shell.read_bytes()
    shell.write_bytes(original + b"""
rt.after(450,function() assert(use('library').start('move',1,0)) end)
rt.after(1400,function()
  assert(use('chrome').hit(180,150)=='confirm')
  assert(use('library').folder(1)==0)
  print('confirmed while preview pending')
end)
rt.on('icons',function()
  assert(use('chrome').hit(180,150)=='confirm')
  print('preview ready')
end)
""")
    env = dict(env, JV_HOME_AT="200", JV_IP_DELAY_MS="5000", JV_PREVIEW_DELAY_MS="1950", JV_LIBRARY_AT="850",
               JV_FINGERS="550:1:120:270,650:0:120:20", JV_PROBE="80,140",
               JV_TAPS="810@40:20,900@40:80,1100@175:237,3300@48:150")
    try:
        run = simulate([str(SIM), "127.0.0.1", "1", "-", "4"],
                             capture_output=True, text=True, check=True, timeout=9, env=env)
        assert "confirmed while preview pending" in run.stderr and "preview ready" in run.stderr, run.stderr
        dialog = run.stdout.split("TAP 175 237", 1)[1].split("TAP 48 150", 1)[0]
        assert "SHELL icons" in dialog, run.stdout
        assert all(line.split()[-1] != "07e0" for line in dialog.splitlines() if line.startswith("SCREEN")), run.stdout
        assert [l for l in run.stdout.splitlines() if l.startswith("SCREEN")][-1].endswith("07e0"), run.stdout
        assert (files/"probe").read_text()=="return 1"
        assert "runtime error" not in run.stderr and saved.read_bytes() == src
    finally:
        shell.write_bytes(original)
        (files/"probe").unlink(missing_ok=True)
    print("Inbox selection and Remove survived a stalled preview and library update; the late icon waited for the grid.")


def remove_running(saved, files, env):
    """Use physical input events and a disposable app. Cancel, then confirm."""
    src = GREEN.encode()
    saved.write_bytes(src)
    shell = files / "shell"
    original = shell.read_bytes()
    shell.write_bytes(original + b"""
rt.after(1890,function()
  assert(rt.sys('catalog','active')==1 and use('chrome').hit(180,115)=='confirm')
end)
rt.after(2350,function()
  assert(rt.sys('catalog','active')==1 and use('chrome').hit(180,180)=='trash')
  print('cancel preserved session')
end)
rt.after(3500,function()
  assert(rt.sys('catalog','active')==0 and use('library').folder(1)==2)
  assert(not use('library').start('stop_trash',1))
  print('confirmed stop and move')
end)
""")
    env = dict(env, JV_IP_DELAY_MS="6000",
               JV_FINGERS="300:1:120:270,470:0:120:20,800:1:40:80,1400:0:40:80",
               JV_TAPS="1600@191:199,1750@191:199,2090@58:115,2600@186:223,2850@180:115")
    env.pop("JV_HOME_AT", None)
    try:
        run = simulate([str(SIM),"127.0.0.1","1","-","4"],
                             capture_output=True, text=True, check=True, timeout=9, env=env)
        assert "cancel preserved session" in run.stderr and "confirmed stop and move" in run.stderr, run.stderr
        assert "assertion failed" not in run.stderr and "runtime error" not in run.stderr, run.stderr
        assert saved.read_bytes() == src
    finally:
        shell.write_bytes(original)
    print("Kept Remove stopped the active app only after confirmation and preserved its source.")


def delete_saved_app(saved, files, env):
    # Exercise the manager and native queue against an isolated real file.
    saved.write_text("local ui=use 'ui' ui.app{view=function() return ui.page{ui.title 'Disposable'} end}")
    (files/"shell").write_text("""
local rt=...
local apps=use 'apps'
rt.after(300,function()
  assert(not use('library').start('move',1,2)) -- active app
  assert(not rt.sys('catalog','file',1,false,'','trash'))   -- the kernel keeps a running app kept
  assert(not rt.sys('catalog','delete',1))                   -- and never deletes it
end)
rt.after(900,function()
  apps.open(true) apps.view()
  apps.tap(1,600) apps.tap('trash',0) apps.tap('confirm',0)
end)
rt.every(50,function() if apps.active() then apps.update() apps.view() end end)
rt.after(1550,function()
  assert(use('library').folder(1)==2)
  apps.tap('view',0) apps.tap('empty',0) apps.tap('confirm',0)
end)
rt.after(2200,function()
  assert(use('library').folder(1)==3)                         -- deleted: a gap (GONE)
  print('verified empty')
end)
""")
    env=dict(env,JV_HOME_AT="600",JV_TAPS="",JV_IP_DELAY_MS="5000")
    run=simulate([str(SIM),"127.0.0.1","1","-","3"],
                       capture_output=True,text=True,env=env,check=True,timeout=8)
    assert "verified empty" in run.stderr and "assertion failed" not in run.stderr, run.stderr
    assert not saved.exists()
    print("Empty Trash deleted the Jarvis app. The active app was protected.")


def recovery(saved, files, env):
    code = "use('needed') local ui=use 'ui' ui.app{view=function() return ui.page{ui.title 'Recovered'} end}"
    saved.write_text(code)
    env = dict(env, JV_IP_DELAY_MS="6000", JV_HOME_AT="", JV_TAPS="")
    def boot(**extra):
        run = simulate([str(SIM), "127.0.0.1", "1", "-", "2"],
                             capture_output=True, text=True, check=True, timeout=8, env=dict(env, **extra))
        assert saved.read_text() == code
        return run.stderr
    failed = boot()
    assert "script kept: " in failed and "needed" in failed and "script kept running" not in failed, failed
    (files / "needed").write_text("return {}")
    assert "script kept running" in boot()
    # A crash while it ran: it does not start at boot (Startup paused) until the wearer runs it.
    assert "script kept running" not in boot(JV_SCRIPT_CRASHED="1")
    (files / "shell").write_text("""
local rt=...
rt.after(500,function()
  assert(rt.sys('catalog','paused',1))
  assert(rt.sys('catalog','run',1))
end)
""")
    assert "script kept running" in boot()
    (files / "shell").write_text("print('home')")
    assert "script kept running" in boot()
    print("A start that failed kept the app; a crash paused its start; Retry restored startup.")


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        files = root / "files"
        files.mkdir()
        for module in LIB.glob("*.lua"):
            (files / module.stem).write_bytes(compact(module.read_bytes()))
        saved = JarvisApp(files)
        original = GREEN.encode()
        saved.write_bytes(original)
        env = dict(os.environ, JV_FILES_DIR=str(files), JV_KEY_FILE=str(root / "key"),
                   JV_HOME_AT="1200", JV_FINGERS="1700:1:120:270,1800:0:120:20",
                   JV_TAPS="2300@120:20,2800@40:80",
                   ASAN_OPTIONS="detect_leaks=0")
        result = simulate([str(SIM), "127.0.0.1", "1", "-", "4"],
                                capture_output=True, text=True, env=env, check=True, timeout=12)
        assert saved.read_bytes() == original
        assert "HOME" in result.stdout
        assert result.stderr.count("script kept running") == 2, result.stderr
        assert "runtime error" not in result.stderr
        # DHCP completes during the two-second offline wait. The client
        # should start discovery before this one-second run ends.
        result = simulate([str(SIM), "127.0.0.1", "1", "-", "1"],
                                capture_output=True, text=True, check=True, timeout=8,
                                env=dict(env, JV_IP_DELAY_MS="300"))
        states = [l.strip() for l in result.stdout.splitlines() if l.startswith("LINK ")]
        assert states[:2] == ["LINK OFFLINE no_wifi", "LINK FINDING"], states
        print("Jarvis waited for the IP address and woke early.")
        counter_example(saved, env)
        picker_example(saved, env)
        live_picker_example(saved, env)
        motion_example(saved, env)
        sliding_panels(saved, env)
        slow_display(saved, env)
        slow_preview(saved, files, env)
        remove_running(saved, files, env)
        recovery(saved, files, env)
        delete_saved_app(saved, files, env)
        # Exercise the actual sys call and client backoff in isolation. No network or real key.
        identity = "0" * 12 + ":" + "1" * 64
        (root / "key").write_text(identity)
        (files / "shell").write_text("local rt=... rt.after(300,function() assert(rt.sys('retry')) end)")
        result = simulate([str(SIM), "127.0.0.1", "1", "-", "1"],
                                capture_output=True, text=True, check=True, timeout=5,
                                env=dict(env, JV_IP_DELAY_MS="5000"))
        assert result.stdout.count("LINK OFFLINE no_wifi") == 2, result.stdout
        assert (root / "key").read_text() == identity
        print("Manual retry interrupted backoff and preserved the saved identity.")
        print("Offline Home → Kept → Run preserved and relaunched the Jarvis app.")


if __name__ == "__main__":
    main()
