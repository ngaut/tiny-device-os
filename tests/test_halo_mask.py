"""The generated halo covers its annulus without gaps or outlying spikes."""
import math
from pathlib import Path
import re
import unittest

from scripts.generate_halo_mask import source, START, END, ALPHABET
from scripts.update_badge_ui import package

ROOT = Path(__file__).resolve().parents[1]


class HaloMaskTests(unittest.TestCase):
    def test_generated_source_matches_library(self):
        text = (ROOT / 'badge_scripts/lib/halo.lua').read_text()
        self.assertEqual(text[text.index(START):text.index(END) + len(END)], source())
        package()                                        # (within the system UI's limits)

    def test_mask_covers_annulus_without_spikes(self):
        rows = re.findall(r'\{(\d+),\[\[(.*?)\]\]\}', source())
        self.assertEqual(len(rows), 178)
        for y, (left, mask) in enumerate(rows):
            left = int(left)
            self.assertTrue(set(mask) <= set(ALPHABET))
            for x in range(180):
                radius = math.hypot(x + .5, y + .5)
                self.assertEqual(left <= x < left + len(mask), 150 <= radius <= 178,
                                 f'Unexpected gap or spike at quadrant pixel {x},{y}')


if __name__ == '__main__':
    unittest.main()
