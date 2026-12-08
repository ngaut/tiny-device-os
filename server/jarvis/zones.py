"""display.zones, the badge's screen contract (badge_scripts/lib/display.lua), read rather than
copied: the app guide and the tests quote these numbers. Full-screen pixels."""
from pathlib import Path
import re

DISPLAY = Path(__file__).resolve().parents[2] / "badge_scripts/lib/display.lua"


def load(path=DISPLAY):
    text = Path(path).read_text()
    body = re.sub(r"--[^\n]*", "", re.search(r"C\.zones=\{(.*?)\n\}", text, re.S).group(1))
    return {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", body)}


ZONES = load()
