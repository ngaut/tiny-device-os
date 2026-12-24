"""badge_face: Jarvis's own face on Home, as the model styles it. The face is facekit's (badge_scripts/lib/
facekit.lua): a spec of colours, a background, eyes, a mouth, motion and how each mood looks, never code.
Its listening, thinking and speaking come from facekit's rules; the spec says how they look (listening
is the surprised mood, thinking the thinking one), so the model shapes how Jarvis looks while it waits,
listens, thinks and speaks.

Every field is checked here against what facekit draws (a wrong one is refused saying what to change);
the spec is kept beside home.json (face_file) and sent to the shell (shell_msg {face}), which keeps it in
its own store (facekit.pack) and shows it offline and after a restart. reset sends {face: false}: the
built-in face again. Sending never wakes the screen.
"""
import json
import logging
import os
from pathlib import Path

from . import protocol as P


class _Screens:
    """scripts.screens, imported when first used (the tools import this module, and scripts imports them)."""
    def __getattr__(self, name):
        from .scripts import screens as real
        return getattr(real, name)


screens = _Screens()

log = logging.getLogger("jarvis.face")

MOODS = tuple(P.ABI["names"]["moods"])
BACKGROUNDS = ("solid", "rain", "grid", "dots", "stripes", "honeycomb", "stars", "plasma", "radar", "terminal")
EYES = ("round", "oval", "rect", "rounded", "hex", "diamond", "heart", "glyph", "letter")
MOUTHS = ("line", "curve", "wave", "dots", "letter", "none")
LETTERS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789?!<>*+-=^_#.♥")   # facekit's block font (FONT)
PACKED = 3000                       # bytes the shell keeps of it (facekit.pack; one store value is 4096)

# Each part: {field: (kind, a, b)}: ("color",), ("num", lo, hi), ("bool",), ("enum", values), ("letter",),
# ("text", most units).
PARTS = {
    "palette": {"bg": ("color",), "main": ("color",), "accent": ("color",), "dim": ("color",)},
    "background": {"kind": ("enum", BACKGROUNDS), "color": ("color",), "color2": ("color",), "dim": ("color",),
                   "head": ("color",), "glyphs": ("text", 16), "density": ("num", 0.1, 1), "speed": ("num", 0, 4),
                   "scanlines": ("bool",), "gap": ("num", 10, 48)},
    "eyes": {"shape": ("enum", EYES), "size": ("num", 16, 90), "gap": ("num", 30, 120), "y": ("num", 60, 150),
             "glyph": ("letter",), "color": ("color",), "highlight": ("bool",)},
    "mouth": {"shape": ("enum", MOUTHS), "width": ("num", 10, 140), "y": ("num", 120, 225), "letter": ("letter",),
              "color": ("color",)},
    "motion": {"blink": ("num", 0, 20000), "bob": ("num", 0, 20), "bob_speed": ("num", 0.1, 5),
               "voice_pulse": ("bool",), "jitter": ("num", 0, 8), "morph": ("num", 0, 2)},
}
MOOD_FIELDS = {"color": ("color",), "eyes": ("shape", EYES), "glyph": ("letter",), "mouth": ("shape", MOUTHS),
               "background_color": ("color",)}
EXTRA_FIELDS = {"kind": ("enum", ("letter", "glyph", "text")), "x": ("num", 0, 239), "y": ("num", 0, 239),
                "size": ("num", 8, 90), "color": ("color",)}
EXTRAS = 6

# What a face costs to draw beyond the built-in one, in its units: the built-in face's worst frame, 28 000
# Lua instructions on the host (59 ms on the badge, cycling moods and phases). Each part costs the larger of
# its host count and its time on the badge (a heart eye +50%, a letter extra +12% there; rounded eyes
# only +6% there but 14 000 instructions, and the kernel stops a call past 60 000, shared with the rest of
# the shell's frame: a rounded face cut Home's frame off while Jarvis spoke). A face may cost at most a
# quarter more than the built-in one (the busiest face once accepted took 146 ms a frame).
BASE_COST = 28_000
COST = {"eyes": {"rect": 2_500, "rounded": 14_000, "hex": 9_300, "diamond": 3_100, "heart": 14_000},
        "background": {"rain": 4_000, "grid": 300, "dots": 1_400, "stripes": 200, "honeycomb": 1_200,
                       "stars": 1_400, "plasma": 2_000, "radar": 1_500, "terminal": 300},
        "scanlines": 800, "mouth_letter": 3_400, "extra_letter": 3_400, "extra": 100}
BUDGET = BASE_COST // 4

def cost(spec):
    """About how many Lua instructions a face's worst frame adds to the built-in one's, and by what."""
    shapes = [spec.get("eyes", {}).get("shape", "round")] + [m["eyes"] for m in (spec.get("moods") or {}).values()
                                                             if "eyes" in m]
    eyes = max(shapes, key=lambda e: COST["eyes"].get(e, 0))
    bg = spec.get("background", {})
    mouths = [spec.get("mouth", {}).get("shape")] + [m.get("mouth") for m in (spec.get("moods") or {}).values()]
    parts = {f"{eyes} eyes": COST["eyes"].get(eyes, 0),
             f"a {bg.get('kind')} background": COST["background"].get(bg.get("kind"), 0),
             "scanlines": COST["scanlines"] if bg.get("scanlines") else 0,
             "a letter mouth": COST["mouth_letter"] if "letter" in mouths else 0,
             "letter extras": sum(COST["extra_letter"] if x["kind"] == "letter" else COST["extra"]
                                  for x in spec.get("extras") or ())}
    return sum(parts.values()), {k: v for k, v in parts.items() if v}

# What each part of a face takes: the model reads it as guide 'face' (guides.py) before it styles one.
FORMAT = {
    "palette": "{bg, main, accent, dim}: colours, a name (white, red, green, blue, yellow, orange, cyan, magenta, "
               "purple, pink, gray) or #rrggbb",
    "background": "{kind: " + ", ".join(BACKGROUNDS) + "; color, color2, density 0.1-1, speed 0-4, scanlines: true; "
                  "rain: glyphs (its characters); terminal: text (up to 6 lines)}",
    "eyes": "{shape: " + ", ".join(EYES) + "; size 16-90, gap 30-120, y 60-150, color, highlight: false; glyph: a "
            "letter or digit for shape glyph; letters: [left, right] for shape letter}",
    "mouth": "{shape: " + ", ".join(MOUTHS) + "; width 10-140, y 120-225, color; letter for shape letter}",
    "brows": "mood, always or none: when the brows show",
    "motion": "{blink: ms between blinks (0: never), bob 0-20 px and bob_speed 0.1-5 (a slow float), voice_pulse: "
              "false, jitter 0-8, morph 0-2 (how much letters bend with the mood)}",
    "moods": "{mood: {color, background_color, eyes: a shape (as eyes.shape), mouth: a shape (as mouth.shape), glyph, "
             "letters}} for " + ", ".join(MOODS) + ": how that mood looks (its colour is the eyes' and mouth's)",
    "extras": f"up to {EXTRAS} marks around the face: [{{kind: letter, glyph or text; value, x, y (0-239), size, color}}]",
}

SPECS = {
    "badge_face": {
        "cap": "script",
        "description": "Restyle your own face on the badge's Home (the built-in face, under Home's lines), as "
                       "data, kept until changed: its colours, background, eyes, mouth, motion and how each mood "
                       "looks. Listening shows the surprised mood, thinking the thinking mood, speaking the mood you "
                       "tag. For what the user asks of your look ('a calmer face', 'pink eyes', 'like a terminal'). "
                       "A face that keeps still between blinks costs little power: a solid background, outline eyes "
                       "(not glyph or letter), a line, curve or dots mouth, no bob, jitter or extras. Anything else "
                       "redraws all the time the screen is on, several times the power: only when the user wants "
                       "that look. Send the whole face each time (it replaces the last); reset: the built-in face. "
                       "What each part takes is guide 'face': read it before you first style one in a "
                       "conversation. An app with a face of its own is badge_program.",
        "parameters": {"type": "object", "properties": {
            **{name: {"type": "object"} for name in FORMAT},        # (what each takes: guide 'face')
            "brows": {"type": "string", "enum": ["mood", "always", "none"]},
            "extras": {"type": "array", "items": {"type": "object"}},
            "reset": {"type": "boolean", "description": "true: the built-in face again"}}},
    },
}


def _field(v, kind, what):
    k = kind[0]
    if k == "color":
        return screens.color_of(v, what)
    if k == "num":
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not kind[1] <= v <= kind[2]:
            raise ValueError(f"{what} is a number from {kind[1]} to {kind[2]}")
        return v
    if k == "bool":
        if not isinstance(v, bool):
            raise ValueError(f"{what} is true or false")
        return v
    if k == "enum":
        if v not in kind[1]:
            raise ValueError(f"{what} is one of {', '.join(kind[1])}")
        return v
    if k == "shape":                    # (a mood's eyes or mouth: a shape; its colour is the mood's color)
        if v not in kind[1]:
            raise ValueError(f"{what} is a shape, one of {', '.join(kind[1])} (the mood's colour is its color)")
        return v
    if k == "letter":
        if not isinstance(v, str) or len(v) != 1 or v.upper() not in LETTERS:
            raise ValueError(f"{what} is one letter, digit or one of ?!<>*+-=^_#. (the face's block font)")
        return v.upper()
    return screens._text(v, what, kind[1])


def _part(d, fields, what):
    if not isinstance(d, dict):
        raise ValueError(f"{what} is an object of {', '.join(fields)}")
    extra = sorted(set(d) - set(fields))
    if extra:
        raise ValueError(f"{what} does not take {', '.join(extra)}: it takes {', '.join(fields)}")
    return {k: _field(v, fields[k], f"{what} {k}") for k, v in d.items() if v is not None}


def _letters(v, what):
    if not isinstance(v, list) or len(v) != 2:
        raise ValueError(f"{what} is [left, right]: two letters")
    return [_field(x, ("letter",), what) for x in v]


def check(args):
    """The face the arguments describe, checked and normalized for facekit (raises ValueError)."""
    allowed = set(PARTS) | {"brows", "moods", "extras", "reset"}
    extra = sorted(set(args) - allowed)
    if extra:
        raise ValueError(f"a face does not take {', '.join(extra)}: it takes {', '.join(sorted(allowed - {'reset'}))}")
    spec = {}
    for part, fields in PARTS.items():
        if args.get(part) is None:
            continue
        d = dict(args[part]) if isinstance(args[part], dict) else args[part]
        letters = d.pop("letters", None) if part == "eyes" and isinstance(d, dict) else None
        if part == "background" and isinstance(d, dict) and d.get("text") is not None:
            text = d.pop("text")
            if not isinstance(text, list) or not 1 <= len(text) <= 6:
                raise ValueError("background text is a list of 1 to 6 lines")
            spec_text = [screens._text(x, "background text line", 40) for x in text]
        else:
            spec_text = None
        spec[part] = _part(d, fields, part)
        if letters is not None:
            spec[part]["letters"] = _letters(letters, "eyes letters")
        if spec_text:
            spec[part]["text"] = spec_text
    if spec.get("eyes", {}).get("shape") == "glyph" and "glyph" not in spec["eyes"]:
        raise ValueError("eyes: shape glyph needs glyph (the letter each eye is)")
    if spec.get("eyes", {}).get("shape") == "letter" and "letters" not in spec["eyes"]:
        raise ValueError("eyes: shape letter needs letters ([left, right])")
    if args.get("brows") is not None:
        spec["brows"] = _field(args["brows"], ("enum", ("mood", "always", "none")), "brows")
    if args.get("moods") is not None:
        if not isinstance(args["moods"], dict) or set(args["moods"]) - set(MOODS):
            raise ValueError(f"moods is {{mood: {{...}}}} for {', '.join(MOODS)}")
        spec["moods"] = {}
        for mood, d in args["moods"].items():
            d = dict(d) if isinstance(d, dict) else d
            letters = d.pop("letters", None) if isinstance(d, dict) else None
            spec["moods"][mood] = _part(d, MOOD_FIELDS, f"moods {mood}")
            if letters is not None:
                spec["moods"][mood]["letters"] = _letters(letters, f"moods {mood} letters")
    if args.get("extras") is not None:
        if not isinstance(args["extras"], list) or len(args["extras"]) > EXTRAS:
            raise ValueError(f"extras is a list of up to {EXTRAS} marks")
        spec["extras"] = []
        for i, x in enumerate(args["extras"], 1):
            x = dict(x) if isinstance(x, dict) else x
            value = x.pop("value", None) if isinstance(x, dict) else None
            d = _part(x, EXTRA_FIELDS, f"extra {i}")
            if "kind" not in d or value is None:
                raise ValueError(f"extra {i} needs kind and value")
            d["value"] = (_field(value, ("letter",), f"extra {i} value") if d["kind"] == "letter"
                          else screens._text(value, f"extra {i} value", 12))
            spec["extras"].append(d)
    if not spec:
        raise ValueError("say what to change of the face (palette, background, eyes, mouth, brows, motion, moods, "
                         "extras), or reset: true")
    total, parts = cost(spec)
    if total > BUDGET:
        costly = ", ".join(k for k, _ in sorted(parts.items(), key=lambda kv: -kv[1]))
        raise ValueError(f"that face is too costly to draw on the badge (about {round(100 * total / BASE_COST)}% "
                         f"more than the built-in one; at most {round(100 * BUDGET / BASE_COST)}%): its costliest "
                         f"parts are {costly}; leave some out (round or oval eyes cost least)")
    if len(packed(spec).encode()) > PACKED:
        raise ValueError("the face is too big to keep on the badge: fewer extras or moods")
    return spec


def packed(spec, path=""):
    """The spec as facekit.pack writes it (its size on the badge): a line "path=value" each, text as 'text."""
    out = []
    items = enumerate(spec, 1) if isinstance(spec, list) else spec.items()
    for k, v in items:
        p = f"{path}.{k}" if path else str(k)
        text = (json.dumps(v) if isinstance(v, bool) else str(v) if isinstance(v, (int, float))
                else "'" + str(v).replace("\\", "\\\\").replace("\n", "\\n"))
        out.append(packed(v, p) if isinstance(v, (dict, list)) else f"{p}={text}")
    return "\n".join(x for x in out if x)


class Face:
    def __init__(self, path):
        self.path = Path(path)
        self.known = self.path.exists()            # (ever set: the shell is told on each start)
        try:
            self.spec = json.loads(self.path.read_text(encoding="utf-8")).get("spec")
        except (OSError, ValueError):
            self.spec = None

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"spec": self.spec}, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)
        self.known = True


def store(ctx):
    if "face" not in ctx:
        ctx["face"] = Face(ctx["cfg"]["server"].get("face_file") or "face.json")
    return ctx["face"]


async def tool(hv, args):
    """badge_face: check the face, keep it, and show it."""
    f = store(hv.ctx)
    if args.get("reset") is True:
        if any(v is not None for k, v in args.items() if k != "reset"):
            return {"ok": False, "error": "reset brings the built-in face back and takes nothing else: send the new "
                                          "face alone (it replaces the last whole)"}
        f.spec = None
    else:
        try:
            f.spec = check({k: v for k, v in args.items() if k != "reset"})
        except ValueError as e:
            from . import guides                         # (the next try is written from the format)
            return guides.attach(hv, "face", {"ok": False, "error": str(e)})
    f.save()
    log.info("face: %s", "the built-in one" if f.spec is None else ", ".join(sorted(f.spec)))
    sent = await send(hv.ctx, getattr(hv, "sess", None))
    done = "Home shows the built-in face" if f.spec is None else "the new face is on Home"
    return {"ok": True, "done": done if sent else "kept: the badge shows it when it is back online"}


async def send(ctx, sess):
    """Tell the shell the face (False: the built-in one); False when the badge is offline."""
    if sess is None or getattr(sess, "ws", None) is not None and sess.ws.closed:
        return False
    await sess.send(P.SHELL_MSG, data={"face": store(ctx).spec or False})
    return True


async def on_shell(ctx, sess):
    """The shell started: it may have lost what it kept, or kept an older face; it gets the face again."""
    if store(ctx).known:
        await send(ctx, sess)


def status_line(hv):
    """For the live status note: whether Jarvis's face is its own style, and of what."""
    spec = store(hv.ctx).spec
    if not spec:
        return ""
    bits = [f"{k} {v}" for k, v in (("eyes", spec.get("eyes", {}).get("shape")),
                                    ("background", spec.get("background", {}).get("kind"))) if v]
    return "your face on Home is restyled (badge_face)" + (f": {', '.join(bits)}" if bits else "")
