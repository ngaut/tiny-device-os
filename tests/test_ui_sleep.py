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
from scripts.journeys.simulator import JarvisApp  # noqa: E402 (a Kept Jarvis app that starts at boot)

class UiSleep(unittest.TestCase):
    def exercise(self,wake,sleep=True,app=False,update=True):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);files=root/'files';files.mkdir();initial=root/'initial';initial.mkdir()
            for name in NAMES:
                code=(LIB/(name+'.lua')).read_bytes()
                if name=='shell':code+=b"\nrt.after(200,function() use('prefs').set_light(20) end)\n"   # the wearer picks Low
                (initial/(name+'.lua')).write_bytes(code)
            (files/'.system-ui').write_bytes(package(initial))
            blob=package();(files/'.update').write_bytes(blob)
            # An app whose line (its show, replayed to the shell as app state) must not wake the screen.
            original=("local ui=use 'ui' ui.app{view=function() return ui.page{ui.title 'Keep me'} end,"
                      "update=function(s,e,fx) if e.type=='start' then fx.show('Keep me') end end}\n")
            if app:JarvisApp(files).write_text(original)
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
                self.assertIn('BRIGHTNESS 20',after,'Wake failed to restore the kept brightness: '+run.stdout+run.stderr)
            self.assertNotIn('BRIGHTNESS 0',after,'The wake went straight back to black')
            if sleep:   # the Mac's Cloud relay sleeps and wakes on these lines (usb_bridge.RestGate)
                log=run.stdout+run.stderr
                self.assertIn('standby: screen off',log)
                self.assertIn('standby: screen on',log.split('standby: screen off',1)[1])
            if app:self.assertEqual(JarvisApp(files).read_text(),original)

    def test_kept_settings_return_at_start(self):
        """The shell's store from an earlier boot: its brightness lights the badge (prefs.restore)."""
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);files=root/'files';files.mkdir()
            (files/'.system-ui').write_bytes(package())
            (files/'.state-shell').write_bytes(b'\x05\x02\x00light35\x07\x01\x00replies0')
            env=dict(os.environ,JV_FILES_DIR=str(files),JV_KEY_FILE=str(root/'key'),JV_IP_DELAY_MS='6000',
                     ASAN_OPTIONS='detect_leaks=0')
            run=subprocess.run([str(SIM),'127.0.0.1','1','-','2'],env=env,capture_output=True,text=True,timeout=8)
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertIn('BRIGHTNESS 35',run.stdout,run.stdout+run.stderr)
            self.assertNotIn('BRIGHTNESS 60',run.stdout)

    def test_app_frames_stop_at_rest(self):
        """The shell sets a showing app's frame rate: none while the screen rests, back on wake."""
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);files=root/'files';files.mkdir()
            (files/'.system-ui').write_bytes(package())
            JarvisApp(files).write_text("local ui=use 'ui' local n=0 ui.app{tick=function() return 'frame' end,"
                                        "view=function() return ui.page{ui.title 'Frames'} end,"
                                        "update=function(s,e) if e.type=='frame' then n=n+1 print('APPFRAME '..n) end end}\n")
            env=dict(os.environ,JV_FILES_DIR=str(files),JV_KEY_FILE=str(root/'key'),JV_IP_DELAY_MS='6000',
                     JV_STANDBY_AT='1200',JV_KEYS='2600:80',ASAN_OPTIONS='detect_leaks=0')
            run=subprocess.run([str(SIM),'127.0.0.1','1','-','4'],env=env,stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT,text=True,timeout=10)
            self.assertEqual(run.returncode,0,run.stdout)
            log=run.stdout
            self.assertIn('standby: screen off',log,log)
            before,rest=log.split('standby: screen off',1)
            self.assertIn('standby: screen on',rest,log)
            asleep,after=rest.split('standby: screen on',1)
            self.assertGreater(before.count('APPFRAME'),5,log)
            self.assertLessEqual(asleep.count('APPFRAME'),1,'The app drew while the screen rested')
            self.assertGreater(after.count('APPFRAME'),5,'App frames did not return on wake')

    def test_app_light_waits_for_the_lit_screen(self):
        """An app's brightness() is the shell's to apply: lit at once while awake, not while the screen rests
        (a UI reload replays it then), and back at the app's level, not the wearer's, on wake. A fade's steps
        within one tick reach the shell as its last level."""
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);files=root/'files';files.mkdir()
            (files/'.system-ui').write_bytes(package())
            blob=package();(files/'.update').write_bytes(blob)
            JarvisApp(files).write_text("local ui=use 'ui' ui.app{view=function() return ui.page{ui.title 'Dim'} end,"
                                        "update=function(s,e) if e.type=='start' then for i=10,99 do brightness(i) end brightness(45) end end}\n")
            env=dict(os.environ,JV_FILES_DIR=str(files),JV_KEY_FILE=str(root/'key'),JV_IP_DELAY_MS='6000',
                     JV_STANDBY_AT='1200',JV_UI_UPDATE_AT='1800',JV_UI_UPDATE_HASH=hashlib.sha256(blob).hexdigest(),
                     JV_KEYS='2800:80',ASAN_OPTIONS='detect_leaks=0')
            run=subprocess.run([str(SIM),'127.0.0.1','1','-','4'],env=env,stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT,text=True,timeout=10)
            self.assertEqual(run.returncode,0,run.stdout)
            log=run.stdout
            self.assertNotIn('AddressSanitizer',log)
            awake,rest=log.split('standby: screen off',1)
            self.assertIn('BRIGHTNESS 45',awake,log)
            self.assertNotIn('BRIGHTNESS 99',awake,'Every step of a fade reached the shell')
            asleep,woken=rest.split('KEY ',1)          # (the shell prints "screen on" after it lights)
            self.assertIn('UI_UPDATE 1',asleep,log)
            self.assertNotRegex(asleep,r'BRIGHTNESS [1-9]','A resting screen was lit')
            self.assertIn('BRIGHTNESS 45',woken,log)
            self.assertNotIn('BRIGHTNESS 60',woken,'The wake ignored the app\'s level')

    def test_the_touch_that_wakes_only_wakes(self):
        """A press the screen went dark under never got its release; the touch that wakes the screen next
        must not carry it on (a pull from the top it began would open Quick controls)."""
        from types import SimpleNamespace
        import time
        from scripts.journeys.simulator import Disposable

        def drag_after(dark):
            with tempfile.TemporaryDirectory() as tmp:
                r = Disposable(SimpleNamespace(screens=False, settings=False), Path(tmp), tmp)
                r.seed()
                with r.boot():
                    time.sleep(1)
                    r.c.command("home")
                    time.sleep(0.3)
                    r.c.command("pointer 1 180 10")            # a press at the top, never released
                    if dark:
                        r.c.command("sleep")
                        time.sleep(0.5)
                    for y in (10, 100, 200, 300):             # the next contact: a drag down from the top
                        r.c.command(f"pointer {1 if y == 10 else 2} 180 {y}")
                        time.sleep(0.05)
                    r.c.command("pointer 0 180 300")
                    time.sleep(0.6)
                    return r.c.status()["panel"]
        self.assertTrue(drag_after(dark=False), "awake, that drag opens Quick controls")
        self.assertFalse(drag_after(dark=True), "the waking drag carried on the press from before the dark")

    def test_key_wakes_after_asleep_ui_update(self):self.exercise({'JV_KEYS':'1600:80'})
    def test_key_wakes_after_sleep_without_update(self):self.exercise({'JV_KEYS':'1600:80'},update=False)
    def test_touch_wakes_after_asleep_ui_update(self):self.exercise({'JV_TAPS':'1600@120:120'})
    def test_voice_wakes_after_asleep_ui_update(self):self.exercise({'JV_WAKE_AT':'1600'})
    def test_awake_ui_update_preserves_brightness(self):self.exercise({},sleep=False)
    def test_app_state_replay_does_not_wake_ui_update(self):self.exercise({'JV_KEYS':'1600:80'},app=True)

if __name__=='__main__':unittest.main()
