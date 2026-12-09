"""Run the interactive board regression fixture through the production shell and input queue."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.update_badge_ui import package
from scripts.checkout_tmp import SIM  # noqa: E402 (this checkout's simulator)


class ChessApp(unittest.TestCase):
    def test_select_move_capture_undo_and_illegal_move_through_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = root / 'files'
            files.mkdir()
            (files / '.system-ui').write_bytes(package())
            code = (Path(__file__).parent / 'fixtures/xiangqi.lua').read_text()
            code += '''
after(800,function() assert(selected==12) print('selected') end)
after(1100,function() assert(pieces[12].row==4 and turn==2) print('red moved') end)
after(1700,function() assert(pieces[28].row==5 and turn==1) print('black moved') end)
after(2300,function() assert(pieces[12].row==5 and not pieces[28].alive and turn==2) print('captured') end)
after(2600,function() assert(pieces[12].row==4 and pieces[28].alive and turn==1) print('undo capture') end)
after(3200,function() assert(pieces[12].row==4 and selected==12 and turn==1 and #history==2) print('illegal rejected') end)
after(3800,function() assert(pieces[12].row==3 and pieces[28].row==6 and turn==1 and #history==0) print('fresh board') end)
'''
            (root / 'key.lua').write_text(code)
            row = lambda r: round(20 + r * 160 / 9)                  # the fixture's y0 + row * dy
            taps = [(700,18,row(3)), (1000,18,row(4)), (1300,18,row(6)), (1600,18,row(5)),
                    (1900,18,row(4)), (2200,18,row(5)), (2500,120,222), (2800,18,row(4)),
                    (3100,18,row(3)), (3400,120,222), (3700,120,222)]
            fingers = ','.join(f'{t+dt}:{state}:{x}:{y}' for t,x,y in taps
                               for dt,state in ((0,1),(40,0)))
            env = dict(os.environ, JV_FILES_DIR=str(files), JV_KEY_FILE=str(root / 'key'),
                       JV_IP_DELAY_MS='6000', JV_FINGERS=fingers, ASAN_OPTIONS='detect_leaks=0')
            run = subprocess.run([str(SIM), '127.0.0.1', '1', '-', '4'],
                                 env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertNotIn('runtime error', run.stderr)
            for result in ('selected', 'red moved', 'black moved', 'captured',
                           'undo capture', 'illegal rejected', 'fresh board'):
                self.assertIn(result, run.stderr, run.stdout + run.stderr)


if __name__ == '__main__':
    unittest.main()
