"""Face styles: the badge's face in a look the user asks for ("Matrix style, green code
rain", "a geometric face"). Nothing is preset: Jarvis's language model writes each style from the
user's words as a small Lua library (face.draw), checks it on the badge, and keeps it on the Mac
by name (face_styles/<name>.lua, local data). The style in use goes to the badge as the library
"face" (scripts.libs); the system shell (shell.lua) draws it in every phase, and the firmware
shows it while Jarvis listens, thinks and speaks too (style.draw(s, dt): s.mood, s.phase, s.level).

Two ways to make one ([llm] face_mode): "spec" (default) has the model describe the style in a
few lines of JSON that the badge's facekit library draws; "code" has it write the whole library.

The badge_face_style tool: make (write a style and use it), use (a kept one, or "normal"),
list, remove. The current choice is face_styles/current.txt, so it stays after a restart."""
import asyncio
import json
import logging
import re
import time
from pathlib import Path

from . import protocol as P
from . import scripts

log = logging.getLogger("jarvis.faces")
NAME = re.compile(r"^[a-z0-9_]{1,24}$")
NORMAL = {"normal", "default", "none", "builtin", "built_in", "off"}
ERROR_WAIT = 4.0                 # at most this for the shell's verdict on a style: it restarts, tries every mood
                                 # (in every phase for a code style), one a frame, then says face_ok
                                 # (about 0.25 s for a spec, 1.1 s for code) or face_error
GEN_TRIES = 3
# Sampling for the style writer (temperature 0.6, top_p 1.0: not greedy, which can loop at 0). [llm] face_sampling in config.toml replaces it (A/B tests).
SAMPLING = {"temperature": 0.6, "top_p": 1.0}
MAX_STYLES = 32
# How a style is made ([llm] face_mode): "spec" = the model writes a short description that the
# badge's facekit library draws (badge_scripts/lib/facekit.lua: ~200 tokens, a few seconds, nothing
# to debug); "code" = the model writes the whole Lua library (anything goes, ~2000 tokens, ~17 s).
FACE_MODE = "spec"


def _dir(ctx):
    return Path(ctx["cfg"]["server"].get("face_dir") or "face_styles")


def slug(name):
    """A style's file name from what the model calls it: a-z, 0-9, _."""
    s = re.sub(r"[^a-z0-9]+", "_", str(name or "").lower()).strip("_")[:24]
    return s


def names(ctx):
    d = _dir(ctx)
    return sorted(p.stem for p in d.glob("*.lua") if NAME.match(p.stem)) if d.is_dir() else []


def _titles(ctx):
    try:
        t = json.loads((_dir(ctx) / "titles.json").read_text(encoding="utf-8"))
        return t if isinstance(t, dict) else {}
    except (OSError, ValueError):
        return {}


def title(ctx, n):
    """A style's name as the user said it ("Blue Hex"); its file is the slug (blue_hex)."""
    return str(_titles(ctx).get(n) or n)


def _set_title(ctx, n, name):
    t = _titles(ctx)
    clean = " ".join(str(name or "").split())[:40]
    if clean and slug(clean) == n:
        t[n] = clean
    elif name is None:
        t.pop(n, None)
    _dir(ctx).mkdir(parents=True, exist_ok=True)
    (_dir(ctx) / "titles.json").write_text(json.dumps(t, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def titles(ctx):
    """The kept styles' names, as the user said them."""
    return [title(ctx, n) for n in names(ctx)]


def current(ctx):
    """The style in use, or None (the built-in face)."""
    try:
        n = (_dir(ctx) / "current.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return n if n in names(ctx) else None


def code(ctx):
    """The Lua of the style in use (the badge's library "face"), or None."""
    n = current(ctx)
    if not n:
        return None
    try:
        data = (_dir(ctx) / f"{n}.lua").read_bytes()
    except OSError:
        return None
    return data if len(data) <= scripts.MAX_FILE else None


def _set_current(ctx, name):
    d = _dir(ctx)
    d.mkdir(parents=True, exist_ok=True)
    (d / "current.txt").write_text((name or "") + "\n", encoding="utf-8")


def _what(src):
    first = (src.lstrip().splitlines() or [""])[0]
    return first[2:].strip(" -") if first.startswith("--") else ""


def _node(hv):
    return scripts._home_node(hv) or scripts._target(hv)


async def apply(hv):
    """Put the current style on the badge (the library "face"; the system shell starts again on it).
    None when it runs, else why not."""
    sess = _node(hv)
    if sess is None:
        return "no badge that runs programs is online"
    if getattr(sess, "files", None) is None:
        return "this badge keeps no libraries (update its firmware)"
    await scripts.settled(sess)
    sess.face_error = None
    waiter = asyncio.get_running_loop().create_future()
    sess.face_waiter = waiter
    try:
        why = await scripts.sync_files(sess, hv.ctx)          # the library "face" (or none)
        if why:
            return why
        # A new file: the badge starts its shell again, which loads the new style and tries it.
        try:
            return await asyncio.wait_for(waiter, ERROR_WAIT)    # (face_ok or face_error: shell.lua)
        except asyncio.TimeoutError:
            return None
    finally:
        sess.face_waiter = None


def passed(sess):
    """The shell tried the style in every mood and it drew (from scripts.handle)."""
    w = getattr(sess, "face_waiter", None)
    if w is not None and not w.done():
        w.set_result(None)


def failed(sess, text):
    """The shell says the style failed (from scripts.handle)."""
    sess.face_error = str(text)[:500]
    w = getattr(sess, "face_waiter", None)
    if w is not None and not w.done():
        w.set_result(sess.face_error)


SYSTEM = """You design a face style for a small round screen on a badge: how
its face looks in every mood. Write it as a Lua 5.4 library. Reply with one ```lua code block holding
the whole library, and nothing else. Its first line is a comment naming the style in a few words.

The library returns a table with draw(s, dt). The badge calls it about 30 times a second to draw
one frame of the face into a 240 x 240 frame buffer (it shows the frame itself afterwards):
  s.mood    "neutral", "happy", "sad", "angry", "surprised", "sleepy", "thinking" or "love"
            (while the user talks it is "surprised"; while Jarvis thinks, "thinking")
  s.phase   "idle", "listening" (the user talks), "thinking" or "speaking" (Jarvis talks)
  s.level   how loud Jarvis's voice is now, 0..100 (0 unless speaking): move a mouth or a part with it
  s.t       milliseconds (a clock for animation); dt: milliseconds since the last frame
Drawing (x, y from 0 to 239, whole numbers only; colours as 0xrrggbb, "#rrggbb" or names: white, red, green, blue,
yellow, orange, cyan, magenta, purple, pink, gray, black):
  gfx.clear(color)
  gfx.rect(x, y, w, h, color)                  filled; the main tool (no lines, circles or polygons:
                                               build curves from rows of rects)
  gfx.text(x, y, text, color [, size [, align]]) -> width   top-left at x, y; size 16 (letters,
                                               digits and common Chinese) or 32 (English letters
                                               and digits only); align "center" (x is the middle)
                                               or "right"
  gfx.pixels(x, y, w, h, rgb565_le_string)     raw pixels (rarely needed)
Also: now(), math, string, table, utf8. Nothing else: no gfx.present, on(), timers, draw(),
face(), print in a loop. Keep state in locals of the library (e.g. falling characters).

The frame buffer is the middle of the round screen; the ring around it is the side lighting.
Fill the whole 240 x 240 square with the style: a background motif across all of it (not a small
panel), and big eyes, each about 40 to 70 px, that read from a metre away. Black is off.

Requirements:
- Follow the user's description closely: its colours, motifs, letters, mood and feel. If it
  names a brand or a film, use its colours, shapes and atmosphere, not a copy of its logo.
- Rich, not sparse: e.g. a code rain wants 14 to 20 columns, each with a trail of 6 to 10
  characters fading from bright to dark; a pattern style wants the pattern over the whole square.
- Every mood looks clearly different (eyes and brows shaped differently, colour or motion), and
  the eyes blink now and then (except sleepy).
- listening: attentive; thinking: something keeps moving; speaking: a mouth or a part follows
  s.level frame by frame.
- Fast: each draw must stay under 15000 Lua steps: at most about 250 gfx calls, no per-pixel
  loops over the screen, precompute tables outside draw. Draw the whole frame each time (start
  with gfx.clear) unless you keep track of what changed.
- Under 150 lines.
- Every x, y, w and h passed to gfx.rect, gfx.text and gfx.pixels must be a whole number: a
  fraction is an error ("number has no integer representation"). Anything computed with /,
  math.sin, s.level * 0.3, dt and the like is a fraction: wrap it in math.floor(...) before
  drawing, or use // with whole numbers.

Example, "simple soft cyan eyes":
```lua
-- Soft eyes: two rounded eyes, a mouth that moves with the voice
local face = {}
local C = {neutral = 0x35c7e8, happy = 0x5fe39a, sad = 0x6f8cff, angry = 0xff5a4e, surprised = 0xffd34e,
           sleepy = 0x7a8aa0, thinking = 0xb48cff, love = 0xff5fa2}
local function blob(x, y, w, h, col)            -- a rounded block from three rects
  local r = math.min(w, h) // 4
  gfx.rect(x - w // 2 + r, y - h // 2, w - 2 * r, h, col)
  gfx.rect(x - w // 2, y - h // 2 + r, w, h - 2 * r, col)
end
function face.draw(s, dt)
  local m, col = s.mood, C[s.mood] or C.neutral
  gfx.clear('black')
  local h = ({happy = 16, sleepy = 6, surprised = 58})[m] or 44
  if m ~= 'sleepy' and s.t % 4200 < 130 then h = 4 end
  for i, x in ipairs({84, 156}) do
    if m == 'love' then
      blob(x - 9, 98, 22, 22, col) blob(x + 9, 98, 22, 22, col) blob(x, 114, 30, 18, col)
    else
      blob(x, 104, 32, h, col)
      if m == 'angry' then                      -- brows: low at the inner ends
        gfx.rect(x - 20, i == 1 and 70 or 76, 20, 8, col) gfx.rect(x, i == 1 and 76 or 70, 20, 8, col)
      end
      if m == 'sad' then gfx.rect(x - 18, 78, 36, 6, col) end
    end
  end
  if m == 'thinking' then
    local k = (s.t // 300) % 3
    for i = 0, 2 do gfx.rect(102 + i * 14, 168, 8, 8, i == k and col or 0x303840) end
  end
  if s.phase == 'speaking' then blob(120, 172, 46, 4 + s.level * 30 // 100, col) end
end
return face
```"""


SPEC_SYSTEM = """You design a face style for a small round screen on a badge: how
its face looks. You do not write code: you describe the style in JSON, and the badge's renderer draws
it in every mood (neutral, happy, sad, angry, surprised, sleepy, thinking, love), blinks, and moves the
mouth while Jarvis speaks. Reply with one ```json code block holding the whole spec, nothing else.

Every field is optional; leave out what the description does not need. Colours are "#rrggbb".
{
 "palette": {"bg": colour, "main": colour (the eyes and mouth), "accent": colour (highlights),
             "dim": colour (quiet background parts)},
 "background": {"kind": one of
     "solid"; "rain" (falling characters, like a code rain: "glyphs" = the characters, e.g. "01" or
     "0123456789ABCDEF" or common Chinese such as "日月"); "grid"; "dots"; "stripes" (bands from
     "color" to "color2"); "plasma" (soft drifting bands of "color" and "color2"); "honeycomb" (hexagon
     cells, some lighting up in turn); "stars"; "radar" (rings and a sweeping line); "terminal" (lines of
     "text" scrolling, e.g. SQL or log lines, up to 8 strings),
   "color": colour, "color2": colour, "glyphs": text, "text": [text, ...], "density": 0.1-1,
   "speed": 0-4, "scanlines": true/false},
 "eyes": {"shape": "round" | "oval" | "rect" | "rounded" | "hex" | "diamond" | "heart" | "glyph" (a
     character drawn large, set "glyph") | "letter" (big block letters, set "letters": [left, right]),
   "size": 16-90 (pixels; 40-64 reads best), "gap": 30-120 (between the eye centres), "y": 60-150,
   "glyph": "0", "letters": ["D", "B"], "color": colour, "highlight": true/false},
 "mouth": {"shape": "line" | "curve" | "wave" | "dots" | "letter" (set "letter") | "none",
   "width": 10-140, "y": 120-225, "letter": "I", "color": colour},
 "brows": "mood" (shown when the mood needs them) | "always" | "none",
 "motion": {"blink": milliseconds between blinks (0 = never), "bob": 0-20 (pixels the eyes float up
   and down), "bob_speed": 0.1-5, "voice_pulse": true/false (eyes swell with the voice), "jitter":
   0-8 (a glitchy shake), "morph": 0-2 (how alive letter and glyph faces are: their blocks fly into
   each mood's shape, hop, cry, spin and open with the voice; 1 by default, 0 keeps plain letters)},
 "moods": {"<mood>": {"color": colour, "eyes": shape, "glyph": text, "letters": [..], "mouth": shape,
   "background_color": colour}}   (only to change what the renderer does for a mood by itself),
 "extras": [{"kind": "letter" | "glyph" | "text", "value": text, "x": 0-239, "y": 0-239, "size": 7-90,
   "color": colour}]   (fixed decorations, up to 6: a nose letter, a logo-like word, a symbol)
}
The screen is 240 x 240 (the middle of a round display; keep things inside the circle of radius 118
around 120, 120). Big letters and glyphs: English letters, digits and ? ! < > * + - = ^ _ # .
Follow the user's description closely: colours, motifs, letters, feel. For a brand or a film use
its colours and motifs, not a copy of its logo. Make the moods read clearly: the renderer already
shapes eyes, brows and mouth per mood; use "moods" for colour changes or a different eye in a mood.

Example, "Matrix style: green code rain, eyes made of code":
```json
{"palette": {"bg": "#010802", "main": "#00ff41", "accent": "#d8ffd8"},
 "background": {"kind": "rain", "glyphs": "01", "density": 0.9, "speed": 1.2},
 "eyes": {"shape": "glyph", "glyph": "0", "gap": 80}, "mouth": {"shape": "line"},
 "moods": {"angry": {"color": "#ff4040"}, "love": {"color": "#ff5fa2"}}}
```
Example, "a face made only of the letters T, I, D and B, in red":
```json
{"palette": {"bg": "#000000", "main": "#e30c34"},
 "eyes": {"shape": "letter", "letters": ["D", "B"], "size": 56, "gap": 92},
 "mouth": {"shape": "letter", "letter": "I"},
 "extras": [{"kind": "letter", "value": "T", "x": 120, "y": 138, "size": 28}]}
```"""

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
_NAMED = {"white", "black", "red", "green", "blue", "yellow", "orange", "cyan", "magenta", "purple", "pink",
          "gray", "grey"}
MOOD_NAMES = P.MOODS                 # abi/kernel.toml
BACKGROUNDS = ("solid", "rain", "grid", "dots", "stripes", "plasma", "honeycomb", "stars", "radar", "terminal")
EYES = ("round", "oval", "rect", "rounded", "hex", "diamond", "heart", "glyph", "letter")
MOUTHS = ("line", "curve", "wave", "dots", "letter", "none")


def _colour(v):
    if isinstance(v, str) and (_HEX.match(v) or v.lower() in _NAMED):
        return v
    return None


def _number(v, lo, hi):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return None
    return max(lo, min(hi, v)) if v == v else None


def _text(v, n):
    return str(v)[:n] if isinstance(v, (str, int, float)) and not isinstance(v, bool) else None


def _clean(d, fields):
    """Keep the known fields of the object d, each checked; the rest is dropped."""
    out = {}
    if not isinstance(d, dict):
        return out
    for k, check in fields.items():
        if k in d:
            v = check(d[k])
            if v is not None and v != {} and v != []:
                out[k] = v
    return out


def _one_of(options):
    return lambda v: v if v in options else None


def _letters(v):
    if isinstance(v, str):
        v = list(v)
    return [str(x)[:1] for x in v[:2] if str(x)[:1]] if isinstance(v, list) else None


def normalize(spec):
    """The spec the badge gets: the known fields, in range; what the model got wrong is dropped
    (the renderer has defaults for everything)."""
    colour = _colour
    out = _clean(spec, {
        "palette": lambda d: _clean(d, {"bg": colour, "main": colour, "accent": colour, "dim": colour}),
        "background": lambda d: _clean(d, {
            "kind": _one_of(BACKGROUNDS), "color": colour, "color2": colour, "dim": colour, "head": colour,
            "glyphs": lambda v: _text(v, 24), "density": lambda v: _number(v, 0.1, 1), "speed": lambda v: _number(v, 0, 4),
            "gap": lambda v: _number(v, 10, 48), "scanlines": lambda v: v if isinstance(v, bool) else None,
            "text": lambda v: [s for s in (_text(x, 40) for x in v[:8]) if s] if isinstance(v, list) else None}),
        "eyes": lambda d: _clean(d, {
            "shape": _one_of(EYES), "size": lambda v: _number(v, 16, 90), "gap": lambda v: _number(v, 30, 120),
            "y": lambda v: _number(v, 60, 150), "glyph": lambda v: _text(v, 2), "letters": _letters,
            "color": colour, "highlight": lambda v: v if isinstance(v, bool) else None}),
        "mouth": lambda d: _clean(d, {
            "shape": _one_of(MOUTHS), "width": lambda v: _number(v, 10, 140), "y": lambda v: _number(v, 120, 225),
            "letter": lambda v: _text(v, 1), "color": colour}),
        "brows": _one_of(("mood", "always", "none")),
        "motion": lambda d: _clean(d, {
            "blink": lambda v: _number(v, 0, 20000), "bob": lambda v: _number(v, 0, 20),
            "bob_speed": lambda v: _number(v, 0.1, 5), "voice_pulse": lambda v: v if isinstance(v, bool) else None,
            "jitter": lambda v: _number(v, 0, 8), "morph": lambda v: _number(v, 0, 2)}),
        "moods": lambda d: {m: c for m, c in ((m, _clean(v, {
            "color": colour, "eyes": _one_of(EYES), "glyph": lambda x: _text(x, 2), "letters": _letters,
            "mouth": _one_of(MOUTHS), "background_color": colour})) for m, v in d.items() if m in MOOD_NAMES) if c}
        if isinstance(d, dict) else None,
        "extras": lambda v: [e for e in (_clean(x, {
            "kind": _one_of(("letter", "glyph", "text")), "value": lambda t: _text(t, 30),
            "x": lambda t: _number(t, 0, 239), "y": lambda t: _number(t, 0, 239), "size": lambda t: _number(t, 7, 90),
            "color": colour}) for x in v[:6]) if e.get("kind")] if isinstance(v, list) else None,
    })
    return out


def _lua(v):
    """A Lua literal for a JSON value."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(int(v)) if float(v).is_integer() else repr(round(float(v), 3))
    if isinstance(v, str):
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "") + '"'
    if isinstance(v, list):
        return "{" + ", ".join(_lua(x) for x in v) + "}"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k} = {_lua(x)}" for k, x in v.items() if re.match(r"^[A-Za-z_]\w*$", k)) + "}"
    return "nil"


def spec_lib(spec, what=""):
    """The face library for a spec: the renderer, with this style's description."""
    head = "-- " + " ".join(str(what or "a face style").split())[:80] + " (a facekit spec)\n"
    return head + "return use('facekit').new(" + _lua(spec) + ")\n"


def spec_of(text):
    """The spec in the model's answer: (spec, None) or (None, why not)."""
    m = re.search(r"```(?:json)?\s*\n(.*?)```", text or "", re.S)
    raw = m.group(1) if m else text or ""
    a, b = raw.find("{"), raw.rfind("}")
    if a < 0 or b <= a:
        return None, "the answer had no JSON object in it"
    try:
        spec = json.loads(raw[a:b + 1])
    except ValueError as e:
        return None, f"the JSON does not parse: {e}"
    if not isinstance(spec, dict):
        return None, "the spec must be a JSON object"
    return normalize(spec), None


async def make(hv, name, description):
    """Write a style for `description` with the language model, try it on the badge, keep it."""
    ctx = hv.ctx
    n = slug(name) or slug(description)[:24] or "style"
    if n in NORMAL:
        n = n + "_style"
    if n not in names(ctx) and len(names(ctx)) >= MAX_STYLES:
        return {"ok": False, "error": f"{MAX_STYLES} styles are kept already: remove one first"}
    before = current(ctx)
    path, spec_path = _dir(ctx) / f"{n}.lua", _dir(ctx) / f"{n}.json"
    old = path.read_bytes() if path.exists() else None
    old_spec = spec_path.read_bytes() if spec_path.exists() else None
    spec_mode = (ctx["cfg"]["llm"].get("face_mode") or FACE_MODE) == "spec"
    if spec_mode:
        system, what = SPEC_SYSTEM, "spec"
        if old_spec is not None:                      # the same name again: change that style
            system += ("\n\nThe style '" + n + "' is now:\n```json\n" + old_spec.decode("utf-8", "replace")
                       + "\n```\nChange it as the user asks; keep what they did not ask to change.")
    else:
        system, what = SYSTEM, "library"
        if old is not None:
            system += ("\n\nThe style '" + n + "' is now:\n```lua\n" + old.decode("utf-8", "replace")
                       + "\n```\nChange it as the user asks; keep what they did not ask to change.")
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": f"The user wants: {str(description)[:2000]}"}]
    t0 = time.monotonic()
    err = None
    sampling = {**SAMPLING, **(ctx["cfg"]["llm"].get("face_sampling") or {})}
    for attempt in range(GEN_TRIES):
        stats, t1 = {}, time.monotonic()
        try:
            text, _ = await ctx["llm"].stream(messages, None, lambda s: None, stats=stats, overrides=sampling)
        except Exception as e:                                        # noqa: BLE001
            return {"ok": False, "error": f"could not write it: {e}"}
        llm_s = time.monotonic() - t1
        spec = None
        if spec_mode:
            spec, err = spec_of(text)
            src = spec_lib(spec, f"{name or n}: {description}") if spec is not None else ""
            err = err or scripts.check(src, library=True)
        else:
            src = scripts._code_of(text)
            err = (scripts.check(src, library=True) if src else "the answer had no library in it") or (
                None if "draw" in src and "return" in src else "it must return a table with draw(s, dt)")
        t2 = time.monotonic()
        if not err:
            _dir(ctx).mkdir(parents=True, exist_ok=True)
            path.write_text(src, encoding="utf-8")
            if spec is not None:
                spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            else:
                spec_path.unlink(missing_ok=True)
            if old is None or name:
                _set_title(ctx, n, name)
            _set_current(ctx, n)
            err = await apply(hv)
        # Where the time goes: the model's own reasoning, its answer, the code, the try on the badge
        log.info("face style %s, attempt %d: llm %.1f s (sampling %s, reasoning %d chars, answer %d chars, code %d "
                 "bytes), try %.1f s", n, attempt + 1, llm_s, sampling, stats.get("reasoning_chars", 0),
                 len(text or ""), len(src.encode()), time.monotonic() - t2)
        log.info("face style %s, attempt %d for %r: %s", n, attempt + 1, str(description)[:80], err or "running")
        scripts._events(ctx).appendleft({"name": "face_style", "data": {"name": n, "attempt": attempt + 1,
                                         "error": err}, "t": time.strftime("%H:%M:%S")})
        if not err:
            return {"ok": True, "done": f"the badge's face is now the style '{title(ctx, n)}'"
                    + (f" ({_what(src)})" if _what(src) else ""), "name": title(ctx, n),
                    "kept": titles(ctx), "seconds": round(time.monotonic() - t0, 1)}
        messages += [{"role": "assistant", "content": text},
                     {"role": "user", "content": f"The badge could not run it: {err}\n"
                                                 f"Fix it and answer with the whole {what} again."}]
    if old is None:                                   # nothing worked: as before
        path.unlink(missing_ok=True)
        _set_title(ctx, n, None)
    else:
        path.write_bytes(old)
    if old_spec is None:
        spec_path.unlink(missing_ok=True)
    else:
        spec_path.write_bytes(old_spec)
    _set_current(ctx, before)
    await apply(hv)
    return {"ok": False, "error": f"the style did not work: {err}"}


async def use(hv, name):
    ctx = hv.ctx
    n = slug(name)
    if n in NORMAL or not n:
        _set_current(ctx, None)
        err = await apply(hv)
        return {"ok": not err, "done": "the badge shows its built-in face"} if not err else {"ok": False, "error": err}
    if n not in names(ctx):
        return {"ok": False, "error": f"no style named {name}", "kept": titles(ctx)}
    before = current(ctx)
    _set_current(ctx, n)
    err = await apply(hv)
    if err:
        _set_current(ctx, before)
        await apply(hv)
        return {"ok": False, "error": f"the style {title(ctx, n)} did not run: {err}"}
    return {"ok": True, "done": f"the badge's face is now the style '{title(ctx, n)}'"}


def listing(ctx):
    d = _dir(ctx)
    out = []
    for n in names(ctx):
        try:
            what = _what((d / f"{n}.lua").read_text(encoding="utf-8"))
        except OSError:
            what = ""
        out.append({"name": title(ctx, n), "what": what})
    return {"ok": True, "styles": out, "in_use": title(ctx, current(ctx)) if current(ctx) else "normal"}


async def remove(hv, name):
    ctx = hv.ctx
    n = slug(name)
    if n not in names(ctx):
        return {"ok": False, "error": f"no style named {name}", "kept": titles(ctx)}
    was = current(ctx) == n
    shown = title(ctx, n)
    (_dir(ctx) / f"{n}.lua").unlink()
    (_dir(ctx) / f"{n}.json").unlink(missing_ok=True)
    _set_title(ctx, n, None)
    if was:
        _set_current(ctx, None)
        await apply(hv)
    return {"ok": True, "done": f"removed the style {shown}" + (" (the built-in face is back)" if was else "")}


async def tool(hv, args):
    """badge_face_style."""
    action = args.get("action")
    if action == "list":
        return listing(hv.ctx)
    if action == "make":
        if not str(args.get("request") or "").strip():
            return {"ok": False, "error": "make needs request: the look the user wants, in their words"}
        return await make(hv, args.get("name") or "", args["request"])
    if action == "use":
        return await use(hv, args.get("name") or "normal")
    if action == "remove":
        return await remove(hv, args.get("name") or "")
    return {"ok": False, "error": f"unknown action {action}"}
