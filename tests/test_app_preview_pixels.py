"""Assert actual rendered pixels, not just successful preview/cache requests."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from scripts.update_badge_ui import package, LIB, NAMES
from scripts.checkout_tmp import SIM  # noqa: E402 (this checkout's simulator)


class PreviewPixels(unittest.TestCase):
    def exercise(self, full=False, shared=False):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); files=root/'files'; files.mkdir(); lib=root/'lib'; lib.mkdir()
            for name in NAMES:
                code=(LIB/(name+'.lua')).read_bytes()
                if name=='shell':
                    # Force a second full grid paint to exercise the cached path.
                    code+=b"\nafter(1800,function() apps.draw(true) end)\n"
                    # Stress the native/Lua boundary even though system panels
                    # normally use a compact status indicator instead of a rim.
                    code+=b"every(125,function() if apps.active() then C.compose(function() C.voice_ring('listening',now()) end) end)\n"
                    if full: code+=b"after(2100,function() apps.tap(1,600) apps.tap('preview') end)\n"
                (lib/(name+'.lua')).write_bytes(code)
            (files/'.system-ui').write_bytes(package(lib))
            source="gfx.clear(0x00ff00) gfx.present()"
            if shared: source="local d=use 'display' d.render('test',function() gfx.clear(0x00ff00) end)"
            saved=root/'key.lua';saved.write_text(source)
            env=dict(os.environ,JV_FILES_DIR=str(files),JV_KEY_FILE=str(root/'key'),
                     JV_IP_DELAY_MS='6000',JV_PROBE='100,130',JV_HOME_AT='300',
                     JV_FINGERS='600:1:120:270,750:2:120:0,800:0:120:0',
                     ASAN_OPTIONS='detect_leaks=0')
            run=subprocess.run([str(SIM),'127.0.0.1','1','-','3'],env=env,
                               text=True,capture_output=True,timeout=8)
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertNotIn('runtime error:',run.stderr)
            self.assertNotIn('AddressSanitizer',run.stderr)
            pixels=[line.split()[-1] for line in run.stdout.splitlines() if line.startswith('SCREEN ')]
            self.assertGreaterEqual(len(pixels),10)
            self.assertEqual(pixels[-5:],['07e0']*5,run.stdout+run.stderr)
            self.assertEqual(saved.read_text(),source)

    def test_cached_grid_and_status_ring_preserve_preview(self):self.exercise()
    def test_full_preview_and_status_ring_share_frame(self):self.exercise(full=True)
    def test_shared_display_app_has_preview(self):self.exercise(shared=True)


if __name__=='__main__':unittest.main()
