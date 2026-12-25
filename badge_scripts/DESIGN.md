# Badge UI and app design

An app describes what its screen shows. The badge draws it. The badge checks every app before
it is installed, and Jarvis keeps a copy of every app it has installed.

```
 app (Lua, sandboxed)      init / view / update / tick          ← Jarvis writes this
 ui libraries (Lua)        widgets, layout, hit targets, the app runtime, the check
 kernel (C)                gfx.scene: retained nodes, diff, clipped repaint, present
```

Policy (what a widget looks like, how a page is laid out, what a gesture means) lives in Lua.
Mechanism (keeping nodes, finding what changed, drawing pixels) lives in C. Every screen, the
shell's and the apps', is built by the same Lua libraries, installed over USB without firmware.

### Libraries

Each library has one job and uses only those listed before it:

| Library | Job |
|---|---|
| `theme` | colours and the screen contract (`ui.zones`): data only |
| `typeset` | text fitted to a width by measuring it: `fit`, `readout`, `lines` |
| `pen` | what one layout makes: scene nodes, hit targets and, for the check, what it judges; text, tabular values and pill controls |
| `shapes` | what a group holds: `rect`, `circle`, `arc`, `line`, `path`, `label`, `button`, `target`, `image`, `icon` |
| `rows` | the widgets that stack in a page, each a `measure` and a `draw` |
| `layout` | the engine: pages, groups, canvases and rows of rows; reuse; `layout.place(tree)` and `layout.hit(targets, x, y)` |
| `appkit` | the app runtime: `ui.app`, events in, `fx` requests out, ticks, frames, drags |
| `ui` | the one library an app uses: the builders, `ui.show` for the shell, and the above re-exported |
| `check` | the check (section 5), run by `appkit` while Jarvis tries an app on |

An app may `use` only `ui`, `facekit` and `sfx` of these (`abi/kernel.toml` `app_ui`), plus the
libraries Jarvis syncs. `screen` draws Jarvis's screens and data apps from data (on `ui`): the shell
uses it, and Jarvis writes it into each data app, since an app may not `use` it. The shell's own libraries (`chrome`, `library`, `apps`, `prefs`, `settings`,
`wifi`, ...) build on `ui`. `prefs` keeps the wearer's settings (volume, brightness, voice replies) in
the shell's own `store`; the kernel holds only their live values. An app's `brightness()` reaches the
shell as `app_light`, and `prefs` decides between it and the wearer's level. The kernel reports why the link is offline and why Wi-Fi failed as codes
(`abi/kernel.toml` `offline_reasons`, `wifi_problems`); `gestures.lua` holds the words the wearer reads.

A new widget is a `measure` and a `draw` in `rows.lua` plus its builder in `ui.lua`; a new shape is
one function in `shapes.lua`. The badge takes the library names a USB release carries, so adding or
splitting a library is a UI update (`scripts/badge.py ui-install`), never a firmware flash.

## 1. Kernel: `gfx.scene`

```lua
gfx.scene(nodes, bg) -> rects, pixels   -- draw this scene; only what changed is repainted
gfx.scene(nil)                          -- forget the last scene: the next one repaints everything
gfx.measure(text, size) -> width, drawable
```

`nodes` is a list of positioned primitives in canvas coordinates, drawn in order (later on top):

| node | fields |
|---|---|
| `{'rect', x, y, w, h, color, radius}` | filled, rounded when `radius` > 0 |
| `{'circle', x, y, r, color, filled, width}` | |
| `{'arc', x, y, r, from, to, color, width}` | degrees, clockwise from 3 o'clock (`ui.arc` counts from 12) |
| `{'line', x1, y1, x2, y2, color, width}` | round ends |
| `{'path', points, color, width}` | `points = {x1, y1, x2, y2, ...}`, a polyline |
| `{'text', x, y, text, color, size, align}` | `align`: left, center, right |
| `{'pixels', x, y, w, h, rgb565}` | |
| `{'indexed', x, y, w, h, indices, palette, mirrored}` | |
| `{'canvas', x, y, w, h, draw, rev}` | `draw(w, h)` paints with `gfx.*` from the node's corner; repainted when `rev` changes or something over it does |
| `{'image', x, y, w, h, key}` | a picture the firmware keeps (the shell's tile icons, an app's preview); repainted when its revision changes |

For every node the kernel keeps a 64-bit hash of all its fields and its bounding box. A new scene
is compared with the last one:

- a node whose hash is in both scenes, in the same order, is unchanged;
- every other node, old or new, marks its box dirty (a text's box reaches past its advance by the
  glyphs' overhang);
- dirty boxes are merged into at most 8 rectangles; past 60% of the canvas, everything repaints.

Each dirty rectangle is cleared to `bg`. Every node of the new scene that touches it is redrawn,
clipped to the rectangle. The scene is presented once. Nothing else is redrawn, so a stopwatch tick
repaints the digits and nothing more.

All primitives are drawn under a clip rectangle, which is the canvas outside a scene. In the app VM,
drawing calls (`gfx.rect`, `gfx.text` and the others) only work inside a canvas node's `draw`, so a
scene always matches the screen. `gfx.present`, `gfx.clear` outside a canvas, `gfx.compose`,
`gfx.release`, `gfx.roundrect` (`gfx.rect` takes a radius), `draw()`, `gfx._draws`, `gfx._pending`
and `gfx._has` are gone. `gfx.decode64` turns a picture's base64 into bytes.

## 2. What an app can call

An app's globals are: `print`, `now`, `use`, `store`, `battery`, `brightness`, `imu`, `tone`,
`melody`, `mic_level`, `voice_level`, `perf`, a restricted `gfx` (`scene`, `measure`, `canvas`, and
drawing inside a canvas node), plus the safe Lua libraries.

The event and service calls (`on`, `after`, `every`, `cancel`, `send`, `show`, `say`, `ask`,
`jarvis`, `clock`, `remember`, `recall`, `fetch`, `tell`, `status`, `picture`, `command`, `touch`)
are not globals, in the app or the shell. The kernel builds them into one runtime table: a library from
the system UI release gets it as its second argument when `use` runs it, and the shell's chunk as
its argument (with `sys` added). An app reaches them only through the `ui` runtime. The runtime's
`trial` is true while Jarvis tries the app on (`new@`, `edit@`, a Kept update).

## 3. The app model

```lua
local ui = use 'ui'

local function clock_text(ms)
  local t = ms // 100
  return ('%02d:%02d.%d'):format(t // 600, t // 10 % 60, t % 10)
end

ui.app{
  init = function() return {elapsed = 0, running = false, since = 0, now = 0} end,

  view = function(s)
    local shown = s.elapsed + (s.running and s.now - s.since or 0)
    return ui.page{
      ui.title 'Stopwatch',
      ui.big(clock_text(shown)),
      ui.note(s.running and 'Running' or 'Ready'),
      ui.buttons{
        {'toggle', s.running and 'Pause' or 'Start', main = true},
        {'reset', 'Reset'},
      },
    }
  end,

  update = function(s, e, fx)
    if e.type == 'tick' then s.now = e.now
    elseif e.tap == 'toggle' then
      if s.running then s.elapsed = s.elapsed + e.now - s.since end
      s.running, s.since, s.now = not s.running, e.now, e.now
      fx.sound(s.running and 'ok' or 'tick')
    elseif e.tap == 'reset' then s.elapsed, s.running = 0, false
    end
  end,

  tick = function(s) return s.running and 100 end,
}
```

- `init()` returns the state, a plain table. It may read `store`.
- `view(s)` returns a tree. It is called after every update that changed anything and must not
  change `s`.
- `update(s, e, fx)` changes `s` for an event `e` and asks for anything with an answer through `fx`.
- `tick(s)` returns how often the app needs ticks: milliseconds, `'frame'` for every display frame
  (games), or nil for none. The runtime starts and stops the timer, so an idle app costs nothing.
- `commands = {name = 'what it does'}` teaches Jarvis voice commands. The call arrives as an event
  and `update`'s return value is the answer.
- `full = true` gives the app the whole round screen (360) instead of the middle square (240).

### Events

Every event has `type` and `now` (ms).

| `type` | fields |
|---|---|
| `start` | after `init` |
| `tap`, `double_tap` | `tap` = the control's id, or nil; `x`, `y`; on a canvas or shape group with an id also `lx`, `ly` (local) |
| `drag` | `id`, `phase` (down, move, up, cancel), `x`, `y`, `lx`, `ly`: on nodes with `drag = true` |
| `tick` | `dt` |
| `frame` | `dt`, `n` |
| `gesture` | `name` (names.gestures) |
| `message` | `data` |
| `voice` | `phase` (idle, listening, thinking, speaking) |
| `link` | `state` |
| `heard` | `kind` (transcript, reply), `text` |
| `command` | `name`, `args` |
| an answer | `type` = the name given to `fx`, `ok`, `value` or `error` |

### Requests (`fx`)

Anything that answers later is a request. Its answer comes back to `update` as an event whose type
is the name the app gave.

| request | answer `value` |
|---|---|
| `fx.ask(prompt, name)` | text |
| `fx.clock(name)` | `{year, month, day, hour, min, sec, wday}` |
| `fx.fetch(url, name)` | a table (JSON) or text |
| `fx.recall(key, name)` | the value or nil |
| `fx.jarvis(tool, args, name)` | the tool's result |
| `fx.picture(url, name)` | `{w, h, data}`: show it with `ui.image` |
| `fx.after(ms, name)` | nothing: a one-shot timer |
| `fx.say(text)`, `fx.tell(text)`, `fx.status(text)`, `fx.remember(key, value)`, `fx.send(name, data)`, `fx.show(text, ms)` | no answer |
| `fx.sound(name)` | no answer: `ok`, `tick`, `chime`, `error`, ... (sfx) |

`store.get` and `store.set` are synchronous and called directly.

## 4. The ui library: trees

A tree is built from three kinds of nodes.

**Pages and widgets.** `ui.page{...}` stacks rows top to bottom inside the round glass. The library
measures every row, shares out the space, shrinks text that does not fit and keeps everything inside
the glass. Rows: `title`, `text`, `note`, `big`, `stat`, `buttons`, `choices`, `checks`,
`segments`, `dots`, `ring`, `bar`, `chart`, `image`, `group`, `canvas`, `gap`. `ui.row{...}` puts
rows side by side.

**Shapes.** `ui.group{w=, h=, id=, drag=, ...}` holds shapes placed freely in its own coordinates:
`ui.rect`, `ui.circle`, `ui.arc`, `ui.line`, `ui.path`, `ui.poly` (any filled shape, smooth edges), `ui.label`. Groups are how an app draws a
dial, a custom chart or a diagram. Each shape is a node, so only the shapes that change are
repainted.

**Canvas.** `ui.canvas{w=, h=, id=, drag=, rev=, draw=function(w, h) ... end}` paints with
`gfx.*`, from its own corner, for anything else: games, pixel art, freehand drawing. It is repainted
when `rev` changes.

**Components.** A component is a Lua function that returns a subtree.

`ui.chart{kind='bar'|'line', values, labels=, max=, min=}` and `ui.ring` are built from shapes, so a
chart updates one bar at a time. Its scale runs from 0, or below for negative values (bars hang from
the 0 line), and its labels thin out to every second or third bar rather than being cut.

Laying out is most of an update's time on the badge (its interpreter runs from a 16 KB instruction
cache over flash: a cold call costs tens of microseconds), so the library keeps what each surface's
last layout made: a row, or a shape that measures text (a label, a button), the same as last time
(compared with a snapshot) at the same place gives the same nodes and targets again without being
laid out. A plain shape (a circle, a line, a poly) is laid out afresh, which costs a third of comparing
and remembering it. A shape builder (`ui.circle{...}`) marks the table it is given and returns it,
copying nothing: one table is one shape, and the check refuses a table given as two. A big value (a clock, a timer,
a score) is one node a character with its digits in equal cells (tabular, as on a watch): it does not
jitter as it counts and a tick repaints only the digits that changed.

The tree is laid out into scene nodes and hit targets. `ui.app` keeps the targets: a tap goes to
the topmost box under it, else to the one control whose padding holds it. A list too long for its
space pages by itself (its "2/3 ›" control is the runtime's, never the app's); up to four choices
never page, while a checklist pages as any list. A page too tall even shrunk pages its rows the same
way, into at most three screens with its title on each (a row too tall to share a screen with the
title has one of its own); when the screen's main button is on another screen, the bottom row is that button
(it acts) and a small "›". A page that fits again opens on its first screen. A row taller than a
screen, or a page of more than three screens, is still the check's refusal.

## 5. The check: before install

The check runs the app as Jarvis installs it, on the badge in a sandbox of its own that is freed
after (the app then starts fresh, without the check's memory or anything it touched), and in the
simulator, the same code, without drawing and without waiting:

1. `init` and the first screen, `start`, answers to every request, three ticks if it ticks;
2. a gesture, a message, a voice phase (so a Reset has something to reset);
3. a tap on every control of the screen, twice round; after each, answers and a tick;
4. every request it made, answered with an error; more gestures, the link going and coming back;
   a drag on what is draggable; every command.

Answers are made up and deterministic (the clock runs from 09:05 on 2026-12-12 with `now()`, the
battery from 87% down 1% every 30 s, `brightness()` reads 60, `ask` answers text,
`fetch` answers what its URL really answered when Jarvis tried the app on, else `{}`). The store is a
scratch copy, so the check never writes the real one. Requests are never sent: for fetch, Jarvis keeps
what the last few URLs answered (server/jarvis/scripts/samples.py), and while it tries on an app that
fetches, the badge has them as the library `samples`. A URL the check lacks stops it with `ux-sample`
and the URL, which Jarvis fetches before trying again (up to four; then the rest answer `{}`). The
library goes when the install ends.

After every event the view is laid out and judged:

| rule | broken when |
|---|---|
| `ux-error` | `init`, `view`, `update` or `tick` raises; the message names the events that led there |
| `ux-glyph` | a text has a character the font cannot draw |
| `ux-cut` | the layout had to cut a text short |
| `ux-main` | more than one main button on a screen |
| `ux-corner` | a square rect covers a rounded rect's corner (a strip along its edge squares it), unless the strip's colour is what lies under that corner |
| `ux-contrast` | a text is too close in colour to what it stands on (contrast under 1.7:1 against the filled rect or disc under it, else the app's background) |
| `ux-layout` | two controls overlap, a control is under 40 px or outside the touch area, a page is too tall, text runs past the glass, overlaps text or crosses a control's edge |
| `ux-empty` | a group that takes a row draws nothing (its shapes given under a name, or none at all) |
| `ux-dead` | a control whose taps never change the screen or the state or ask for anything, in the rounds and as the first tap of a fresh start |
| `ux-slow` | an event takes more than 1.5 M instructions, ticks need more than 25% of a core, or every frame repaints more canvas than fits 33 ms (about 0.385 µs a pixel: a 240 px canvas fits, a 360 px one does not) |
| `ux-stale` | a screen showing the time or the battery % shows the same a minute later (only the ticks the app asks for run) |

A failure returns as the install error: every flaw the check found on that screen (each its rule and
what to change), the events that led there, and what the screen held, each text and control with its
place in px (`Screen (240 x 240 px): "Score 0" x 81..159 y 43..61; control plus x 12..117 y 155..199`).
It has 1000 bytes (`abi/kernel.toml` `error_text`): the flaws first, the screen in the room left. The
check stops at the first screen with a flaw; a crash or a slow event is told alone. The writer fixes
the screen and tries again. The wearer never sees a broken app. The check
takes milliseconds, so there is no try-on window. `check_app` (firmware/ear-voice/tests/host) is
the same kernel, fonts and libraries on the Mac: the corpus and the writer's examples run under it.

## 6. Jarvis writes apps

The writer's prompt documents the model above: state, view, update, tick, `fx`, the rows, shapes
and canvas. Tests hold it to `abi/kernel.toml` and to the `ui` library's own builders, and run every
example under `check_app`. The writer's lints catch before sending what is plain from the text: not
an app in the model, a runtime call an app cannot make (each says what to write instead), a library
the badge lacks, a request without its permission, a letter the font lacks.

## 7. The system UI

The shell's screens (Kept, settings, Wi-Fi, keyboard, picker, Jarvis's widgets, captions, the pull
panels) are trees too, shown with `ui.show(tree)`. The face and the halo are canvas nodes.

The system UI is one release installed over USB (`abi/kernel.toml` `system_ui`, in that order). The
firmware keeps no list of its own: it trusts the libraries a verified release names (at most
`ui_files`, one of them `shell`) and takes a release only when its shell loads and draws a frame.
With no release installed it runs its offline copy, the system UI it was built with.

Motion: the kernel fuses the IMU and sends the shell `on('motion', ...)` while it asks for the
sensor: 25 times a second while the badge moves, 5 while it is still (a held tilt needs only its
time). The shell's gesture detector stays in Lua (gestures.lua); no Lua timer polls the IMU.

Display: a present carries up to 4 rectangles. The compositor keeps up to 4 per layer and the LCD
sends each one, so two small changes far apart no longer send everything between them.

## 8. Apps on the badge

The kernel keeps app records (`app_catalog.c`); the shell decides what they mean (`library.lua`) and
draws them (`apps.lua`).

A record is an app's code, id and title, where it came from (a USB import or a signed Jarvis app:
every app Jarvis installs is a record, there is no other kind), and three fields the shell sets in one write: **kept**, a **name** (the wearer's,
also shown to Jarvis) and a **tag** only the shell reads. The kernel enforces what protects the
wearer and nothing else:

- an app runs, and Jarvis reads or updates it, only while it is kept;
- a running app stays kept, and a kept or running app is never deleted;
- a staged update applies only to a kept app, and only from the badge;
- after a crash at startup the app's automatic start pauses (recovery).

Everything else is the shell's. `library.lua` reads a record as one of three folders: **Kept** while
kept, **Trash** when tagged `trash`, else the **Inbox** (a USB import arrives there; Jarvis's apps
start in Kept). It allows the moves (delete only from Trash), checks names (1 to 16 bytes) and runs
jobs of more than one step (stop the running app, then move it to Trash). Changing how the folders
behave is a UI update.

## 9. Apps are never lost

Jarvis keeps every app version it has seen in its app vault: SQLite next to the device registry on
this Mac, the shared libSQL database for the Cloud. Each row holds the device, digest, title, code,
when it was installed and when it was deleted.

- On connect Jarvis reads the badge's Kept list and any revision it does not have yet; versions no
  longer listed are marked gone, and kept at least 30 days (an app's newest version always).
- `app_restore` (a Jarvis tool): "bring back the medicine app" finds the best match by title and
  installs its latest good version as a new app in Kept (the badge's Inbox is reachable over USB
  only). Without a title it lists the apps it can bring back.

## 10. Tests

- Kernel (`test_badge_script.c`): scene diff (unchanged nodes repaint nothing; one changed text
  repaints its box; removed, added and reordered nodes; canvas rev; clip), app VM globals.
- ui and the check in the kernel test (the stopwatch runs, repaints only its digits, a flaw refuses
  an app before it draws).
- The corpus (`tests/apps`) and the writer's examples under `check_app` (`tests/test_app_corpus.py`).
- The shell and apps in the simulator (journeys, navigation, performance), and on the badge through
  `scripts/ux_check.py`.
- The vault and `app_restore` (`tests/test_vault.py`, no model calls).
