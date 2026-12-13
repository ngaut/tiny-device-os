"""Run the interactive board regression fixture through the production shell and input queue."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.update_badge_ui import package
from scripts.checkout_tmp import SIM  # noqa: E402 (this checkout's simulator)
from scripts.journeys.simulator import JarvisApp  # noqa: E402 (a Kept Jarvis app that starts at boot)

# The fixture's state after every tap, printed by a wrapper around its update: the selection, whose
# turn, the red pawn (piece 12, starting on row 3) and the black pawn (piece 28, row 6), the history.
REPORT = '''
local update=app.update
app.update=function(s,e,fx)
  update(s,e,fx)
  if e.type=='tap' or e.type=='double_tap' then
    local red,black=s.pieces[12],s.pieces[28]
    print(('xiangqi %s %d %d %d%s %d'):format(tostring(s.selected),s.turn,red.row,black.row,
      black.alive and '' or 'x',#s.history))
  end
end
ui.app(app)
'''


class ChessApp(unittest.TestCase):
    def test_select_move_capture_undo_and_illegal_move_through_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = root / 'files'
            files.mkdir()
            (files / '.system-ui').write_bytes(package())
            code = (Path(__file__).parent / 'fixtures/xiangqi.lua').read_text()
            self.assertEqual(code.count('ui.app{'), 1)
            JarvisApp(files).write_text(code.replace('ui.app{', 'local app={') + REPORT)
            # JV_FINGERS are on the 240 square (the journey pointer command takes screen pixels): the
            # board's points are at x0 + col * dx, y0 + row * dy (20, 36, 25, 17); Undo is 80..160, 196..236.
            col = lambda c: 20 + c * 25
            row = lambda r: 36 + r * 17
            undo = (120, 216)
            taps = [(700, col(0), row(3)), (1000, col(0), row(4)), (1300, col(0), row(6)),
                    (1600, col(0), row(5)), (1900, col(0), row(4)), (2200, col(0), row(5)),
                    (2500, *undo), (2800, col(0), row(4)), (3100, col(0), row(3)),
                    (3400, *undo), (3700, *undo)]
            fingers = ','.join(f'{t+dt}:{state}:{x}:{y}' for t, x, y in taps
                               for dt, state in ((0, 1), (40, 0)))
            env = dict(os.environ, JV_FILES_DIR=str(files), JV_KEY_FILE=str(root / 'key'),
                       JV_IP_DELAY_MS='6000', JV_FINGERS=fingers, ASAN_OPTIONS='detect_leaks=0')
            run = subprocess.run([str(SIM), '127.0.0.1', '1', '-', '4'],
                                 env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertNotIn('runtime error', run.stderr)
            seen = [line.split('xiangqi ', 1)[1] for line in (run.stdout + run.stderr).splitlines()
                    if 'xiangqi ' in line]
            self.assertEqual(seen, [
                '12 1 3 6 0',      # selected the red pawn
                'nil 2 4 6 1',     # red moved
                '28 2 4 6 1',      # selected the black pawn
                'nil 1 4 5 2',     # black moved
                '12 1 4 5 2',
                'nil 2 5 5x 3',    # captured
                'nil 1 4 5 2',     # undo the capture
                '12 1 4 5 2',
                '12 1 4 5 2',      # an illegal move (backwards) is rejected; the pawn stays selected
                'nil 2 4 6 1',
                'nil 1 3 6 0',     # a fresh board
            ], run.stdout + run.stderr)


if __name__ == '__main__':
    unittest.main()
