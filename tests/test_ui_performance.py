"""Count real shell callbacks, then operate the same UI at its lower cadence."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

from scripts.update_badge_ui import LIB, NAMES, package
from scripts.checkout_tmp import SIM  # noqa: E402 (this checkout's simulator)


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
local native=sys
sys=function(op,...)
  if op=='wifi' then return {status='offline',networks={},nearby={{ssid='Test',open=true,rssi=-65}}} end
  return native(op,...)
end
local w=wifi                   -- the shell's own panel: it loads wifi.lua on first use
local draw,callbacks=w.draw,0
w.draw=function(...) callbacks=callbacks+1 return draw(...) end
after(250,function() w.open() end)
after(1000,function() callbacks=0 end)
after(2000,function() print('wifi_callbacks',callbacks) end)
after(2600,function() assert(not w.active(),'Close missed its first tap') print('wifi_closed') end)
""")
            (files / '.system-ui').write_bytes(package(ui))
            original = "every(100,function() print('app tick') end)\n"
            (root / 'key.lua').write_text(original)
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
            self.assertGreaterEqual(run.stderr.count('app tick'), 24)
            self.assertEqual((root / 'key.lua').read_text(), original)
            print(f'Wi-Fi: {count} callbacks/second; one Close tap worked; app timers kept running.')


if __name__ == '__main__':
    unittest.main()
