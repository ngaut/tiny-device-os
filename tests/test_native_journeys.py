"""Run after tests/host/build.sh. No hardware or external services."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from scripts.badge_journeys import CASES, run_one
from scripts.journeys.simulator import Disposable

# One line of text, so a test can read which app (and which state of it) owns the screen.
SCREEN = """local ui = use 'ui'
local function screen(text)
  return ui.group{w = 240, h = 240, ui.label{x = 120, y = 80, text = text, size = 22, align = 'center'}}
end
"""


class NativeJourneys(unittest.TestCase):
    def test_disposable_cases(self):
        # Each case boots its own simulated badge in its own folder over a private socket pair: they
        # run side by side (one after another they took 100 s).
        def one(name):
            with TemporaryDirectory() as tmp:
                return name, run_one(Disposable(SimpleNamespace(screens=False, settings=False), Path(tmp), tmp), name)
        names = [name for name, (group, _) in CASES.items() if group == "isolated"]
        with ThreadPoolExecutor(max_workers=min(6, os.cpu_count() or 2)) as pool:
            results = list(pool.map(one, names))
        for name, result in results:
            with self.subTest(name=name):
                self.assertEqual(result["result"], "PASS", result)

    def test_recipe_waits_for_delayed_app_feedback_after_one_tap(self):
        from scripts.journeys.apps import app_recipe

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            recipe = root / "recipe.json"
            r = Disposable(SimpleNamespace(screens=False, settings=False, recipe=recipe), root, tmp)
            r.name = "app-recipe"
            r.seed()
            fixture = r.saved.read_text()
            immediate_update = "if e.tap == 'add' then s.count = s.count + 1"
            self.assertIn(immediate_update, fixture)
            r.saved.write_text(fixture.replace("update = function(s, e)", "update = function(s, e, fx)").replace(
                immediate_update,
                "if e.tap == 'add' then fx.after(1200, 'added')\n    elseif e.type == 'added' then s.count = s.count + 1",
            ))
            with r.boot():
                r.expect("Score 0!", 22)
                recipe.write_text(json.dumps(dict(slot=r.before["active_slot"], steps=[dict(
                    gesture=[180,250,180,250,100], region=[90,122,180,35], result="changed",
                )])))
                before = r.status()["app_taps_queued"]
                app_recipe(r)
                r.expect("Score 1!", 22)
                self.assertEqual(r.status()["app_taps_queued"], before+1)

    def test_live_hit_areas_follow_render_and_ownership(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            r = Disposable(SimpleNamespace(screens=False, settings=False), root, tmp)
            r.seed()
            # The whole round screen, so its coordinates are the screen's: a padded piece, a second box
            # for the same piece, and an area with no control over it.
            r.saved.write_text("""
local ui = use 'ui'
ui.app{
  full = true,
  init = {moved = false},
  view = function(s)
    return ui.group{w = 360, h = 360,
      ui.target{x = s.moved and 45 or 40, y = 100, w = 40, h = 42, id = 'piece', pad = 3},
      ui.target{x = 90, y = 110, w = 20, h = 20, id = 'piece'},
      ui.target{x = 100, y = 112, w = 4, h = 4},
    }
  end,
  update = function(s, e) if e.tap == 'piece' then s.moved = true end end,
}
""")
            with r.boot():
                geometry = r.c.hit_map()
                self.assertTrue(geometry["complete"])
                self.assertEqual(geometry["surface"], "app")
                self.assertEqual(geometry["boxes"], [[40,100,80,142,1],[90,110,110,130,1],[100,112,104,116,0]])
                self.assertIn([37,97,83,145,1], geometry["padding"])
                with self.assertRaises(ValueError):
                    r.c.replay_contact([[10,1,95,115],[45,2,97,116]])
                r.c.replay_contact([[10,1,95,115],[45,2,97,116],[110,0,96,114]])
                # (the tap is handled and drawn on the script task, which rests a moment now and then)
                deadline = time.monotonic() + 1.0
                while r.c.hit_map()["boxes"][0] != [45,100,85,142,1] and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(r.c.hit_map()["boxes"][0], [45,100,85,142,1])

    def test_switching_apps_discards_the_old_pending_timer(self):
        from scripts.journeys.driver import digest
        from scripts.update_badge_ui import package

        # Each app shows the same kind of screen, so the visible label and
        # callback log identify which Lua instance actually owned the screen.
        peer = SCREEN + """
ui.app{
  init = {text = 'Peer'},
  view = function(s) return screen(s.text) end,
  update = function(s, e, fx)
    if e.type == 'start' then fx.after(3800, 'ready')
    elseif e.type == 'ready' then s.text = 'Peer ready'
    elseif e.type == 'tap' then s.text = 'Peer tapped' end
  end,
}
"""
        timer = SCREEN + """
ui.app{
  init = {text = 'Timer'},
  view = function(s) return screen(s.text) end,
  update = function(s, e, fx)
    if e.type == 'tap' then s.text = 'Pending' fx.after(3200, 'delivered')
    elseif e.type == 'delivered' then print('journey_timer_delivered') s.text = 'Delivered' end
  end,
}
"""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".system-ui").write_bytes(package())
            r = Disposable(SimpleNamespace(screens=False, settings=False), root, tmp)
            with r.boot():
                base = ""
                for key, title, code in [("a", "Peer", peer), ("b", "Timer", timer)]:
                    candidate = f"-- jarvis-app {key*32} {title}\n{code}".encode()
                    (root / ".candidate").write_bytes(candidate)
                    r.c.send("candidate new@" + base)
                    self.assertEqual(r.c.stream.readline(), b"ok\n", title)
                    base = digest(candidate)
                    r.before = r.c.status()
                    r.expect(title, 22)

                r.c.gesture(180, 140, 180, 140, 100)
                r.expect("Delivered", 22, timeout=6)
                start = r.c.status()["uptime_ms"]
                r.c.gesture(180, 140, 180, 140, 100)
                r.expect("Pending", 22)
                r.before = r.c.status()
                r.grid()
                r.c.gesture(100, 130, 100, 130, 90)
                r.before = r.c.status()
                r.expect("Peer", 22)
                self.assertEqual(r.before["active_slot"], 1)
                self.assertLess(r.before["uptime_ms"] - start, 3200)
                r.expect("Peer ready", 22, timeout=6)
                r.c.gesture(180, 140, 180, 140, 100)
                r.expect("Peer tapped", 22)
            self.assertEqual((root / "simulator.log").read_text().count("journey_timer_delivered"), 1)

    def test_generated_apps_survive_edit_failure_switch_and_boot(self):
        from scripts.journeys.driver import digest
        from scripts.journeys.fixture import fixture_preview
        from scripts.journeys.pixels import ROOT
        from scripts.update_badge_ui import package
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            r = Disposable(SimpleNamespace(screens=False, settings=False), root, tmp)
            r.name = "fixture-preview"
            (root / ".system-ui").write_bytes(package())
            swatch = (ROOT / "tests/fixtures/preview_swatch.lua").read_text()
            a = "-- jarvis-app " + "a" * 32 + " First\n" + swatch
            b = "-- jarvis-app " + "b" * 32 + " Second\n" + SCREEN + "ui.app{view = function() return screen('Second') end}\n"
            def install(op, previous, code):
                (root / ".candidate").write_text(code)
                r.c.send("candidate " + op + "@" + (digest(previous.encode()) if previous else ""))
                result = r.c.stream.readline().decode().strip()
                r.before = r.c.status()
                return result
            with r.boot():
                self.assertEqual(install("new", "", a), "ok")
                fixture_preview(r)
                self.assertEqual(install("new", a, b), "ok")
                self.assertEqual(install("edit", a, a), "App changed. Open the intended app and try again.")
                self.assertEqual(install("reset", a, ""), "App changed. Open the intended app and try again.")
                self.assertEqual(r.before["active_slot"], 2)
                broken = b + "error('nope')"
                self.assertNotEqual(install("edit", b, broken), "ok")
                edited = b.replace("screen('Second')", "screen('Updated')")
                self.assertEqual(install("edit", b, edited), "ok")
                self.assertEqual((root / ".jarvis-01").read_text(), a)
                self.assertEqual((root / ".jarvis-02").read_text(), edited)
            with r.boot():
                self.assertEqual(r.before["active_slot"], 2)
                r.grid()
                r.c.gesture(100, 130, 100, 130, 90)
                r.before = r.c.status()
                self.assertEqual(r.before["active_slot"], 1)
                fixture_preview(r)
            with r.boot():
                self.assertEqual(r.before["active_slot"], 1)
                self.assertEqual(install("reset", a, ""), "ok")
                self.assertEqual(r.before["active_slot"], 0)
                self.assertEqual((root / ".jarvis-01").read_text(), a)
                self.assertEqual((root / ".jarvis-02").read_text(), edited)

    def test_app_store_survives_reboot_and_edit_and_starts_clean_for_a_new_app(self):
        from scripts.journeys.driver import digest
        from scripts.update_badge_ui import package
        # Each start counts itself in the app's own store and shows the count.
        def app(key, word):
            return (f"-- jarvis-app {key*32} Counter\n" + SCREEN +
                    "ui.app{init = function()\n"
                    "  local n = tonumber(store.get('runs') or '0') + 1\n"
                    "  assert(store.set('runs', tostring(n)))\n"
                    f"  return {{text = '{word} ' .. n}}\n"
                    "end, view = function(s) return screen(s.text) end}\n")
        a, b = app("a", "Run"), app("b", "Other")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".system-ui").write_bytes(package())
            r = Disposable(SimpleNamespace(screens=False, settings=False), root, tmp)
            def install(op, previous, code):
                (root / ".candidate").write_text(code)
                r.c.send("candidate " + op + "@" + (digest(previous.encode()) if previous else ""))
                self.assertEqual(r.c.stream.readline(), b"ok\n", op)
            def stored(name, runs):
                # The storage worker writes after a switch at once, otherwise once a second.
                record = b"\x04" + bytes([len(runs), 0]) + b"runs" + runs.encode()
                path = root / name
                for _ in range(60):
                    if path.exists() and path.read_bytes() == record:
                        return True
                    time.sleep(.05)
                return path.read_bytes() if path.exists() else None
            with r.boot():
                install("new", "", a)
                r.expect("Run 1", 22)
                self.assertIs(stored(".state-01", "1"), True)
            with r.boot():
                self.assertEqual(r.before["active_slot"], 1)
                r.expect("Run 2", 22)
                edited = a.replace("'Run '", "'Edit '")
                install("edit", a, edited)
                r.expect("Edit 3", 22)
                install("new", edited, b)
                r.expect("Other 1", 22)
                self.assertEqual(r.c.status()["active_slot"], 2)
                self.assertIs(stored(".state-01", "3"), True)
                self.assertIs(stored(".state-02", "1"), True)

    def test_jarvis_app_replaces_a_running_local_app_which_keeps_its_state(self):
        from scripts.journeys.driver import digest
        from scripts.update_badge_ui import package
        local = (SCREEN + "ui.app{init = function()\n"
                 "  local n = tonumber(store.get('runs') or '0') + 1\n"
                 "  assert(store.set('runs', tostring(n)))\n"
                 "  return {text = 'Local ' .. n}\n"
                 "end, view = function(s) return screen(s.text) end}\n")
        made = ("-- jarvis-app " + "d" * 32 + " Made\n" + SCREEN +
                "ui.app{view = function() return screen('Jarvis made') end}\n")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".system-ui").write_bytes(package())
            (root / ".peer1").write_text(local)
            r = Disposable(SimpleNamespace(screens=False, settings=False), root, tmp)
            r.name = "local-replaced"
            def press(*pattern):
                x, y = r.expect(*pattern)
                r.c.gesture(x, y, x, y, 90)
            def candidate(base):
                (root / ".candidate").write_text(made)
                r.c.send("candidate new@" + base)
                return r.c.stream.readline().decode().strip()
            def kept(slot):
                return [a["folder"] for a in r.c.status()["apps"] if a["slot"] == slot] == [1]
            with r.boot():
                # Keep the USB app from Inbox and run it: it counts its runs in its store.
                r.before = r.c.status()
                r.grid(0)
                r.c.gesture(100, 130, 100, 130, 90)
                press("Keep", 20, "bg", "accent")
                for _ in range(40):
                    if kept(1):
                        break
                    time.sleep(.05)
                x, y = r.expect("Kept", 20, band=(55, 95))
                r.c.gesture(x, y, x, y, 90)
                r.expect("Kept", 20, "accent", band=(55, 95))
                r.c.gesture(100, 130, 100, 130, 90)
                r.expect("Local 1", 22)
                self.assertEqual(r.c.status()["active_slot"], 1)
                # A request naming another app is refused; the local app runs on.
                self.assertEqual(candidate("0" * 64), "App changed. Open the intended app and try again.")
                self.assertEqual(r.c.status()["active_slot"], 1)
                # Jarvis's new app, naming the local app it replaces, runs; the local app stays in Kept.
                self.assertEqual(candidate(digest(local.encode())), "ok")
                r.expect("Jarvis made", 22)
                status = r.c.status()
                self.assertEqual(status["active_slot"], 2)
                self.assertTrue(kept(1))
                # Run again from Kept, the local app finds its state.
                r.before = r.c.status()
                r.grid()
                r.c.gesture(100, 130, 100, 130, 90)
                r.expect("Local 2", 22)

