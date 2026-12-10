"""Exercise the real C catalog, Lua shell and saved app together, offline.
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
from jarvis.scripts import LIVE_PICKER_EXAMPLE, MOTION_DISPLAY_EXAMPLE, _code_of
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.checkout_tmp import SIM  # noqa: E402 (this checkout's simulator)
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


COUNTER = """local d=use 'display'
local count=0
local function paint(full)
  if full then d.control('add',30,156,180,52,'Add',d.accent) end
  if d.region('count',0,40,240,76,count) then d.label(120,44,count,d.ink,60,230) end
end
local function update() d.render('counter',paint,false,0) end
update()
on('touch',function(kind,x,y)
  if d.hit(x,y)=='add' then count=count+1 update() end
end)
"""


def display_example(saved, env):
    # A button app through the system shell. The second short tap may be a
    # double_tap and must still add exactly one.
    saved.write_text(COUNTER + "after(2200,function() print('count='..count) end)\n")
    env = dict(env, JV_TAPS="1000@120:180,1250@120:180,1600@90:100", JV_IP_DELAY_MS="5000")
    env.pop("JV_HOME_AT")
    run = simulate([str(SIM), "127.0.0.1", "1", "-", "3"],
                         capture_output=True, text=True, check=True, timeout=8, env=env)
    assert "count=2" in run.stderr and "runtime error" not in run.stderr, run.stderr
    print("Jarvis's display example counts taps on the button only.")


def picker_example(saved, env):
    guide = (REPO / "badge_scripts/README.md").read_text().split("### Dense touch targets", 1)[1]
    app = _code_of(guide[guide.index("```lua"):])
    saved.write_text(app + """
after(1300,function() assert(selected=='pier') end)
after(1850,function() assert(selected=='pier' and d.hit(100,214)=='cancel') end)
after(2900,function() assert(selected=='east' and d.hit(100,214)==nil) end)
after(3750,function() assert(selected=='east' and d.hit(100,214)=='cancel') end)
after(4250,function() assert(selected=='east' and d.hit(100,214)==nil) print('picker passed') end)
""")
    # Hold the blank edge of the right cell for 720 ms. A later drag across
    # the open chooser must leave it open until Cancel receives a real tap.
    env = dict(env, JV_FINGERS="2000:1:234:30,2720:0:234:30,3300:1:45:105,3450:2:170:105,3600:0:170:105",
               JV_TAPS="900@208:120,1500@44:84,3050@44:80,3900@120:214",
               JV_IP_DELAY_MS="5000")
    env.pop("JV_HOME_AT", None)
    run = simulate([str(SIM), "127.0.0.1", "1", "-", "5"],
                   capture_output=True, text=True, check=True, timeout=10, env=env)
    assert "picker passed" in run.stderr and "runtime error" not in run.stderr, run.stderr
    print("Shared picker selected off-center, resolved a crowded tap and preserved selection on Cancel.")


def live_picker_example(saved, env):
    # Run the exact guide Jarvis receives through the shell and app input queues.
    app = _code_of(LIVE_PICKER_EXAMPLE)
    saved.write_text(app + """
local function check(t,expected)
  after(t,function() assert(selected==expected,'unexpected selection at '..t) end)
end
check(850,nil) -- pressing B previews a reason
check(1100,nil) -- correcting onto A still only previews
check(1400,'a')
after(1500,function() selected=nil end)
check(2050,nil) -- cancel after down on A
check(2550,nil) -- lift on the unavailable B
after(2850,function() s.draw() end)
check(3300,nil) -- external state changed during a press
after(3400,function() print('live picker passed') end)
""")
    env = dict(env, JV_FINGERS="650:1:80:142,950:2:80:123,1200:0:80:123,"
               "1650:1:80:115,1800:3:80:115,2150:1:80:157,2350:0:80:157,"
               "2700:1:80:115,3100:0:80:115", JV_TAPS="", JV_IP_DELAY_MS="5000")
    env.pop("JV_HOME_AT", None)
    run = simulate([str(SIM), "127.0.0.1", "1", "-", "4"],
                   capture_output=True, text=True, env=env, check=True, timeout=10)
    assert "live picker passed" in run.stderr and "runtime error" not in run.stderr, run.stderr


def motion_example(saved, env):
    # Exercise the prompt's real drawing calls and tap map with the native renderer.
    saved.write_text(_code_of(MOTION_DISPLAY_EXAMPLE) + """
after(500,function() x,y=45,55 update() end)
after(1900,function() assert(x==120 and y==110) print('centered') end)
""")
    env = dict(env, JV_FINGERS="", JV_TAPS="1200@120:213", JV_IP_DELAY_MS="5000")
    env.pop("JV_HOME_AT", None)
    run = simulate([str(SIM), "127.0.0.1", "1", "-", "3"],
                   capture_output=True, text=True, check=True, timeout=8, env=env)
    assert "centered" in run.stderr and "runtime error" not in run.stderr, run.stderr
    print("Jarvis's motion example renders and recenters on one tap.")


def sliding_panels(saved, env):
    original = b"""gfx.canvas(360)
local started=now()
on('frame',function()
  gfx.clear(0x00ff00) gfx.present()
  print('frame_ms '..(now()-started))
end)
on('touch',function() print('stray_tap') end)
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
    assert run.stdout.count("LINK OFFLINE no Wi-Fi") == 1, "stable offline state was rebroadcast"
    assert "stray_tap" not in run.stderr and "ACTION home" not in run.stdout
    assert "runtime error" not in run.stderr and saved.read_bytes() == original
    print("Both panels crossed the probe during the drag. The same app kept drawing underneath.")


def slow_display(saved, env):
    # Deliberately stall transfers. Touch and timers must be serviced even
    # while the previous foreground frame is waiting for the compositor.
    saved.write_bytes(b"""on('frame',function(dt,n)
      if n%2==1 then gfx.clear(0x00ff00)
      else gfx.rect(1,3,7,8,0x0000ff) end
      gfx.present() print('rendered')
    end)
    every(80,function() print('tick80') end)
    on('touch',function() print('contact') end)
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
    # Hold the worker until after selection and Remove. Use physical finger
    # events and the real shell. A late icon must never paint over the dialog.
    src = b"gfx.clear(0x00ff00) gfx.present()"
    saved.write_bytes(src)
    shell = files / "shell"
    original = shell.read_bytes()
    shell.write_bytes(original + b"""
after(450,function() assert(sys('catalog','mark',1,0)) end)
after(1400,function()
  assert(use('chrome').hit(180,150)=='confirm')
  assert(sys('catalog','icon_async',1,0)==false)
  assert(sys('catalog','state',1)==0)
  print('confirmed while preview pending')
end)
after(2600,function()
  assert(sys('catalog','cached',1,0))
  print('preview ready')
end)
""")
    env = dict(env, JV_HOME_AT="200", JV_IP_DELAY_MS="5000", JV_PREVIEW_DELAY_MS="1950", JV_LIBRARY_AT="850",
               JV_FINGERS="550:1:120:270,650:0:120:20",
               JV_TAPS="810@40:20,900@40:80,1100@175:237,2250@48:150")
    try:
        run = simulate([str(SIM), "127.0.0.1", "1", "-", "3"],
                             capture_output=True, text=True, check=True, timeout=8, env=env)
        assert "confirmed while preview pending" in run.stderr and "preview ready" in run.stderr, run.stderr
        assert (files/"probe").read_text()=="return 1"
        assert "runtime error" not in run.stderr and saved.read_bytes() == src
    finally:
        shell.write_bytes(original)
        (files/"probe").unlink(missing_ok=True)
    print("Inbox selection and Remove survived a stalled preview and library update.")


def remove_running(saved, files, env):
    """Use physical input events and a disposable app. Cancel, then confirm."""
    src = b"gfx.clear(0x00ff00) gfx.present()"
    saved.write_bytes(src)
    shell = files / "shell"
    original = shell.read_bytes()
    shell.write_bytes(original + b"""
after(1890,function()
  assert(sys('catalog','active')==1 and use('chrome').hit(180,115)=='confirm')
end)
after(2350,function()
  assert(sys('catalog','active')==1 and use('chrome').hit(180,180)=='trash')
  print('cancel preserved session')
end)
after(3500,function()
  assert(sys('catalog','active')==0 and sys('catalog','state',1)==2)
  assert(not sys('catalog','stop_trash',1,2))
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
    saved.write_text("show('disposable')")
    (files/"shell").write_text("""
local apps=use 'apps'
after(300,function()
  assert(not sys('catalog','mark',1,2)) -- active app
end)
after(900,function()
  apps.open(true) apps.draw()
  apps.tap(1,600) apps.tap('trash',0) apps.tap('confirm',0)
end)
every(50,function() if apps.active() then apps.update() apps.draw() end end)
after(1550,function()
  assert(sys('catalog','state',1)==2)
  apps.tap('view',0) apps.tap('empty',0) apps.tap('confirm',0)
end)
after(2200,function()
  assert(sys('catalog','count')==0)
  print('verified empty')
end)
""")
    env=dict(env,JV_HOME_AT="600",JV_TAPS="",JV_IP_DELAY_MS="5000")
    run=simulate([str(SIM),"127.0.0.1","1","-","3"],
                       capture_output=True,text=True,env=env,check=True,timeout=8)
    assert "verified empty" in run.stderr and "assertion failed" not in run.stderr, run.stderr
    assert not saved.exists()
    print("Empty Trash deleted the parked Jarvis file. The active app was protected.")


def recovery(saved, files, env):
    code = "use('needed') show('recovered')"
    saved.write_text(code)
    env = dict(env, JV_IP_DELAY_MS="6000", JV_HOME_AT="", JV_TAPS="")
    def boot():
        run = simulate([str(SIM), "127.0.0.1", "1", "-", "2"],
                             capture_output=True, text=True, check=True, timeout=8, env=env)
        assert saved.read_text() == code
        return run.stderr
    assert "Cannot start app" in boot()
    (files / "needed").write_text("return {}")
    assert "Startup paused" in boot()
    (files / "shell").write_text("""
after(500,function()
  assert(sys('catalog','paused',1))
  assert(sys('catalog','run',1))
end)
""")
    assert "script kept running" in boot()
    (files / "shell").write_text("print('home')")
    assert "script kept running" in boot()
    print("Missing dependency preserved source across reboots. Retry restored startup.")


def main():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        files = root / "files"
        files.mkdir()
        for module in LIB.glob("*.lua"):
            (files / module.stem).write_bytes(compact(module.read_bytes()))
        saved = root / "key.lua"
        original = b'gfx.clear(0x00ff00) gfx.present()\n'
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
        assert states[:2] == ["LINK OFFLINE no Wi-Fi", "LINK FINDING"], states
        print("Jarvis waited for the IP address and woke early.")
        display_example(saved, env)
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
        (files / "shell").write_text("after(300,function() assert(sys('retry')) end)")
        result = simulate([str(SIM), "127.0.0.1", "1", "-", "1"],
                                capture_output=True, text=True, check=True, timeout=5,
                                env=dict(env, JV_IP_DELAY_MS="5000"))
        assert result.stdout.count("LINK OFFLINE no Wi-Fi") == 2, result.stdout
        assert (root / "key").read_text() == identity
        print("Manual retry interrupted backoff and preserved the saved identity.")
        print("Offline Home → Kept → Run preserved and relaunched the saved app.")


if __name__ == "__main__":
    main()
