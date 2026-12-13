"""Assert actual rendered pixels, not just successful preview/cache requests."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from scripts.update_badge_ui import package, LIB, NAMES
from scripts.checkout_tmp import SIM  # noqa: E402 (this checkout's simulator)
from scripts.journeys.simulator import JarvisApp  # noqa: E402 (a Kept Jarvis app that starts at boot)


class PreviewPixels(unittest.TestCase):
    def exercise(self, full=False, shapes=False):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); files=root/'files'; files.mkdir(); lib=root/'lib'; lib.mkdir()
            for name in NAMES:
                code=(LIB/(name+'.lua')).read_bytes()
                if name=='shell':
                    # Forget the shown scene, so the grid is painted whole a second time (the cached path).
                    code+=b"\nrt.after(1800,function() gfx.scene(nil) end)\n"
                    # Stress the native/Lua boundary even though system panels normally use a compact
                    # status indicator instead of a rim: the glow is a canvas over the tiles, repainted
                    # with everything under it each time it moves.
                    code+=(b"local view=apps.view\n"
                           b"apps.view=function() local nodes=view() if nodes then "
                           b"for _,n in ipairs(C.build(C.voice_ring,'listening',now())) do nodes[#nodes+1]=n end end "
                           b"return nodes end\n")
                    if full: code+=b"rt.after(2100,function() apps.tap(1,600) apps.tap('preview') end)\n"
                (lib/(name+'.lua')).write_bytes(code)
            (files/'.system-ui').write_bytes(package(lib))
            # A canvas the app paints itself, or the same green as a shape of the ui library.
            source=("local ui=use 'ui' ui.app{view=function() return ui.canvas{w=240,h=240,"
                    "draw=function() gfx.clear(0x00ff00) end} end}")
            if shapes: source=("local ui=use 'ui' ui.app{view=function() return ui.group{w=240,h=240,"
                               "ui.rect{x=0,y=0,w=240,h=240,color=0x00ff00}} end}")
            saved=JarvisApp(files);saved.write_text(source)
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
    def test_shapes_app_has_preview(self):self.exercise(shapes=True)


if __name__=='__main__':unittest.main()
