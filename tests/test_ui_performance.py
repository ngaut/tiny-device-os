"""Count real shell callbacks, then operate the same UI at its lower cadence: a static panel repaints nothing."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from scripts.update_badge_ui import LIB, NAMES, package
from scripts.checkout_tmp import SIM  # noqa: E402 (this checkout's simulator)
from scripts.journeys.simulator import JarvisApp  # noqa: E402 (a Kept Jarvis app that starts at boot)


class UiPerformance(unittest.TestCase):
    def test_wifi_idle_cadence_keeps_single_tap_and_app_timers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files, ui = root / 'files', root / 'ui'
            files.mkdir()
            ui.mkdir()
            for name in NAMES:
                (ui / (name + '.lua')).write_bytes((LIB / (name + '.lua')).read_bytes())
            with (ui / 'shell.lua').open('a') as f:
                f.write("""
local native=rt.sys
rt.sys=function(op,...)
  if op=='wifi' then return {status='offline',networks={},nearby={{ssid='Test',open=true,rssi=-65}}} end
  return native(op,...)
end
local w=wifi                   -- the shell's own panel: it loads wifi.lua on first use
local view,callbacks=w.view,0
w.view=function(...) callbacks=callbacks+1 return view(...) end
rt.after(250,function() w.open() end)
rt.after(1000,function() callbacks=0 print('wifi_idle') end)
rt.after(2000,function() print('wifi_callbacks',callbacks) end)
rt.after(2600,function() assert(not w.active(),'Close missed its first tap') print('wifi_closed') end)
""")
            (files / '.system-ui').write_bytes(package(ui))
            original = ("local ui = use 'ui'\n"
                        "ui.app{view = function() return ui.page{ui.title 'Ticks'} end,\n"
                        "  update = function(s, e) if e.type == 'tick' then print('app tick') end end,\n"
                        "  tick = function() return 100 end}\n")
            JarvisApp(files).write_text(original)
            env = dict(os.environ, JV_FILES_DIR=str(files), JV_KEY_FILE=str(root / 'key'),
                       JV_IP_DELAY_MS='6000', JV_TAPS='2300@200:270', ASAN_OPTIONS='detect_leaks=0')
            run = subprocess.run([str(SIM), '127.0.0.1', '1', '-', '3'],
                                 env=env, capture_output=True, text=True, timeout=8)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertNotIn('runtime error', run.stderr)
            match = re.search(r'wifi_callbacks\s+(\d+)', run.stderr)
            self.assertIsNotNone(match, run.stderr)
            count = int(match.group(1))
            self.assertTrue(4 <= count <= 8, f'{count} callbacks in one idle second')
            self.assertIn('wifi_closed', run.stderr)
            # The page is static: after it opens (its scan) nothing is repainted until the tap.
            shown = run.stdout.split('WIFI scan', 1)[-1].split('TAP ', 1)[0]
            self.assertLessEqual(shown.count('SCREEN '), 1, run.stdout)
            self.assertGreaterEqual(run.stderr.count('app tick'), 24)
            self.assertEqual(JarvisApp(files).read_text(), original)
            print(f'Wi-Fi: {count} callbacks/second; one Close tap worked; app timers kept running.')

    def test_ticking_app_repaints_only_what_changed(self):
        # Ten ticks a second, a number that changes once a second: only its digits are repainted.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = root / 'files'
            files.mkdir()
            (files / '.system-ui').write_bytes(package())
            JarvisApp(files).write_text("""local ui = use 'ui'
ui.app{
  init = {ticks = 0},
  view = function(s) return ui.page{ui.title 'Seconds', ui.big(tostring(s.ticks // 10)), ui.note 'Counting'} end,
  update = function(s, e) if e.type == 'tick' then s.ticks = s.ticks + 1 print('app tick') end end,
  tick = function() return 100 end,
}
""")
            env = dict(os.environ, JV_FILES_DIR=str(files), JV_KEY_FILE=str(root / 'key'),
                       JV_IP_DELAY_MS='6000', ASAN_OPTIONS='detect_leaks=0')
            run = subprocess.run([str(SIM), '127.0.0.1', '1', '-', '4'],
                                 env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertGreaterEqual(run.stderr.count('app tick'), 30)
            rects = [tuple(map(int, line.split()[2:6])) for line in run.stdout.splitlines() if line.startswith('SCREEN ')]
            # After the first whole screen (and the status pill above the square), only the digits.
            digits = [r for r in rects if r != (0, 0, 360, 360) and r[3] > 40]
            self.assertTrue(2 <= len(digits) <= 5, run.stdout)
            for x0, y0, x1, y1 in digits:
                self.assertTrue(x1 - x0 <= 80 and y1 - y0 <= 90, run.stdout)
            print(f'A ticking app repainted {len(digits)} small rectangles in 4 s.')


if __name__ == '__main__':
    unittest.main()
