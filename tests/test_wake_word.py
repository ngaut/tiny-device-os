"""Hands-free endpoint bounds, model packaging and screen-off restoration."""
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1] / "server"))

from scripts.pack_wake_model import pack
from scripts.update_badge_ui import package, LIB, NAMES
from scripts.checkout_tmp import SIM  # noqa: E402 (this checkout's simulator)
from scripts.journeys.simulator import JarvisApp  # noqa: E402 (a Kept Jarvis app that starts at boot)

ROOT = Path(__file__).resolve().parents[1]


class WakeWordTests(unittest.TestCase):
    def test_endpoint_bounds(self):
        with tempfile.TemporaryDirectory() as d:
            exe = str(Path(d) / 'endpoint')
            subprocess.run(['cc', '-Wall', '-Wextra', '-Werror',
                            str(ROOT / 'firmware/ear-voice/tests/host/test_wake_session.c'),
                            '-o', exe], check=True)
            subprocess.run([exe], check=True)

    def test_model_rests_through_quiet(self):
        """wake_gate.h: WakeNet runs around sound and hears the lead-in kept while it rested."""
        with tempfile.TemporaryDirectory() as d:
            exe = str(Path(d) / 'gate')
            subprocess.run(['cc', '-Wall', '-Wextra', '-Werror',
                            str(ROOT / 'firmware/ear-voice/tests/host/test_wake_gate.c'), '-o', exe], check=True)
            subprocess.run([exe], check=True)

    def test_input_gain_raises_soft_speech_and_spares_loud(self):
        """wake_gain.h: WakeNet's input at 4x for soft speech, less for loud, never clipped by it."""
        with tempfile.TemporaryDirectory() as d:
            exe = str(Path(d) / 'gain')
            subprocess.run(['cc', '-Wall', '-Wextra', '-Werror',
                            str(ROOT / 'firmware/ear-voice/tests/host/test_wake_gain.c'), '-o', exe], check=True)
            subprocess.run([exe], check=True)

    def test_silent_check_fixture(self):
        """wake_check: clips at the badge's real levels, over noise, apart by more than the cooldown."""
        from scripts import wake_check
        clip = wake_check.at_level([0, 1000, -4000, 2000], 700)
        self.assertEqual(max(abs(x) for x in clip), 700)
        pcm = wake_check.fixture([clip, clip])
        n = len(pcm) // 2
        rate = wake_check.RATE
        self.assertEqual(n, rate * wake_check.LEAD_MS // 1000 + 2 * (4 + rate * wake_check.GAP_MS // 1000))
        self.assertGreater(wake_check.GAP_MS, 1500)                     # (the detector's cooldown)
        self.assertEqual(wake_check.SETTINGS["auto-gain"], {"gain_q8": 0, "threshold_milli": 0, "gate": 1,
                                                            "above_x10": 0})      # (what it leaves: the default)
        for s in wake_check.SETTINGS.values():                          # (the fields wake.tune reads)
            self.assertLessEqual(set(s), {"gain_q8", "threshold_milli", "gate", "above_x10"})

    def test_follow_up_needs_lasting_speech_right_after_an_answer(self):
        """wake_follow.h: words right after an answer start a turn; quiet, noise or later words do not."""
        with tempfile.TemporaryDirectory() as d:
            exe = str(Path(d) / 'follow')
            subprocess.run(['cc', '-Wall', '-Wextra', '-Werror',
                            str(ROOT / 'firmware/ear-voice/tests/host/test_wake_follow.c'), '-o', exe], check=True)
            subprocess.run([exe], check=True)

    def test_going_on_needs_lasting_speech_right_after_the_pause(self):
        """wake_go_on.h: words carrying on after a pause, while Jarvis decides, start a turn; a cough, words
        once it answered or words begun late (someone else talking) do not."""
        with tempfile.TemporaryDirectory() as d:
            exe = str(Path(d) / 'go_on')
            subprocess.run(['cc', '-Wall', '-Wextra', '-Werror',
                            str(ROOT / 'firmware/ear-voice/tests/host/test_wake_go_on.c'), '-o', exe], check=True)
            subprocess.run([exe], check=True)

    def test_a_hands_free_turn_records_ends_and_starts_again_without_the_name(self):
        """wake_turn.h: a turn ends on its pause; words while Jarvis decides go on from it; after a reply that
        waits, words start a follow-up; a cut or timed-out turn has nothing going on after it."""
        with tempfile.TemporaryDirectory() as d:
            exe = str(Path(d) / 'turn')
            subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                            str(ROOT / 'firmware/ear-voice/tests/host/test_wake_turn.c'), '-o', exe], check=True)
            subprocess.run([exe], check=True)

    def test_model_offsets(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            folder = root / 'model/wakenet_model/wn9_jarvis_tts'
            folder.mkdir(parents=True)
            parts = {'_MODEL_INFO_': b'metadata', 'wn9_index': b'index', 'wn9_data': bytes(range(256))}
            for name, data in parts.items():
                (folder / name).write_bytes(data)
            blob = pack(root)
            count, model, files = struct.unpack_from('<I32sI', blob)
            self.assertEqual((count, model.rstrip(b'\0'), files), (1, b'wn9_jarvis_tts', 3))
            for i, (name, data) in enumerate(parts.items()):
                entry, offset, size = struct.unpack_from('<32sII', blob, 40 + 40 * i)
                self.assertEqual(entry.rstrip(b'\0').decode(), name)
                self.assertEqual(blob[offset:offset + size], data)
            self.assertEqual(offset + size, len(blob))

    def test_voice_wake_restores_screen_and_keeps_app(self):
        self.assertTrue(SIM.exists(), 'Run firmware/ear-voice/tests/host/build.sh first')
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            files = root / 'files'
            files.mkdir()
            lib=root/'ui';lib.mkdir()
            for name in NAMES:
                (lib/(name+'.lua')).write_bytes((LIB/(name+'.lua')).read_bytes())
            with (lib / 'shell.lua').open('a') as f:
                f.write("\nrt.after(400,function() assert(rt.sys('wake_word')) use('prefs').set_light(40) end)\n")
            (files/'.system-ui').write_bytes(package(lib))
            source = ("local ui = use 'ui' ui.app{view = function() return ui.page{ui.title 'Ticks'} end, "
                      "update = function(s, e) if e.type == 'tick' then print('app tick ' .. e.now) end end, "
                      "tick = function() return 100 end}\n")
            JarvisApp(files).write_text(source)
            env = dict(os.environ, JV_FILES_DIR=str(files), JV_KEY_FILE=str(root / 'key'),
                       JV_IP_DELAY_MS='5000', JV_WAKE_READY='1', JV_STANDBY_AT='1000',
                       JV_WAKE_AT='2000', JV_HOME_AT='', JV_TAPS='', JV_KEYS='', JV_FINGERS='',
                       ASAN_OPTIONS='detect_leaks=0')
            for name in ('JV_HOME_AT', 'JV_TAPS', 'JV_KEYS', 'JV_FINGERS'):
                env.pop(name, None)
            run = subprocess.run([str(SIM), '127.0.0.1', '1', '-', '3'],
                                 capture_output=True, text=True, check=True, timeout=10, env=env)
            self.assertNotIn('runtime error', run.stderr)
            self.assertIn('BRIGHTNESS 0', run.stdout, run.stdout + run.stderr)
            dark = run.stdout.index('BRIGHTNESS 0')
            wake = run.stdout.index('VOICE_WAKE')
            self.assertLess(dark, wake)
            self.assertNotIn('BRIGHTNESS', run.stdout[dark + len('BRIGHTNESS 0'):wake])
            self.assertIn('BRIGHTNESS 40', run.stdout[wake:])
            self.assertGreater(run.stderr.count('app tick'), 18)
            self.assertEqual(JarvisApp(files).read_text(), source)

    def test_voice_ring_preserves_app_and_clears(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); files=root/'files'; files.mkdir()
            (files/'.system-ui').write_bytes(package())
            source=("local ui=use 'ui' ui.app{full=true,view=function() return ui.canvas{draw=function() gfx.clear(0x00ff00) end} end,"
                    "update=function(s,e) if e.type=='tap' then print('app tapped') end end}")
            JarvisApp(files).write_text(source)
            env=dict(os.environ,JV_FILES_DIR=str(files),JV_KEY_FILE=str(root/'key'),
                     JV_IP_DELAY_MS='6000',JV_WAKE_READY='1',JV_WAKE_AT='600',
                     JV_VOICE_PHASES='1',JV_TAPS='1700@120:120',ASAN_OPTIONS='detect_leaks=0')
            for name in ('JV_HOME_AT','JV_STANDBY_AT','JV_KEYS','JV_FINGERS'):
                env.pop(name,None)
            for probe in ('180,180','180,5'):
                run=subprocess.run([str(SIM),'127.0.0.1','1','-','4'],
                    capture_output=True,text=True,check=True,timeout=10,env=dict(env,JV_PROBE=probe))
                self.assertNotIn('runtime error',run.stderr)
                self.assertIn('app tapped',run.stderr)
                active=run.stdout.split('VOICE_WAKE',1)[1].split('VOICE_PHASE 3',1)[0]
                pixels=[line.split()[-1] for line in active.splitlines() if line.startswith('SCREEN app+shell')]
                self.assertGreater(len(pixels),10,run.stdout+run.stderr)
                if probe=='180,180':
                    self.assertEqual(set(pixels),{'07e0'},'Voice obscured the app')
                else:
                    self.assertTrue(any(p!='07e0' for p in pixels),'No activity ring')
                    idle=run.stdout.split('VOICE_PHASE 3',1)[1]
                    self.assertIn('07e0',idle,'Ring was not cleared')
                self.assertEqual(JarvisApp(files).read_text(),source)


if __name__ == '__main__':
    unittest.main()
