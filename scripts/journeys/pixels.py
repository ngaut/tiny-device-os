"""Recognize shared UI labels from real RGB565 pixels using the badge's fonts."""

from array import array
import ctypes as ct
from functools import lru_cache
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
MAIN = ROOT / "firmware/ear-voice/main"
PALETTE = {
    key: int(rgb, 16)
    for key, rgb in re.findall(
        r"(\w+)\s*=\s*0x([0-9a-f]{6})",
        re.search(r"theme\.colors = \{(.*?)\}", (ROOT / "badge_scripts/lib/theme.lua").read_text(), re.S).group(1),
    )
}


def color(name):
    rgb = PALETTE[name]
    return ((rgb >> 8) & 0xF800) | ((rgb >> 5) & 0x7E0) | ((rgb >> 3) & 31)


def crop(screen, x, y, w, h):
    return b"".join(screen[720 * j + 2 * x : 720 * j + 2 * (x + w)] for j in range(y, y + h))


class Value(str):
    """A value as pen.lua draws one (pen.value): digits in cells as wide as the widest digit, each glyph
    centred in its cell, other characters at their own width."""


class Labels:
    def __init__(self, tmp):
        path = Path(tmp) / "text.so"
        subprocess.run(
            [
                "cc",
                "-shared",
                "-fPIC",
                "-ffp-contract=off",
                "-O1",
                f"-I{MAIN.parents[1] / 'common' / 'badge_script' / 'include'}",   # (badge_raster.h: the key colour)
                str(MAIN / "text.c"),
                *map(str, sorted((MAIN / "fonts").glob("*.c"))),
                "-lm",
                "-o",
                str(path),
            ],
            check=True,
        )
        self.draw = ct.CDLL(str(path)).text_draw          # (fb, stride, clip[4], x, y, text, rgb, size)
        self.draw.argtypes = [ct.c_void_p, ct.c_int, ct.c_void_p, ct.c_int, ct.c_int, ct.c_char_p, ct.c_uint, ct.c_int]

    def width(self, text, size):
        return self.draw(None, 0, None, 0, 0, text.encode(), 0, size)

    @lru_cache(maxsize=256, typed=True)
    def pattern(self, word, size, fg, bg):
        if isinstance(word, Value):
            digit = max(self.width(str(d), size) for d in range(10))
            cells = [(c, digit if c.isdigit() else self.width(c, size)) for c in word]
            w = sum(cell for _, cell in cells) + 4
        else:
            w = self.width(word, size) + 4
        h = size * 2
        base = color(bg)
        pixels = array("H", [base]) * (w * h)
        clip = (ct.c_int * 4)(0, 0, w, h)
        if isinstance(word, Value):
            pen = 2
            for c, cell in cells:
                if c != " ":
                    own = self.width(c, size)
                    self.draw(pixels.buffer_info()[0], w, clip, pen + (cell - own) // 2, 0, c.encode(), PALETTE[fg], size)
                pen += cell
        else:
            self.draw(pixels.buffer_info()[0], w, clip, 2, 0, word.encode(), PALETTE[fg], size)
        ink = [i for i, v in enumerate(pixels) if v != base]
        if not ink:
            raise ValueError("Empty label pattern")
        left, right = min(i % w for i in ink), max(i % w for i in ink) + 1
        if sys.byteorder == "little":
            pixels.byteswap()
        rows = [
            pixels[y * w + left : y * w + right].tobytes()
            for y in range(ink[0] // w, ink[-1] // w + 1)
        ]
        return rows, max(range(len(rows)), key=lambda i: len(set(rows[i])))

    def find(self, screen, word, size=16, fg="ink", bg="bg", *, band=(0, 360)):
        """Return the unique label centre or None. Match every row, including holes."""
        rows, anchor = self.pattern(word, size, fg, bg)
        match = None
        pos = band[0] * 720
        while True:
            i = screen.find(rows[anchor], pos, band[1] * 720)
            if i < 0:
                return match
            pos = i + 1
            start = i - anchor * 720
            if i % 2 or start < 0 or start % 720 + len(rows[0]) > 720:
                continue
            if all(screen.startswith(row, start + 720 * k) for k, row in enumerate(rows)):
                if match is not None:
                    raise ValueError("Ambiguous screen label: " + word)
                match = (start % 720 // 2 + len(rows[0]) // 4, start // 720 + len(rows) // 2)
