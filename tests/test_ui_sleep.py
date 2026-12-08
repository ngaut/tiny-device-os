"""Install the real UI while asleep, then wake through the actual runtime input path."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.update_badge_ui import LIB,NAMES,package
from scripts.checkout_tmp import SIM  # noqa: E402 (this checkout's simulator)

class UiSleep(unittest.TestCase):
    def exercise(self,wake,sleep=True,app=False,update=True):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);files=root/'files';files.mkdir();initial=root/'initial';initial.mkdir()
            for name in NAMES:
                code=(LIB/(name+'.lua')).read_bytes()
                if name=='shell':code+=b"\nafter(200,function() sys('backlight',20) end)\n"
                (initial/(name+'.lua')).write_bytes(code)
            (files/'.system-ui').write_bytes(package(initial))
            blob=package();(files/'.update').write_bytes(blob)
            original="face('happy') show('Keep me')\n"
            if app:(root/'key.lua').write_text(original)
            env=dict(os.environ,JV_FILES_DIR=str(files),JV_KEY_FILE=str(root/'key'),
                     JV_UI_UPDATE_AT='900',JV_UI_UPDATE_HASH=hashlib.sha256(blob).hexdigest(),
                     JV_IP_DELAY_MS='6000',ASAN_OPTIONS='detect_leaks=0',**wake)
            if sleep:env['JV_STANDBY_AT']='450'
            if not update:env.pop('JV_UI_UPDATE_AT')
            run=subprocess.run([str(SIM),'127.0.0.1','1','-','3'],env=env,capture_output=True,text=True,timeout=8)
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertNotIn('runtime error:',run.stderr)
            self.assertNotIn('AddressSanitizer',run.stderr)
            marker='UI_UPDATE 1' if update else 'STANDBY'
            self.assertIn(marker,run.stdout,run.stdout+run.stderr)
            before,after=run.stdout.split(marker,1)
            if not update:
                self.assertIn('BRIGHTNESS 0',after)
                sleeping,after=after.split('KEY ',1)
                before+=sleeping
                after='KEY '+after
            self.assertIn('BRIGHTNESS 20',before)
            if sleep:
                self.assertIn('BRIGHTNESS 0',before)
                marker='VOICE_WAKE' if 'JV_WAKE_AT' in wake else 'TAP ' if 'JV_TAPS' in wake else 'KEY '
                self.assertIn(marker,after,after)
                self.assertNotIn('BRIGHTNESS 20',after.split(marker)[0], 'UI reload woke a sleeping screen')
                self.assertIn('BRIGHTNESS 20',after,'Wake failed to restore the native saved brightness: '+run.stdout+run.stderr)
            self.assertNotIn('BRIGHTNESS 0',after,'The wake went straight back to black')
            if sleep:   # the Mac's Cloud relay sleeps and wakes on these lines (usb_bridge.RestGate)
                log=run.stdout+run.stderr
                self.assertIn('standby: screen off',log)
                self.assertIn('standby: screen on',log.split('standby: screen off',1)[1])
            if app:self.assertEqual((root/'key.lua').read_text(),original)

    def test_key_wakes_after_asleep_ui_update(self):self.exercise({'JV_KEYS':'1600:80'})
    def test_key_wakes_after_sleep_without_update(self):self.exercise({'JV_KEYS':'1600:80'},update=False)
    def test_touch_wakes_after_asleep_ui_update(self):self.exercise({'JV_TAPS':'1600@120:120'})
    def test_voice_wakes_after_asleep_ui_update(self):self.exercise({'JV_WAKE_AT':'1600'})
    def test_awake_ui_update_preserves_brightness(self):self.exercise({},sleep=False)
    def test_app_state_replay_does_not_wake_ui_update(self):self.exercise({'JV_KEYS':'1600:80'},app=True)

if __name__=='__main__':unittest.main()
