# Badge scripts

Lua for the badge: new behaviour without flashing new firmware. The badge's firmware is a small
kernel (`firmware/ear-voice/README.md`); two Lua states run on it:

- **the system shell**, `lib/shell.lua`: trusted (it alone has `sys()`), it draws the face, decides
  what a press of the screen means, shows Jarvis's widgets and sees gestures;
- **the active app**, a sandboxed Lua program launched from the catalog. It receives input from the shell.

What crosses between them, the kernel and Jarvis is listed in `abi/kernel.toml`.

```
badge_scripts/badge.lua                latest accepted server installation
badge_scripts/badge.memory.json        what it remember()ed (kept on the Mac)
badge_scripts/.history/badge-*.lua     the scripts before it (the last 20)
badge_scripts/lib/<name>.lua           libraries the badge keeps: a script loads one with use("<name>")

Only lib/ is tracked here. The other files are local user data, like devices.json.
```

On reconnect the badge reports the active revision. Jarvis preserves catalog selections. For the separate admin slot, if a readable, nonblank server copy differs, Jarvis sends the file, signed with the badge's own key over
this connection's nonces (so nobody else can send one, and an old one cannot be replayed). The
badge keeps it in flash (a file in its appdata directory, up to 128 KiB on ABI 8, replaced atomically and
CRC-checked; NVS, up to 8 KB, only on a firmware without the appdata partition) and runs it at
once, and after every restart. A missing, unreadable or blank server copy leaves the installed app alone.
Use Home or send an explicit stop while the badge is online. Removing the server file offline
does not queue a stop.

When the badge refuses a script (a syntax error, an error at its top level), it goes on running
the one it had, and `/api/script` answers 422 with the error and keeps the previous file.
After a crash or startup error the badge keeps the saved Jarvis app and pauses
automatic launch of that version. In Kept, hold the tile and tap Retry.
Successful launch enables startup again. Reconnecting can restore a missing library.

## Jarvis writes them

Ask Jarvis for a badge behaviour ("a ball I roll by tilting the badge", "让徽章在你说话
的时候显示爱心"). It calls its `badge_program` tool: Jarvis's LLM (`[llm]` in `config.toml`)
gets the API below, recent conversation, badge answers and the request. The interaction design selects the example, and the badge’s installed library hashes determine which library APIs Jarvis describes. For an edit the model also receives the verified source of the open app. It writes Lua, then
the badge checks it by loading it and running it for a moment (a syntax error or an error in its
first events comes back), and an error goes back to the LLM to fix, three tries at most. Only a
program the badge took is saved here; the one before goes to `.history/` (the last 20).
When none works, the badge keeps what it had. An explicit reset stops a generated app and keeps it in Kept. Resetting the separate admin script clears that slot. Going Home preserves the installed sources. The prompt is
`GEN_SYSTEM` in `server/jarvis/scripts.py`.

## On the badge: the power key and home

The kernel counts clicks less than 400 ms apart. A hold of 250 ms or longer cancels the click sequence and starts talking.

| | |
|---|---|
| hold the physical key | talk to Jarvis. Screen holds never start voice input. |
| swipe up from the bottom rim | Open Kept over the running app. Swipe down to return. |
| swipe down from the top rim | Open quick controls. Swipe up to return. |
| double-press the power key | Go Home. The app stops and both stored copies survive reconnecting. |
| say “Jarvis” | Start a voice turn without touching the badge, including screen-off standby. Pause after your command to receive a spoken reply. |
| press once | screen off; voice wake and touch remain available. If the wake detector failed, the key wakes it from deep sleep. |
| three quick clicks | power off on release. Touch stays disabled until you press the physical key. |

While Jarvis listens, thinks or speaks, a soft activity ring marks the screen edge.
The current app keeps drawing and receiving touches. Voice does not replace it with the face.

## By hand

Change a script while Jarvis runs (local admin API):

```
curl -s localhost:8765/api/script -H 'content-type: application/json' \
     -d '{"code": "on(\"start\", function() face(\"happy\") end)"}'
curl -s localhost:8765/api/script-msg -H 'content-type: application/json' \
     -d '{"data": {"hello": 1}}'                     # to on("message")
curl -s localhost:8765/api/scripts                   # the file, the badge, events
```

`/api/script` saves the file and sends it to the badge now; `"code": ""` removes it.

## The API

The whole list is in `firmware/common/badge_script/include/badge_script.h`:

| | |
|---|---|
| `print(...)`, `now()` | log; milliseconds since boot |
| `after(ms, fn)`, `every(ms, fn)`, `cancel(id)` | timers (16; `every` at least 20 ms; a failing `every` stops) |
| `on(event, fn)` | `start`, `phase` (listening / thinking / speaking / idle), `link`, `text` (transcript / reply), `message` (from Jarvis), `touch` (tap / double_tap), `mood` (the face's mood as the screen shows it), `gesture` (below) |
| `face(mood)` / `face(nil)` | hold a mood on the screen while Jarvis is idle / give it back |
| `show(text [, ms [, color]])` | a line of text on the screen |
| `draw(shapes)` / `draw(nil)` | its own picture instead of the face: fill, circle, rect, line, arc, text (on the canvas; native rasterization; no 64-command ceiling) |
| `picture(url)` | a public image from the web, on the screen (needs `internet`) |
| `tone(freq, ms [, vol])`, `melody(notes)` | beeps and tunes through the speaker (not while Jarvis speaks) |
| `battery()`, `mic_level()`, `voice_level()`, `brightness(pct)` | the battery, how loud it is around, how loud Jarvis's voice is (0..100, 0 unless speaking), the backlight |
| `say(text)` | Jarvis says it aloud (phase `speaking` meanwhile; the user talking interrupts it) |
| `ask(prompt, fn)` | an answer from Jarvis's language model (prompt up to 64 KB, answer up to 16 KB, one question at a time) |
| `jarvis(tool, args, fn)` | one of Jarvis's tools: badge_face, status_get, time_now |
| `tell(text)` | a whole conversation turn, like something the user said but marked "(from the badge program)" |
| `command(name, description, fn)` | teach Jarvis a new command: its language model calls `fn(details)` as a tool |
| `status(text)` | a line in Jarvis's status note, so it knows what the program is doing |
| `fetch(url, fn)` | a public web page or API through the Mac (never the Mac or the LAN, also checked when connecting); JSON up to 15 KB and 7 levels as a table, else the first 15 KB of text |
| `clock(fn)`, `remember(key, value)`, `recall(key, fn)` | the local time; values kept on the Mac |
| `send(name, data)` | a `script_event` to Jarvis (shows in its log and `/api/scripts`); 16 KB of JSON, 20 at once then 10 a second; false when not sent |

| `on("frame", fn(dt_ms, n))` | every display frame (up to 60 a second) while the program has it: realtime programs, games |
| `touch()` | the finger now: down, x, y on the canvas (a press on it is the program's while it holds the screen; screen holds stay with the interface. The top and bottom edges are reserved for navigation) |
| `gfx.canvas`, `gfx.clear`, `gfx.rect`, `gfx.text`, `gfx.pixels`, `gfx.present`, `gfx.release` | the round screen, 360 x 360: a script draws on the 240 x 240 square in the middle (the default; `gfx.clear` and `draw`'s fill colour the ring around it too) or, after `gfx.canvas(360)`, the whole circle (centre 180, 180); `present()` shows what changed; text of any size from 8 to 200 px (the 16 and 32 px fonts, scaled smoothly) |
| `imu()` | the badge now, held upright with the screen toward you: pitch (tip, + = the top edge away), roll (tilt, + = the right side down), yaw (turn, + = right; drifts slowly), in degrees; rates (deg/s), acceleration (g), still; nil without an IMU. Easier: the `motion` library |
| `on("gesture", fn(name))` | `"shake"`, `"tilt_left"`, `"tilt_right"`, `"tip_forward"`, `"tip_back"`, `"face_down"` from the badge's own detectors (a pose held a moment; Jarvis gets them too: standing instructions on them) |
| `perf()` | frames, fps, Lua time per frame, frames over budget, touch to present, present to screen |
| `use(name)` | a library kept on the badge (below), run once; returns what it returns |

The requests through Jarvis are rate-limited per badge (`RATES` in `server/jarvis/scripts.py`).

Plus `string`, `table`, `math`, `utf8`, `coroutine` and the safe base functions. No `io`, `os`,
`require`, `load` or `debug`: a script cannot touch files, the network, keys or audio.

A new script gets the current `link` and `phase` right after `start` (they are otherwise
sent only when they change).

Realtime: the screen asks for a frame every display frame (60 Hz while a program has
`on("frame")`; the platform's fast loop is on then) and the script's task runs it at once: the
latest touch (read fresh at the start of the frame), the program's handler, `gfx.present()`, and
the screen redraws only the rectangle that changed (on the badge the milliseconds from a press
to the screen are not measured yet). A frame has its own budget (60 000 instructions); the
Lua state uses generational garbage collection, for short pauses.

Limits on the badge: 128 KiB of UTF-8 source on ABI 8 (32 KiB on earlier firmware), 256 KiB of Lua VM memory, 20 million VM instructions per app startup/event call since ABI 7 (200,000 on ABI 6), 40 nested C calls (`pcall`, callbacks from `gsub` or `table.sort`,
metamethods), 16 timers. Lua pattern matching counts toward the instruction budget. Tile previews and shell actions retain a 200,000-instruction budget. Over a limit the call gets a Lua error; errors are reported to Jarvis as
`script_error` and the badge carries on. The script runs on its own task (96 KB stack in PSRAM).

## Libraries and the shell

The badge loads twelve system modules as a single release. This keeps navigation,
drawing and touch targets on the same version. A validated release in writable
storage takes precedence over the firmware recovery copy. Individual library
sync from the Mac or cloud cannot replace these modules.

After installing firmware with the JUI1 loader, close open panels and run this
from the repository root using Python with pyserial.

```sh
python scripts/update_badge_ui.py --badge A1:B2
```

The USB installer reads apps, chrome, display, keyboard, settings, shell, widgets
wifi, facekit, gestures, sfx and ui from `lib/`. Use trusted sources and a trusted USB host. The shell has
system privileges. The SHA-256 checksum detects incomplete or damaged transfers
and does not authenticate the publisher.

The badge starts the candidate shell, verifies the saved record and acknowledges
the installation. On startup failure it reloads the previous shell. The app VM
keeps running. An app that already imported display keeps its copy until its next
launch. The UI update needs no Wi-Fi, firmware write or reboot. To discard the
writable UI and load the built-in version, add `--recover`. Recovery can close an
open panel. A corrupt or unusable UI at boot falls back to the built-in version.

Other libraries still sync through Jarvis using a serialized storage worker. File writes never block the network loop; acknowledgement follows the durable save. App-library updates do not restart the shell. Custom face changes wait until voice, playback and user input are idle. A script loads a library with
`use "<name>"` once per session. Subsequent calls return the same value.

| | |
|---|---|
| `shell` | the system shell (above); a program must not `use` it |
| `gestures` | the shell's gesture detectors: shake, tilt, tip, face down, from `imu()` |
| `facekit` | draws a face style from a short description (`badge_face_style`); the shell's default face |
| `core` | `on(event, fn)` stays one handler per event for the program, while libraries add their own with `core.listen(event, fn)` |
| `display` | interactive screens with automatic presentation, tap targets and updates to individual regions |
| `ui` | shape lists for `draw()`: `ui.countdown{title, left, total, color}`, `ui.card{title, text}`, `ui.counter{title, value}`, `ui.list{title, items}`, `ui.progress{title, value, max}`; `ui.clock(ms)` (the shell draws Jarvis's widgets with it) |
| `sfx` | `sfx.play(name)`: beep, tick, ok, error, chime, alarm, win, lose |
| `motion` | the badge in the hand: `motion.pose()` ({tilt, tip, turn, still, face_down}, degrees from where it was at the start or `motion.center()`), `motion.steer(axis, range)` (-1..1 for games, axis `'tilt'` (default), `'tip'` or `'turn'`, range 30), `motion.on(name, fn)` (`'shake'`, `'tilt'` fn('left'/'right'), `'tip'` fn('forward'/'back'), `'face_down'`, `'still'` fn(seconds)), `motion.off(name)`, `motion.available()` |

### Drawing a screen that changes occasionally

`display` owns the shared palette, labels, buttons, pills, rows, footers, rendering and hit map.
All badge-owned screens use it; `chrome` adds only system-specific elements such as app tiles
and the voice indicator. `ui` builds card/countdown shapes using the same palette.
Use `display` for menus, buttons and readouts. Each Lua VM keeps one active view.
The shell and the running app have separate views. A screen can update directly
from a tap or timer without a frame loop.

```lua
local d=use 'display'
local count=0
local function paint(full)
  if full then d.control('add',30,156,180,52,'Add',d.accent) end
  if d.region('count',0,40,240,76,count) then d.label(120,44,count,d.ink,60,230) end
end
local function update() d.render('counter',paint,false,0) end
update()
on('touch',function(kind,x,y)
  if d.hit(x,y)=='add' then count=count+1 update() end
end)
```

- `d.render(view,paint,force,interval_ms)` owns the 240-pixel canvas and presents once if anything changed. Changing views or passing `true` for force clears the screen and rebuilds the hit map.
- Omit the interval for a static screen. Repeating `d.render(view,paint)` on the same view skips the paint callback, even after a tap changes Lua state. Call `d.render(view,paint,true)` after a tap or asynchronous reply for a full redraw. Pass zero as the interval to compare values on every call, or a positive interval to limit how often the callback runs. `d.refresh()` makes the next call due immediately. Use `every()` for a clock. The library starts no timers.
- Draw fixed content when `full` is true. Use `d.changed(id,...)` for elements that paint their own background, or `d.region(id,x,y,w,h,...)` to clear the old pixels first. Give each region a distinct ID and pass the scalar values shown on screen.
- When targets move or become disabled, begin the callback with `full=d.layout(...)` and pass the values that determine the layout. Draw controls with `d.control(id,x,y,w,h,label,color)`. Resolve taps with `d.hit(x,y)`.
- To make a compact button easier to tap, use `d.control('add',30,156,180,44,'Add',d.accent,nil,10)`. The final argument adds 10 pixels on all sides. Use `{top=12,bottom=12}` to expand only those sides. Custom controls accept the same option in `d.target(x,y,w,h,id,padding)`. A visible control takes priority. Where only the margins of different controls overlap, neither fires. Leave space between destructive actions and the buttons that open them.
- Use `d.row(id,y,label,last)` for navigation or `d.toggle(id,y,label,on)` for a boolean. Each is a single full-width, 49px target. Set y between 0 and 191. Keep the value in app state, change it on `d.hit`, and redraw. Use `d.pill(id,x,y,w,h,label,color,bg,pad,size)` for other actions.
- Use `d.lines(text,size,width,maxLines)` for measured wrapping with explicit line breaks and an ellipsis on overflow. For values use `local text,px=d.readout(value,size,width,minSize)`. It shrinks to the minimum (16 by default) before truncating. Pass both values to `d.label`.
- The shell uses `d.back(id,label)` for navigation. `d.footer(id,x,y,w,h,label,color,left,right,rim,style)` expands a bottom action toward the round display rim without changing its visible size. Use it for text-only footer actions too; optional `style={bg=d.bg,size=18}` preserves their appearance while sharing the same touch coverage.
- `d.control` uses the same rounded renderer as `d.pill`, with compact 16px labels. There is no separate outlined-button renderer.
- Use `d.text_action(id,x,y,w,h,label,color,pad,size)` for text actions such as Clear, Show/Hide and Remove. It fits the label inside its registered touch area, including outside the central square. Plain `d.label` text is not interactive.
- Use `d.segments(x,y,w,h,{{id,label},...},selected_index,pad)` for compact grouped choices such as brightness. The full width of each segment responds; selection never moves its targets.
- After releasing the screen or drawing outside the library, force the next render. Keep raw `gfx` and `on('frame',...)` for games and continuous motion.

The system shell calls `d.capture(x,y)` on finger down and `d.release()` on release or cancellation. While captured, the shared renderer defers repainting that view, keeping its visible labels and hit map stable through status polling or scan reordering. A different view cancels the capture. A small excursion into
empty space can return to that control. Release allows 8 pixels of drift
through `d.retains(id,generation,x,y)`. This never selects a neighbour or
disabled control. Crossing another control, changing the screen or dragging
40 pixels cancels the tap. Navigation gestures use the same retention rule.

### Native shapes and rendering budgets

This release requires firmware with kernel interface **5**. Flash that firmware before
installing its UI package. Jarvis refuses to sync these libraries or generate new apps
for older firmware; it preserves existing apps and libraries.

`gfx.circle(x,y,r,color,filled,width)` draws a disc or an inward ring (default width 2).
`gfx.line(x1,y1,x2,y2,color,width)` draws a round-ended stroke (default width 2).
`gfx.arc(x,y,r,start_deg,end_deg,color,width)` draws an inward ring segment clockwise;
zero degrees points right, 90 points down, equal angles give a full ring (default width 4).
`gfx.roundrect(x,y,w,h,color,radius)` fills a rounded rectangle (default radius 12).
Coordinates are floored; shapes clip to the selected canvas before rasterization.
They do not present automatically. Use `gfx.present()` or the shared renderer.

`display.box`, `display.circle`, `display.line` and `display.arc` use these native painters.
`draw(shapes)` uses the same painters, clears the background and presents the finished picture.
There is no fixed command count; Lua memory and computation limits still apply.

The device and host tests use **20,000,000 instructions per foreground app startup/event call** and
**60,000 per frame callback**. Native painting has a separate **2,073,600 pixel-visit
budget per call** (16 full 360×360 screens, including scanning and palette validation).
Repeated overdraw cannot bypass Lua limits by moving work into C. `perf().instructions`
reports the current call in 1,000-instruction blocks; `perf().draw_pixels` reports native work.
Cache static drawing and update only changed content. Spread expensive AI/search across
callbacks so touch, audio and networking remain responsive.

### A shared breathing glow

The shell and apps use `display.halo(options)`. Create the painter once, then
call it with milliseconds while drawing your screen. It paints only the outer
28 pixels of the round display, restores your canvas size, and leaves touch
targets alone. It does not present or start a timer.

The system keeps this ring over apps and the home face. System panels use their
reserved top status indicator so headings, tabs and navigation stay readable.

```lua
local d=use 'display'
local glow=d.halo{period=10000, colors={0xa399f5,0xf396c1,0xfabb90,0x7cdcbe,0x64cbed}}
local last=-125
on('frame',function()  -- eight frames per second is enough for this slow breath
  local t=now()
  if t-last<125 then return end
  last=t
  d.compose(function()
    gfx.clear(d.bg)
    d.label(120,100,'Ready',d.ink,24)
    glow(now())
    gfx.present()
  end)
end)
```

Both options are optional. `period` is at least 4000 ms; `colors` contains 2–8
RGB integers. To change status colors, call `glow(now(), colors)` with a different
predefined color table; omit it to restore the original colors. Reuse these tables
without mutating them. One painter reuses its buffers across color changes.
Redraw the background when stopping the glow. `d.compose(fn)`
combines nested `gfx.present()` calls into one completed frame, avoiding a flash
between the background and an overlay.
It uses `gfx.compose(draw,...)` in the native renderer, so instruction-limit and
coroutine failures cannot leave presentation disabled for later frames. Both
`gfx.compose` and `gfx.indexed` must be present in the firmware for this release.

The mask is generated by `python3 scripts/generate_halo_mask.py`, with smooth
radial falloff and dithering for the RGB565 screen. Runtime geometry is shared;
each painter keeps only its own small palettes. The firmware's
`gfx.indexed(x,y,w,h,indices,palette)` draws byte-indexed sprites directly, using
a little-endian RGB565 palette of 1–256 colors. The glow requires firmware with
that primitive; its design and animation remain in writable Lua.

The system ring uses this same painter: multicolor for an active voice turn,
amber for a lost connection or automatic retry, and soft coral for registration,
identity or approval problems requiring attention. Connection colors breathe
over ten seconds and disappear after recovery. Swipe down to read the reason
in Quick Controls; the ring adds no tap target and leaves the app running.
Background connection and idle-phase events never wake a sleeping screen.
UI replacement preserves an already-sleeping screen. Key, touch and voice wake
restore the native brightness preference using `brightness()`; the shell does
not retain its own brightness copy across sleep or replayed startup events.

"Show a 25-minute countdown" needs no program at all: Jarvis's `badge_show` tool sends the widget to
the shell (`shell_msg`) and it shows at once (a tap closes one; a countdown rings, can have Jarvis say
something, and tells Jarvis `widget_done`; while the app holds the screen, a widget is one line over
it). A program written for the badge only needs to do what the widgets cannot.

Text uses the platform font and a fallback generated from Noto Sans CJK's complete printable
Unicode cmap, including simplified/traditional Chinese, Japanese, Korean and supplementary
characters. `server/jarvis/data/badge_builtin16.txt` lists the actual non-ASCII coverage.
Each fallback glyph scales from its own font size, including at size 32 and larger.
Unsupported characters occupy space and draw a visible replacement box; they never silently
disappear. `badge_show` reports missing font coverage. Glyph coverage is finite; complex-script
shaping and color emoji are not supplied by this renderer. Kernel interface 6 pairs this font
manifest with the firmware. Regenerate both using `firmware/ear-voice/tools/gen_zh16.py`;
do not maintain application-specific character lists.

The badge reads its own IMU (the QMI8658, through `sugarat_imu` on the touch controller's I2C
bus, 100 Hz) into the fusion of `firmware/common/motion`; the shell sees the gestures in it
(`lib/gestures.lua`).
The first app read, including through `motion`, requests the sensor until
that app stops. Screen-off standby preserves these readings. System gesture
events run only while awake. Before the first sample or after a 250 ms gap,
`imu()` and `motion.pose()` return nil and steering returns zero. Retry on
the next frame. Pitch is near 0 upright and 90 face up. Center steering in
the playing position. Heading drifts and becomes unreliable with the right
edge pointing vertically. See [USB motion diagnostics](../USB_DEBUG.md#motion).

## Private app directory

Swipe up from the bottom edge to open Kept, then tap Inbox to review new apps.
Swipe sideways in details to browse apps. Inbox shows six previews per page. Tap to toggle selection,
swipe sideways to change pages, then tap Keep or Remove. Clear, beside the selection count at the top, deselects the folder across pages.
Tap To Trash to move the selection. After the badge verifies the save, tap
View Trash or Done. If saving fails, retry the remaining selection.
In Kept, tap a tile to launch. Tap Edit to select apps, then Move to Trash. The confirmation identifies when the running app will stop. Done exits selection. Each preview has a short label. Similar generated titles use a distinguishing
word or number. Hold a tile to manage it. Swipe sideways to browse apps
in the folder. Tap the folder name at the top to return to the grid.
More offers Preview, Rename and App info. App info shows the name,
description and ID. A stopped Kept app also offers Move to Inbox in More.
Rename saves up to 16 UTF-8 bytes separately from the app, keyed by its source hash;
this holds 16 ASCII characters or fewer multibyte characters. Delete removes a whole character.
Grid labels never change the saved name or source. Cached thumbnails and full previews join
the shell's framebuffer transaction, so overlays cannot overwrite them with placeholders.
Preview draws one frame in a disposable sandbox
without Jarvis calls, sound, or access to the active app. Tap to return.
Keep files the entry in Kept. Remove requires confirmation and moves it to
Trash. Select several tiles in Trash and tap Restore for Kept or To Inbox for review. Close returns to the running app.

In Trash, tap **Empty Trash** and check the count before confirming. This
deletes the badge's source files and verifies both live and recovery copies
are gone. It frees their file storage but does not securely erase flash.
Retry continues with the remaining entries after an error. Mac originals
are untouched. Older firmware with immutable apps can only hide entries.

User apps live in writable storage and run offline. Send one or more files
over USB with the badge ID or its last four hex digits.

```sh
.venv-usb/bin/python scripts/send_app_to_inbox.py --badge A1:B2 /path/to/app.lua
```

The uploader reads the originals and pauses the local USB bridge during transfer.
The badge checks the SHA-256 digest and reads back the file. Changed versions
arrive in Inbox for review. An identical file keeps its current folder and
number. There are 64 local slots, each up to 128 KiB on ABI 8. Vacant slots can be reused.
A separate slot holds the saved Jarvis app. Emptying that slot parks automatic
app sync until you explicitly install a new app.

CMake runs `scripts/bundle_system_libraries.py` to generate the offline shell and shared library bundle
in the build directory. Firmware builds ignore
old private app includes. Before replacing firmware on a badge with bundled
apps, import the sources to keep. Updating the firmware alone cannot migrate
a catalog that exists only in the previous firmware.

Swipe up from the bottom edge for Kept. When Kept is empty, tap Open Inbox to choose apps. Swipe horizontally
between pages of six snapshots. Tap a tile to launch, or hold it for half
a second and release to open details. The amber border and play symbol mark the running
app. Tapping it resumes the app. In its details, **Remove** asks whether
to stop the session. **Cancel** keeps it running. **To Trash** stops it
and moves the saved source to Trash. Restoring the app starts no session.
Run starts a fresh
local session. Tap Resume or drag the grid down to return to the current app.
Opening the panels preserves the app's frame callbacks and timers. While a
panel fully covers the app, the app targets 15 frames per second. As soon as
the panel moves, the target returns to 60. The scheduler spaces out expensive
frames using their measured render time so the shell can respond to input.
The display finishes each transfer before reusing its pixels. Timers and
touch events run independently of transfers. Use
`dt_ms` or `now()` for motion and elapsed time because the actual frame rate
depends on how much drawing the app does. Launching
a different app ends the previous session. Double-click the button to stop the app. Local apps cannot call
Jarvis or replace the saved server app. Jarvis creates each new app in its own writable Kept slot. Editing updates the open app in place. Reboot can reopen the selected generated app. The separately installed admin script has its own slot. Scripts
that wait for input or a timer may have no first-frame preview.

An app that calls `touch()` or registers `on("touch", fn)` owns presses on its
canvas. Say “Jarvis” or hold the physical button to talk to Jarvis. The first tap arrives
immediately. A second tap within 400 ms and 16 pixels arrives as `double_tap`.
Handle both kinds when each press should count, such as on a counter or keypad.

## Quick controls and connection details

Swipe down from the top rim for quick controls. Tap Jarvis status for diagnostics
or Wi-Fi to choose a network. Low, Mid and High set brightness to 20%, 60% and
100% for this boot. Swipe up to return. Both panels track the drag.
Pull back before lifting your finger to cancel.

Tap Speaker to adjust output in 10% steps. Mute and Unmute remember the previous
level across restarts. Hold-to-talk still works while the speaker is muted.
Settings → Controls & Help lists the button and swipe gestures.

Open **Wi-Fi → Saved** in Quick Controls or **Settings → Wi-Fi & Jarvis →
Saved networks**. With one record, tap its card to manage it. With several,
tap a name for details. Connected and Joining describe the badge's Wi-Fi link.
Nearby and Not seen describe the latest scan. Hidden or distant networks can
still be tried manually. A scan or Cloud failure never deletes a password.

To forget several records, tap **Edit**, select names, then tap **Review**.
Read the full names and tap **Forget**. Cancel returns to your selections.
The badge checks each removal before starting the next. Closing the panel
during removal stops any remaining requests. If storage fails, check the
remaining list before retrying.

Batch selection excludes the connected or joining network. To forget that
network, open its details and confirm the disconnect warning. Change password
requires a successful connection and an IP address before replacing the
saved password.

Swipe down from the top edge for Quick Controls, then tap the connection row.
Tapping the screen edges or connection message does not navigate.
The face has no colored status bar. Connection status is available in Quick Controls.
The panel shows the destination, network, elapsed time in the current
state and request count during pairing. It suggests a next step for common
errors and labels earlier failures separately after reconnecting.
When offline, Retry now skips the retry delay and keeps the saved key.
Automatic recovery scans before joining and skips saved networks that are not visible.
When none are nearby, the next discovery scan is in 15, 30, then at most 60 seconds.
Retry now scans immediately; manual selection can join a hidden network.
With no saved Wi-Fi network it opens the network picker. Back returns to
the previous panel. Swipe up from the bottom to dismiss.
Choose Wi-Fi in Quick Controls to manage networks. To erase the registration, choose Settings → Wi-Fi & Jarvis → Advanced → Reset pairing → Erase key. This changes the cloud fingerprint. A server approval wait is
shown only after a legacy server explicitly reports it.

### Hands-free voice

The firmware runs the pinned ESP-SR Jarvis model locally. Only a detected wake
phrase or physical button hold starts sending a voice turn to Jarvis Cloud.
The screen turns off after 30 seconds of inactivity; the microphone and detector
remain powered. This standby uses more battery than deep sleep. Three clicks
still power off, disabling voice and touch wake.

A broad cyan ring breathes slowly while listening, purple while thinking, and green during
speaker playback. The app stays visible, running and touchable underneath.
Settings → Sound & voice → Voice replies switches spoken answers on or off.
This preference survives restarts and leaves app sounds alone. The trusted shell
reads or changes it with `sys('voice_replies', enabled)`. Spoken answers also
respect the speaker volume and mute setting. Recognition
is suppressed while the speaker plays to avoid waking on Jarvis's own voice.

The trusted shell can query `sys('wake_word')` to show the wake hint only when
recognition is ready. `sys('backlight', 0)` turns the display off without losing
the chosen brightness. The `standby` event requests screen-off; `voice_wake`
restores it and indicates whether the Cloud turn started. Voice endpointing
stops after 1.2 seconds of silence following speech, five seconds without a
command, or a maximum 15-second recording.
