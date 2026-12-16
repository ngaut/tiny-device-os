"""The badge's text and colours: what its font draws, how wide a text is, the kernel's named colours,
and the checks every screen field's text and numbers pass.
"""
import re
from pathlib import Path

BADGE_GLYPHS = frozenset((Path(__file__).resolve().parents[2] / "data" / "badge_builtin16.txt")
                         .read_text(encoding="utf-8").rstrip("\n"))


def undrawable(text):
    return sorted({c for c in text if not (" " <= c <= "~") and c not in BADGE_GLYPHS})


def units(s):
    """How wide text is on the badge: a letter 1 (8 px), a Chinese character 2 (16 px)."""
    return sum(1 if ord(c) < 128 else 2 for c in s)

# ---------------------------------------------------------------- colours
# The kernel's named colours (badge_script.c, COLORS): a screen's colours go to the badge as numbers.
RGB = {"white": 0xffffff, "red": 0xff3b30, "green": 0x34c759, "blue": 0x0a84ff, "yellow": 0xffd60a,
       "orange": 0xff9f0a, "cyan": 0x64d2ff, "magenta": 0xff2d92, "purple": 0xbf5af2, "pink": 0xff6b9a,
       "gray": 0x8e8e93, "black": 0x000000}


def color_of(v, what):
    """A colour the badge draws: a kernel name or "#rrggbb", as 0xrrggbb (raises ValueError)."""
    if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 0xffffff:
        return v                    # (already a number: a screen shown before, kept)
    if isinstance(v, str):
        v = v.strip().lower()
        if v in RGB:
            return RGB[v]
        if re.fullmatch(r"#[0-9a-f]{6}", v):
            return int(v[1:], 16)
    raise ValueError(f"{what}: a colour is {', '.join(RGB)} or \"#rrggbb\"")


def clip(text, most):
    """text shortened to at most `most` units, ending "..." when cut (for Jarvis's own words, never the model's)."""
    text = " ".join(str(text).split())
    if units(text) <= most:
        return text
    while text and units(text) > most - 3:
        text = text[:-1]
    return text.rstrip() + "..."


def _num(v, what, lo, hi):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi or v != v:
        raise ValueError(f"{what} is a number from {lo} to {hi}")
    return v


def _text(v, what, most, lines=False):
    """Text the badge can draw, at most `most` units (a letter 1, a Chinese character 2); lines: its
    line breaks are kept (a text or a note)."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        v = f"{v:g}"
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{what} needs text")
    v = "\n".join(" ".join(line.split()) for line in v.strip().splitlines()) if lines else " ".join(v.split())
    if units(v) > most:
        raise ValueError(f"{what} is too long ({units(v)} of {most}; a Chinese character counts 2): shorten it: {v[:40]!r}")
    bad = undrawable(v.replace("\n", ""))
    if bad:
        raise ValueError(f"{what}: the badge's font cannot draw {''.join(bad[:12])}: say it with other words")
    return v
