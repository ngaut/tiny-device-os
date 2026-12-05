"""Bake the shared Lua halo's symmetric, dithered mask. No runtime trigonometry."""
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
START = "-- BEGIN GENERATED HALO MASK"
END = "-- END GENERATED HALO MASK"
# Printable bytes keep the Lua source small. Exclude long-string delimiters.
ALPHABET = ''.join(chr(n) for n in range(33, 127) if chr(n) not in '[]')[:80]
BAYER = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))


def source():
    rows = []
    for y in range(178):
        dy = y + .5
        first = max(0, math.ceil(math.sqrt(max(0, 150**2 - dy**2)) - .5))
        last = math.floor(math.sqrt(178**2 - dy**2) - .5)
        pixels = []
        for x in range(first, last + 1):
            radius = math.hypot(x + .5, dy)
            light = math.cos((radius - 164) * math.pi / 28) ** 2
            shade = min(15, int(light * 15 + (BAYER[y % 4][x % 4] + .5) / 16))
            angle = math.atan2(x + .5, dy) * 8 / math.pi
            hue = min(4, int(angle + (BAYER[(y + 1) % 4][(x + 2) % 4] + .5) / 16))
            pixels.append(ALPHABET[hue * 16 + shade])
        rows.append(f'    {{{first},[[{"".join(pixels)}]]}},')
    return '\n'.join([START, 'local function halo_mask()', '  return {', *rows,
                      '  }', 'end', END])


if __name__ == '__main__':
    path = ROOT / 'badge_scripts/lib/display.lua'
    text = path.read_text()
    a, b = text.index(START), text.index(END) + len(END)
    path.write_text(text[:a] + source() + text[b:])
