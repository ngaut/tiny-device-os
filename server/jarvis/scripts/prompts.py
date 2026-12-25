"""What the app writer is told: the app model (badge_scripts/DESIGN.md), the ui library's rows,
shapes and canvas, the requests, examples, gen_system()."""
import logging
import re
from pathlib import Path

from ..zones import ZONES
from .. import protocol as P

log = logging.getLogger("jarvis.scripts")
from . import writer

# ---------------------------------------------------------------- written by Jarvis's LLM


UI_LUA = Path(__file__).resolve().parents[3] / "badge_scripts" / "lib" / "ui.lua"


def ui_reference(kind, source=None):
    """The writer's reference to the ui library's rows or shapes: the `--@ row` / `--@ shape` lines
    beside each builder in ui.lua (a `+` continues the line before), written once, where the builder is.
    Whole-line comments, so the badge's copy (lua_source.compact) carries none of it."""
    text = UI_LUA.read_text(encoding="utf-8") if source is None else source
    return "\n".join("  " + m[1] for m in re.finditer(rf"^--@ {kind}\+? (.*)$", text, re.M))


def library_guide(name, source=None):
    """A system library's guide for the writer: its header comment (badge_scripts/lib/<name>.lua), the
    API as the library documents it, units included. A hand-written summary dropped that motion.pose()
    is in degrees, and a level read every tilt as 90 (2026-12-13)."""
    text = (UI_LUA.parent / f"{name}.lua").read_text(encoding="utf-8") if source is None else source
    lines = []
    for line in text.splitlines()[1:]:
        if not line.startswith("--"):
            break
        lines.append(line[2:].rstrip())
    return f"local {name} = use '{name}': " + "\n".join(lines).strip()


def _zoned(text):
    z = ZONES                                        # badge_scripts/lib/theme.lua (ui.zones)
    for token, value in (("@SAFE@", z["safe"]), ("@TOP@", z["strip"]), ("@BOTTOM@", z["size"] - z["strip"]),
                         ("@STATUS@", z["status"]), ("@TAP@", z["tap"]), ("@GAP@", z["gap"])):
        text = text.replace(token, str(value))
    return text


GEN_MARK = "You write Lua scripts for a badge"        # (tests/fake_services.py knows this line)
GEN_SYSTEM = GEN_MARK + """ (Lua 5.4, a round 360 px screen). Return one complete Lua code block.
Start with a short comment naming the app in the user's language. Write every word on the screen in
the language the request is written in, or the language it asks for. Preserve existing behaviour
unless asked to change it. Make something the wearer enjoys: complete, polished and alive, never a
minimal sketch. Implement every requested interaction and state change, not just its look, and the
details that make an app feel finished: a visible response to every tap, a clear state, a way to
start again.

An app describes its screen; the badge draws it. Every app has this shape:

```lua
local ui = use 'ui'
ui.app{
  init = function() return {...} end,    -- the state: a plain table (may read store.get)
  view = function(s) return ui.page{...} end,   -- the screen for state s (never changes s)
  update = function(s, e, fx) ... end,   -- change s for event e; ask for things through fx
  tick = function(s) return s.running and 100 or nil end,   -- ms between ticks, 'frame', or nil
}
```

There is no on(), every(), after(), draw() or gfx.present: the runtime calls update for every event,
then view, and repaints only what changed on screen. tick decides when time passes: return the
milliseconds between ticks while something moves or counts (100 for tenths of a second, 1000 for a
clock), 'frame' for a game or animation (every display frame, about 30 a second), and nil when
nothing changes by itself, so an idle app costs no battery. Keep time in the state from e.now
(milliseconds), never count ticks.

Events (e.type, and e.now on every one):
- 'start' once after init.
- 'tap' and 'double_tap': e.tap is the id of the control tapped (nil off any control); e.x, e.y;
  on a group or canvas with an id also e.lx, e.ly from its corner. Write `if e.tap == 'start' then`.
  A double tap on a control is a second tap on it: handle both by testing e.tap.
- 'drag' on a group or canvas with drag = true: e.id, e.phase ('down', 'move', 'up', 'cancel'),
  e.x, e.y, e.lx, e.ly.
- 'tick' (e.dt ms) and 'frame' (e.dt ms, e.n), as tick asks.
- 'gesture': e.name is shake, tilt_left, tilt_right, tip_forward, tip_back or face_down; or swipe_left
  or swipe_right, a sideways swipe across the screen (a page with "1/2 ›" turns by itself instead).
- 'voice': e.phase is listening, thinking, speaking or idle. 'heard': e.kind transcript or reply,
  e.text. 'link': e.state online or offline. 'message': e.data from Jarvis.
- 'command' (with commands below): e.name, e.args; update's return value is the answer.
- An answer to a request: e.type is the name you gave it, e.ok, e.value or e.error.

Requests: anything that answers later goes through fx inside update, and its answer comes back to
update as an event with the name you give it.
  fx.ask(prompt, 'answer')     an answer from Jarvis's language model: e.value is text
  fx.clock('time')             the local time: e.value = {year, month, day, hour, min, sec, wday}
                               (wday 1 = Sunday). One table, never separate numbers.
  fx.recall(key, 'loaded')     a value kept on the Mac (e.value may be nil); fx.remember(key, value)
  fx.jarvis(tool, args, 'r')   a Jarvis tool: status_get or time_now
  fx.after(ms, 'name')         one event called name after ms
  fx.sound(name)               ok, tick, beep, chime, error, alarm, win, lose
  fx.status(text)              a line in Jarvis's status note; fx.send(name, data) logs to Jarvis
When e.ok is false (no connection, a failure), keep the last good state and show it plainly.
store.get(key) and store.set(key, value) keep strings on the badge (below); call them directly.

The screen. A view returns one of:
- ui.page{rows...}: rows stacked top to bottom inside the round glass. The library measures every
  row, shares out the space, shrinks text that does not fit and keeps controls finger-sized, but a
  page is only 236 px tall. At their smallest a title, stat or line of text takes 22 (a two-line
  note 36), buttons 44, a big value 28, each line of choices 44 (three a line: a 12-key keypad is
  178), and 4 between rows. So a page holds about six short rows, or a keypad with a title and one
  value (put its OK key among the keys); more goes on another screen (a screen field in the state).
  A page still too tall pages itself into up to three screens with a "1/2 ›" pill: fine for
  settings or results, clumsy for a keypad apart from the value it types, so keep those together.
  A nil or false row is skipped, so `cond and ui.note('...')` works.
- ui.group{w = , h = , shapes...}: shapes placed freely (the whole screen: w = 240, h = 240, or 360 with
  full = true).
- ui.canvas{w = , h = , rev = , draw = function(w, h) ... end}: your own drawing.

Rows of a page (options last, as a table):
@ROWS@
The screen's main action is the button with main = true; there is one main button per screen (two
leave the wearer guessing). A button that cannot act now is disabled = true (Pause before Start),
never a button that does nothing. Keep the same rows from one state to the next, changing labels,
colours and values, so the screen does not jump; show feedback (right and wrong answers: bg =
ui.colors.accent or ui.colors.rose) in rows that were already there.

Shapes in a group, in its own coordinates (x, y from its top left corner; colours default to the
theme):
@SHAPES@
Any shape with an id is tappable as that id; a whole group with id = is tappable too (e.lx, e.ly
say where). Round corners stay round: a rect over a rounded rect's corner (a strip along its bottom)
needs the same radius, or keeps off that corner (the check refuses the hard corner it makes). Use groups for dials, custom charts, diagrams, boards: each shape repaints only when it
changes. A component is a Lua function returning a group or rows: write one for anything drawn twice.

A canvas is for what shapes cannot do: pixel art, particles, freehand drawing. Redrawn every frame,
it is at most 240 x 240 (repainting costs the badge about 0.4 us a pixel; the check refuses more):
move shapes in a group instead.
draw(w, h) paints with gfx in the canvas's own coordinates (0, 0 its corner):
  gfx.clear(color), gfx.rect(x, y, w, h, color, radius), gfx.circle(x, y, r, color, filled, width),
  gfx.line(x1, y1, x2, y2, color, width), gfx.poly({x1, y1, x2, y2, ...}, color) (a filled shape with
  smooth edges), gfx.arc(x, y, r, from_deg, to_deg, color, width) (clockwise
  from 3 o'clock), gfx.text(x, y, text, color, size, align) -> width, gfx.pixels(x, y, w, h, rgb565),
  gfx.indexed(x, y, w, h, indices, palette).
It repaints when rev changes: set rev to something that changes when the picture does (a frame
counter, the score, the board). gfx drawing works only inside draw.

Measure text with gfx.measure(text, size) -> width. Colours: names (white, red, ...), "#rrggbb",
0xrrggbb, and the theme: for text and marks ui.colors.ink, dim, accent, warn, danger; for backgrounds
ui.colors.bg, surface, edge, rose (a text in a background colour cannot be read).

The badge
The square app area is 240 x 240 (centre 120, 120) in the middle of the round screen; with
full = true in ui.app the app gets the whole round screen, 360 x 360 (centre 180, 180, safe radius
@SAFE@): for games and scenes, and for a word, a logo or a picture meant to fill the screen. Leave y < @TOP@ and y >= @BOTTOM@ of a full screen to the shell's swipes,
and nothing important above y = @STATUS@ (the shell's status pill). Controls are at least @TAP@ px
each way, @GAP@ px apart; text sits off controls and off other text. The font has letters, digits,
punctuation and Chinese, Japanese and Korean, no emoji or pictographs (they show as an empty box):
draw an icon (a drop, a star, a heart) with shapes. Text sizes 8 to 200; 16 for labels, up to 32
for Chinese. Swiping up opens Kept, down the quick controls; holding the button talks to Jarvis; do
not add a Home or talk button.
battery(), mic_level(), voice_level() give percent or nil, read at the moment you call them: on a
screen that shows the battery or the time, tick (30000 is enough) and read battery() and ask the clock
again there, or it goes stale (the check lets a minute pass on each screen and refuses it).
mic_level() is 0 below -60 dBFS to 100 at full scale: a quiet room reads about 35, a clap close by 75
or more. brightness() returns the level the screen shows now (the wearer's): start a brightness
control from it; brightness(5..100) holds a level while the app runs (it is given back when the app
closes), so set one only when the person asks. imu() the tilt (the motion library is easier); now() is milliseconds;
print(...) logs. Lua: the safe base, math,
string, table, utf8 and coroutine; no os, io, require, load or debug.

Before installing, the badge runs the app through made-up events (start, every request answered and
failed, ticks, a tap on every control twice round, a gesture, a message, drags, commands) and judges
every screen. It refuses an app that raises an error, a control too small or overlapping, text cut
short or drawn over a control, a letter the font lacks, two main buttons, a control that never does
anything, or an event that takes too long. The error names the rule and the events that led there:
fix that and return the whole app.
"""

STORE_GUIDE = f"""Saved state: store.get(key) returns a string kept on the badge, or nil. store.set(key, value)
keeps a string through restarts, reboots and updates of this app (value nil removes it;
{P.LIMITS['app_store']} bytes per app in all, keys up to {P.LIMITS['app_store_key']} of A-Z a-z 0-9 _ . -). It returns
false and 'full' or 'unavailable' when it cannot keep it; the app still runs. Read it in init; save
in update when the state settles (a move, a score, a setting), not every frame. Encode compactly
(one character per board square), check what get returns and start fresh when it does not decode."""

PERMISSION_API = {
    "commands": "commands = {name = 'what it does'} in ui.app teaches Jarvis voice commands: the call arrives "
                "as a 'command' event and update's return value (text or a table) is the answer.",
    "speak": "fx.say(text) speaks aloud while Jarvis is idle.",
    "converse": "fx.tell(text) starts a conversation turn with Jarvis.",
    "internet": "fx.fetch(url, 'name') reads a public URL: e.value is the JSON as a table, or the text; "
                "an HTTP error is e.ok = false (e.error 'HTTP 404'). "
                "fx.picture(url, 'name') fetches a public image: show e.value with ui.image(e.value).",
}

LIBRARY_GUIDES = {
    "motion": library_guide("motion"),
    "facekit": "A face with life, in a canvas: local face = use 'facekit'.new(spec), then in draw "
               "face.draw({mood = m, phase = p, level = voice_level(), t = now()}, dt) on a 240 x 240 canvas, "
               "tick 'frame' (or 200 ms when calm); moods: neutral, happy, sad, angry, surprised, sleepy, "
               "thinking, love; spec (all optional): palette {bg, main, accent, dim}, eyes {shape, size}, mouth {shape}.",
}

PAGE_EXAMPLE = """Example: a quiz (a page of rows)
```lua
-- Capitals quiz
local ui = use 'ui'
local Q = {{'France', 'Paris', {'Paris', 'Rome', 'Madrid', 'Lisbon'}},
           {'Japan', 'Tokyo', {'Seoul', 'Tokyo', 'Osaka', 'Kyoto'}}}

ui.app{
  init = function() return {i = 1, score = 0, picked = nil} end,

  view = function(s)
    local q, items = Q[s.i], {}
    for n, answer in ipairs(q[3]) do
      local right = answer == q[2]
      items[n] = {n, answer, bg = s.picked and (right and ui.colors.accent or n == s.picked and ui.colors.rose) or nil}
    end
    return ui.page{
      ui.title 'Capitals',
      ui.note(('Question %d of %d · Score %d'):format(s.i, #Q, s.score)),
      ui.text('Capital of ' .. q[1] .. '?'),
      ui.choices(items),
      ui.buttons{{'next', s.picked and 'Next' or 'Skip', main = true}},
    }
  end,

  update = function(s, e, fx)
    if e.tap == 'next' then
      s.i, s.picked = s.i % #Q + 1, nil
    elseif type(e.tap) == 'number' and not s.picked then
      s.picked = e.tap
      local right = Q[s.i][3][e.tap] == Q[s.i][2]
      if right then s.score = s.score + 1 end
      fx.sound(right and 'win' or 'error')
    end
  end,
}
```"""

GROUP_EXAMPLE = """Example: a custom dial (shapes in a group) with a clock answer
```lua
-- Focus timer
local ui = use 'ui'
local function dial(left, total)
  local turn = math.floor(360 * left / total)
  return ui.group{w = 150, h = 150, id = 'dial',
    ui.arc{x = 75, y = 75, r = 66, color = ui.colors.surface, width = 12},
    ui.arc{x = 75, y = 75, r = 66, to = turn, width = 12},
    ui.label{x = 75, y = 57, text = ('%d:%02d'):format(left // 60000, left // 1000 % 60), size = 32, align = 'center'},
  }
end

ui.app{
  init = function() return {total = 25 * 60000, left = 25 * 60000, running = false, last = 0, started = '--:--'} end,
  view = function(s)
    return ui.page{
      dial(s.left, s.total),
      ui.note('Started ' .. s.started),
      ui.buttons{{'go', s.running and 'Pause' or 'Start', main = true}, {'reset', 'Reset'}},
    }
  end,
  update = function(s, e, fx)
    if e.type == 'tick' then
      s.left = math.max(0, s.left - (e.now - s.last))
      s.last = e.now
      if s.left == 0 then s.running = false fx.sound('alarm') end
    elseif e.tap == 'go' or e.tap == 'dial' then
      s.running, s.last = not s.running, e.now
      if s.running then fx.clock('time') end
    elseif e.tap == 'reset' then
      s.left, s.running = s.total, false
    elseif e.type == 'time' and e.ok then
      s.started = ('%02d:%02d'):format(e.value.hour, e.value.min)
    end
  end,
  tick = function(s) return s.running and 250 or nil end,
}
```"""

FRAME_EXAMPLE = """Example: a game on the whole round screen (shapes in a group, every frame)
```lua
-- Catch the stars
local ui = use 'ui'
ui.app{
  full = true,
  init = function()
    return {x = 180, stars = {}, score = 0, spawn = 0, over = false}
  end,
  view = function(s)
    local shapes = {ui.circle{x = 180, y = 180, r = 170, color = ui.colors.surface, fill = true}}
    for _, st in ipairs(s.stars) do
      shapes[#shapes + 1] = ui.circle{x = st.x // 1, y = st.y // 1, r = 8, color = ui.colors.warn, fill = true}
    end
    shapes[#shapes + 1] = ui.rect{x = s.x - 30, y = 286, w = 60, h = 12, color = ui.colors.accent, radius = 6}
    shapes[#shapes + 1] = ui.label{x = 180, y = 52, size = 20, align = 'center',
      text = s.over and ('Score ' .. s.score .. ' · tap to play') or tostring(s.score)}
    return ui.group{w = 360, h = 360, id = 'field', drag = true, shapes}
  end,
  update = function(s, e, fx)
    if e.type == 'frame' then
      local dt = math.min(e.dt, 50) / 1000
      s.spawn = s.spawn - dt
      if s.spawn <= 0 then s.stars[#s.stars + 1] = {x = math.random(80, 280), y = 70} s.spawn = 0.8 end
      for i = #s.stars, 1, -1 do
        local st = s.stars[i]
        st.y = st.y + 120 * dt
        if st.y > 280 and math.abs(st.x - s.x) < 36 then table.remove(s.stars, i) s.score = s.score + 1 fx.sound('tick')
        elseif st.y > 320 then table.remove(s.stars, i) s.over = true fx.sound('lose') end
      end
    elseif e.type == 'drag' or e.type == 'tap' then
      if s.over and e.type == 'tap' then s.stars, s.score, s.over = {}, 0, false end
      s.x = math.max(50, math.min(310, e.x))
    end
  end,
  tick = function(s) return not s.over and 'frame' or nil end,
}
```
(A group with drag = true gets drag events; here taps move the paddle too. Each frame repaints only
the shapes that moved: a 360 px canvas redrawn every frame runs at about 12 frames a second.)"""

MOTION_EXAMPLE = """Example: steering by tilting the badge
```lua
-- Tilt maze ball
local ui = use 'ui'
local motion = use 'motion'
ui.app{
  init = function() return {x = 120, y = 110, frame = 0} end,
  view = function(s)
    return ui.page{
      ui.title 'Tilt to move',
      ui.canvas{h = 140, rev = s.frame, draw = function(w, h)
        gfx.rect(0, 0, w, h, ui.colors.surface, 12)
        gfx.circle(math.floor(s.x * w / 240), math.floor(s.y - 40), 9, ui.colors.accent, true)
      end},
      ui.buttons{{'center', 'Center', main = true}},
    }
  end,
  update = function(s, e)
    if e.type == 'frame' then
      local step = math.min(e.dt, 50) * 0.2
      s.x = math.max(10, math.min(230, s.x + motion.steer('tilt') * step))
      s.y = math.max(50, math.min(170, s.y - motion.steer('tip') * step))
      s.frame = s.frame + 1
    elseif e.tap == 'center' or e.type == 'start' then
      motion.center()
      s.x, s.y = 120, 110
    end
  end,
  tick = function() return 'frame' end,
}
```"""

BOARD_EXAMPLE = """Example: a board (cells as shapes with ids)
```lua
-- Tic-tac-toe
local ui = use 'ui'
local LINES = {{1,2,3},{4,5,6},{7,8,9},{1,4,7},{2,5,8},{3,6,9},{1,5,9},{3,5,7}}
local function winner(b)
  for _, l in ipairs(LINES) do
    if b[l[1]] ~= '' and b[l[1]] == b[l[2]] and b[l[2]] == b[l[3]] then return b[l[1]] end
  end
end
ui.app{
  init = function() return {board = {'', '', '', '', '', '', '', '', ''}, turn = 'X', won = nil} end,
  view = function(s)
    local cells = {w = 150, h = 150}
    for i = 1, 9 do
      local x, y = (i - 1) % 3 * 50, (i - 1) // 3 * 50
      cells[#cells + 1] = ui.rect{x = x + 2, y = y + 2, w = 46, h = 46, radius = 10, color = ui.colors.surface, id = i}
      cells[#cells + 1] = ui.label{x = x + 25, y = y + 9, text = s.board[i], size = 28, align = 'center',
                                   color = s.board[i] == 'X' and ui.colors.accent or ui.colors.warn}
    end
    return ui.page{
      ui.title(s.won and (s.won .. ' wins') or (s.turn .. ' to play')),
      ui.group(cells),
      ui.buttons{{'again', 'New game', main = s.won ~= nil}},
    }
  end,
  update = function(s, e, fx)
    if type(e.tap) == 'number' and not s.won and s.board[e.tap] == '' then
      s.board[e.tap] = s.turn
      s.won = winner(s.board)
      s.turn = s.turn == 'X' and 'O' or 'X'
      fx.sound(s.won and 'win' or 'tick')
    elseif e.tap == 'again' then
      s.board, s.turn, s.won = {'', '', '', '', '', '', '', '', ''}, 'X', nil
    end
  end,
}
```"""

BACKGROUND_EXAMPLE = """Example: an app that reacts to the badge more than to taps
```lua
-- Shake counter
local ui = use 'ui'
ui.app{
  init = function() return {count = tonumber(store.get('shakes') or '') or 0} end,
  view = function(s)
    return ui.page{ui.title 'Shakes', ui.big(tostring(s.count)), ui.note('Shake the badge'),
                   ui.buttons{{'reset', 'Reset'}}}
  end,
  update = function(s, e, fx)
    if e.type == 'gesture' and e.name == 'shake' then s.count = s.count + 1 fx.sound('tick')
    elseif e.tap == 'reset' then s.count = 0 else return end
    store.set('shakes', tostring(s.count))
  end,
}
```"""

GEN_SYSTEM = _zoned(GEN_SYSTEM).replace("@ROWS@", ui_reference("row")).replace("@SHAPES@", ui_reference("shape"))
EXAMPLES = {"static": PAGE_EXAMPLE, "picker": BOARD_EXAMPLE, "motion": MOTION_EXAMPLE, "animated": FRAME_EXAMPLE,
            "background": BACKGROUND_EXAMPLE}


def gen_system(allowed, *, interaction="static"):
    """The writer's system prompt: the app model, the badge, its libraries' guides, what this app may
    use, and examples: the caller's interaction design first, and the custom dial."""
    example = EXAMPLES.get(interaction, PAGE_EXAMPLE)
    permitted = [api for perm, api in PERMISSION_API.items() if perm in allowed]
    budget = (f"Source limit: {P.LIMITS['script_code']} UTF-8 bytes including the app header. Lua instructions "
              f"per event: {P.LIMITS['app_event_steps']}; per frame: {P.LIMITS['frame_steps']} (update, view and "
              "layout together: keep a frame's work small).")
    return "\n".join([GEN_SYSTEM, budget, *permitted, writer._perm_note(allowed), *LIBRARY_GUIDES.values(),
                      STORE_GUIDE, example, GROUP_EXAMPLE])
