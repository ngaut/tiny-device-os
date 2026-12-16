"""Test real font data and pixels, rather than assuming strings imply glyph coverage."""
from pathlib import Path
import os
import re
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
FONT=ROOT/'firmware/ear-voice/main/fonts'


class Text(unittest.TestCase):
    def test_manifest_matches_real_glyphs(self):
        have={int(cp,16) for name in ('badge_zh16','si_yuan_black_icon_16')
              for cp in re.findall(r'/\* U\+([0-9A-F]{4,6}) ',(FONT/(name+'.c')).read_text())}
        manifest=(ROOT/'server/jarvis/data/badge_builtin16.txt').read_text().rstrip('\n')
        self.assertEqual(set(map(ord,manifest)),{cp for cp in have if cp>126})
        self.assertEqual(len(manifest),len(set(manifest)))
        self.assertGreater(len(manifest),40000)
        self.assertTrue(any(cp>65535 for cp in have))

    def test_native_rendering(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe=Path(tmp)/'text'
            subprocess.run(['cc','-O1','-g','-Wall','-Wextra','-Wno-unused-parameter',
                            '-fsanitize=address,undefined','-I'+str(FONT.parent),
                    '-I'+str(ROOT/'firmware/common/badge_script/include'),       # (badge_raster.h: the key colour)
                            str(ROOT/'firmware/ear-voice/tests/host/test_text.c'),
                            *[str(FONT/(name+'.c')) for name in ('badge_zh16','si_yuan_black_icon_16','lv_font_montserrat_32')],
                            '-o',str(exe)],check=True)
            subprocess.run([str(exe),str(ROOT/'server/jarvis/data/badge_builtin16.txt')],
                           check=True,env=dict(os.environ,ASAN_OPTIONS='detect_leaks=0'))


if __name__=='__main__':unittest.main()
