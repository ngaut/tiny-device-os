# Badge scripts

Lua for the badge: new behaviour without flashing new firmware. The badge's firmware is a small
kernel (`firmware/ear-voice/README.md`); two Lua states run on it:

- **the system shell**, `lib/shell.lua`: trusted (it alone has `sys()`), it draws the face, decides
  what a press of the screen means, shows Jarvis's widgets and sees gestures;
- **the active app**, a sandboxed Lua program launched from the catalog. It receives input from the shell.

What crosses between them, the kernel and Jarvis is listed in `abi/kernel.toml`.

```
badge_scripts/lib/<name>.lua           libraries the badge keeps: a script loads one with use("<name>")
badge_scripts/.revisions/<sha256>      every Jarvis app version installed (local data)
badge_scripts/memory.json              what apps remember()ed and the user's facts (memory.py; local data)

Only lib/ is tracked here. The other files are local user data.
```

Every app Jarvis installs is a Kept app on the badge, signed with the badge's own key over this
connection's nonces (so nobody else can send one, and an old one cannot be replayed); the badge
keeps it in flash (up to 128 KiB, replaced atomically) beside the apps imported over USB. On
reconnect the badge reports the app it runs and Jarvis sends none: the badge starts the Jarvis app
that ran last by itself, after every restart.

When the badge refuses an app (a syntax error, an error as it starts), it goes on running the one
it had, and `/api/script` answers 422 with the error. After a crash while a Jarvis app ran, the
badge does not start it at boot; its tile in Kept says Startup paused, and Retry runs it (a
successful launch enables startup again). Reconnecting can restore a missing library.

## Jarvis writes them

What Jarvis puts on the screen climbs a ladder, the cheapest step that fits first:

1. **A screen** shown now (`badge_show`): data Jarvis composes for the answer, a page of `ui` rows
   (text, a big value, stats, a list, a ring, a bar, a chart, dots, a countdown) or a picture of
   shapes on the whole round screen. The shell draws it with `lib/screen.lua`; nothing is installed.
2. **A data app** (`badge_app`): a screen with state the model writes as data: `{expressions}` in its
   texts, buttons, checklists and choices that change the state, rows shown only when an expression
   holds, names that start again each day. Jarvis writes it into an ordinary Kept app that carries
   `screen.lua` and keeps its state in its store, in about a second with no code written; a change
   is the app's data again (it keeps its name and what it saved), and "keep it" makes a shown screen
   one. Counters, checklists, timers (a state number counting down), flashcards (a `cards` row with the
   model's own button words), water and habit logs (`history` keeps a name day by day: a `dots` row shows on
   which days an expression held, a `chart` row the days' values), score keepers and calculators are data apps.
   What the wearer says they did ("I drank two glasses", "stretching done") runs in the app as their taps
   would (`badge_app do`, through the app's own `change` command), opening it first if it is not on screen. A checklist with `open: true` is the wearer's own list
   (shopping, to-do): items are added and removed by voice (`add_item`, `remove_item`) and kept on the badge
   as `+done` / `-to do` lines; a `clear_done` button takes the ticked ones off.
   A `log` row is a diary of when things happened (coffee, symptoms, meals): a button's or Jarvis's
   `{log: key, text}` adds an entry stamped with the time (Jarvis's clock answer, then the badge's own
   count of the time since; `at: "HH:MM"` when the wearer said when), kept as `YYYY-MM-DD HH:MM text`
   lines, the newest 40 within 1000 bytes; `unlog` takes the newest off, and `key_today`, `key_total`
   count them; `key_last` is the minutes since the newest (`{ago(key_last)}` shows "3 h").
   A data app may have up to four more `pages` ({name: {title, rows}}) for what does not fit or is a
   detail (a log's whole history, settings): a button's `{go: name}` opens one, `{go: back}` returns,
   and its keys, logs and checklists are the app's own on every page.
   Home shows up to two lines above the face that Jarvis composes (`badge_home`): plain, or filled on the
   Mac from a data app the wearer let it read, again on coming back Home and at the day's change; the
   shell keeps them, so they show offline, and receiving them never wakes the screen.
   Jarvis also works out how habits went (each day held or not) once a day, on the Mac, from the data
   apps the wearer let it read; the model judges what is worth bringing up in the wearer's next turn.
   Nothing wakes the badge for it and it costs no model call.
3. **A program the model writes** (`badge_program`), for games, animation, motion and anything else
   with behaviour of its own (below).

Ask Jarvis for a badge behaviour ("a ball I roll by tilting the badge", "让徽章在你说话
的时候显示爱心"). It calls its `badge_program` tool: Jarvis's LLM (`[llm]` in `config.toml`)
gets the app model below, recent conversation, badge answers and the request. The interaction design
selects the example. For an edit the model also receives the verified source of the open app. It
writes an app, and the badge checks it before it runs it (`lib/check.lua`, [DESIGN.md](DESIGN.md)): the
app goes through every event the check can make up and every screen is judged against the UX rules
([UX.md](UX.md)). A refusal names the rule and the events that led there; it goes back to the LLM to
fix. The writer works by itself in the background (`server/jarvis/scripts/making.py`): badge_program
answers at once, the wearer goes on talking, and Jarvis says the result when the badge is free. Each
step is the writer's own choice: a version to try on the badge, a library's source to read, or stopping
with its reason; it has `[jarvis] app_answers` model answers (5) and `app_seconds` (300) for one app,
and "stop making it" cancels it. Jarvis keeps every version the badge took in `.revisions/` and its app
vault (`server/jarvis/vault.py`), so "bring back the medicine app" works after the badge's Trash was
emptied. The vault also keeps each app's intent: every ask that made or changed it (create, edits, undo),
with its interaction and permissions. "Rebuild the medicine app" (badge_program's `rebuild`) writes it
again from those asks alone, without its old code or the conversation, as the same app: for an app a
platform change broke, or one the wearer wants made afresh. Every answer the model gave, with what came of it, goes on the writer's tape
(`.evals/writer.jsonl`, local: `server/jarvis/scripts/tape.py`). `scripts/writer_replay.py` replays
recorded answers, the vault's versions and the tracked seed (`tests/writer_tape/`) through today's lint
and the badge's check with no model: an answer that passed then and fails now is a regression of the
platform, not of the model. When none works, the
badge keeps what it had. An explicit reset stops a generated app and keeps it in Kept. Going Home
preserves the installed sources. The prompt is `GEN_SYSTEM` in `server/jarvis/scripts/prompts.py`.

## On the badge: the power key and home

Presses less than 400 ms apart make one gesture. A hold of 250 ms or longer cancels the sequence and starts talking. The shell (`lib/shell.lua`) decides what one and two presses mean; three always power off, in the kernel, whatever the shell does.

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
Status that lasts never covers a running app. While Jarvis is unreachable, a small
"Connecting" pill sits at the top of the screen instead of the ring ("No Wi-Fi"
when the badge has neither Wi-Fi nor a USB link). The ring's band
would cover a square app's corners and a full-screen app's edges. A timer or
counter line sits just above a square app, or in that pill over a full-screen app.
Shell text over an app has a solid backing. A full-screen app keeps the status band
at its top clear for the pill.

The screen's zones are defined once, as `theme.zones` in `lib/theme.lua` (`ui.zones` to apps): the
status band (`status`, y < 30), the pull strips (`strip`, the top and bottom 60 px),
the square app's offset (`square`), the ring's band (`ring`) and the safe radius.
The shell routes touches and places status by it (`lib/gestures.lua`), and the
Jarvis app guide quotes it. Change a zone there, never a copy.

## By hand

Change a script while Jarvis runs (local admin API):

```
curl -s localhost:8765/api/script -H 'content-type: application/json' \
     -d '{"code": "on(\"start\", function() face(\"happy\") end)"}'
curl -s localhost:8765/api/script-msg -H 'content-type: application/json' \
     -d '{"data": {"hello": 1}}'                     # to on("message")
curl -s localhost:8765/api/scripts                   # what the badge runs, events
```

`/api/script` installs the code as a Jarvis app now (a `-- jarvis-app` line is added when it has
none; `"title"` names it); posting again while it is open edits it in place. `"code": ""` goes Home.

## The API

An app describes its screen and the badge draws it ([DESIGN.md](DESIGN.md)):

```lua
local ui = use 'ui'
ui.app{
  init = function() return {count = tonumber(store.get('count') or '') or 0} end,
  view = function(s)
    return ui.page{ui.title 'Counter', ui.big(tostring(s.count)), ui.buttons{{'add', '+1', main = true}, {'reset', 'Reset'}}}
  end,
  update = function(s, e, fx)
    if e.tap == 'add' then s.count = s.count + 1 fx.sound('tick')
    elseif e.tap == 'reset' then s.count = 0 else return end
    store.set('count', tostring(s.count))
  end,
}
```

| | |
|---|---|
| `init`, `view(s)`, `update(s, e, fx)`, `tick(s)` | the state; the screen for it; an event changes it; ms between ticks, `'frame'` or nil |
| `commands = {name = 'what it does'}` | voice commands for Jarvis: a `command` event, update's return value is the answer |
| `full = true` | the whole round screen (360) instead of the middle square (240) |
| events | `start`, `tap`/`double_tap` (`e.tap` = the control's id, `e.lx, e.ly` on groups and canvases), `drag`, `tick`, `frame`, `gesture` (`e.name`: a motion, or `swipe_left`/`swipe_right` across the screen; a paged screen turns its page instead), `voice`, `heard`, `link`, `message`, `command`, and answers |
| `fx.ask(prompt, name)`, `fx.clock(name)`, `fx.recall(key, name)`, `fx.jarvis(tool, args, name)` | requests to Jarvis: the answer comes back as an event called `name` with `ok`, `value` or `error`. `ask`'s value is text; `clock`'s is `{year, month, day, hour, min, sec, wday, yday}` (local time; `wday` 1 = Sunday) |
| `fx.fetch(url, name)`, `fx.picture(url, name)` | a public web page or API, a public image (needs `internet`). `fetch`'s value is the JSON as a table (small and at most 8 levels deep), else the text (HTML as its words, at most 15 KB), with `e.status`; an HTTP error (400 or more) is `ok = false`, `error = 'HTTP 404'`, its body still in `value`. `picture`'s value is `{w, h, data}` for `ui.image` |
| `fx.say(text)`, `fx.tell(text)`, `fx.status(text)`, `fx.remember(key, value)`, `fx.send(name, data)`, `fx.show(text, ms)` | no answer (`say` needs `speak`, `tell` needs `converse`) |
| `fx.after(ms, name)`, `fx.sound(name)` | a one-shot event; a named sound (ok, tick, beep, chime, error, alarm, win, lose) |
| rows of `ui.page{...}` | `ui.title`, `ui.text`, `ui.note`, `ui.big`, `ui.stat`, `ui.buttons`, `ui.choices`, `ui.checks`, `ui.segments`, `ui.dots`, `ui.ring`, `ui.bar`, `ui.chart`, `ui.image`, `ui.group`, `ui.canvas`, `ui.row`, `ui.gap` |
| shapes of `ui.group{w, h, ...}` | `ui.rect`, `ui.circle`, `ui.arc` (clockwise from 12 o'clock), `ui.line`, `ui.path`, `ui.poly` (a filled shape with smooth edges), `ui.label` (`y` is its top, it is `size` tall; a list as `color` colours its letters in turn), `ui.button`; any shape or group with an `id` is tappable |
| `ui.canvas{w, h, rev, draw = function(w, h) end}` | the app's own drawing with `gfx.clear`, `gfx.rect`, `gfx.circle`, `gfx.line`, `gfx.arc` (clockwise from 3 o'clock), `gfx.poly({x1, y1, ...}, color [, n])` (a smooth filled polygon; n: several of n points as one shape), `gfx.text`, `gfx.pixels`, `gfx.indexed`, from the canvas's corner; repainted when `rev` changes |
| `gfx.measure(text, size)` | a text's width, and whether the font has every letter |
| `fx.remember(key, value)` / `fx.recall(key, name)` | JSON values kept on the Mac (`memory.json`, namespace `apps`), shared by every app of the badge; 64 keys and 16 KB in all, 60 writes a minute; `nil` forgets a key. Apps never see what Jarvis keeps of the user |
| `store.get(key)`, `store.set(key, value)` | the app's own strings, kept on the badge through restarts and updates of the app, erased when it is deleted from Trash; 4 KB in all, keys 1 to 32 of `A-Z a-z 0-9 _ . -` |
| `now()`, `print(...)`, `battery()`, `mic_level()`, `voice_level()`, `brightness(pct?)`, `imu()` | the device (`imu()` is easier through the `motion` library; `brightness()` returns the level shown now) |

Plus `string`, `table`, `math`, `utf8`, `coroutine` and the safe base functions. No `io`, `os`,
`require`, `load` or `debug`: a script cannot touch files, the network, keys or audio. The runtime
(events, timers, requests) is not a global: an app reaches it only through `ui.app`.

Limits on the badge: 128 KiB of UTF-8 source, 512 KiB of Lua VM memory, 20 million VM instructions
per event, 60 000 per frame (update, view and layout together), 2 073 600 native pixel visits per
call, 40 nested C calls, 16 timers. Tile previews draw an app's first screen in a sandbox with
2 000 000. Over a limit the call gets a Lua error; errors are reported to Jarvis as `script_error`
and the badge carries on. The requests through Jarvis are rate-limited per badge (`RATES` in
`server/jarvis/scripts/runtime.py`).

### Scenes

Pixels change only through `gfx.scene(nodes, bg)` ([abi/kernel.toml](../abi/kernel.toml)
`[lua.scene]`). The kernel keeps the last scene's nodes as hashes and boxes, repaints only the
rectangles where they differ (at most 8, merged; a present carries up to 4 to the panel) and clips
every primitive to them. Drawing calls work only inside a canvas node's `draw`. The ui library lays
a tree out into these nodes and hit targets; the shell does the same for its own screens
(`chrome.lua` builds them), with tile icons and previews as `image` nodes the firmware keeps.

## Libraries and the shell

The badge loads its system libraries (the ui libraries, the check and the shell:
[DESIGN.md](DESIGN.md), "Libraries") as a single release. This keeps navigation,
drawing and touch targets on the same version. A validated release in writable
storage takes precedence over the firmware recovery copy. Individual library
sync from the Mac or cloud cannot replace these modules. The release names its own
libraries, so adding, splitting or removing one needs only this update, not firmware.

After installing firmware with the JUI1 loader, close open panels and run this
from the repository root (`ui-install` runs under `.venv-usb`, with pyserial).

```sh
python3 scripts/badge.py ui-install --badge A1:B2
```

The USB installer reads the system UI (`[names] system_ui` in abi/kernel.toml) from `lib/`. Use trusted sources and a trusted USB host. The shell has
system privileges. The SHA-256 checksum detects incomplete or damaged transfers
and does not authenticate the publisher.

The badge starts the candidate shell, verifies the saved record and acknowledges
the installation. On startup failure it reloads the previous shell. The app VM
keeps running. An app that already loaded ui keeps its copy until its next launch. The UI update needs no Wi-Fi, firmware write or reboot. To discard the
writable UI and load the built-in version, add `--recover`. Recovery can close an
open panel. A corrupt or unusable UI at boot falls back to the built-in version.

Other libraries still sync through Jarvis using a serialized storage worker. File writes never block the network loop; acknowledgement follows the durable save. App-library updates do not restart the shell. Custom face changes wait until voice, playback and user input are idle. A script loads a library with
`use "<name>"` once per session. Subsequent calls return the same value.

| | |
|---|---|
| `shell` | the system shell (above); a program must not `use` it |
| `gestures` | the shell's gesture detectors: shake, tilt, tip, face down, from `imu()` |
| `facekit` | an animated face from a short description: Home's built-in face, and any app's (`use 'facekit'.new(spec)`) |
| `ui` | trees, widgets, layout, hit targets and the app runtime (`ui.app`) |
| `check` | the check an app goes through before it is installed |
| `chrome` | the shell's screens as nodes (tiles, rows, footers, the status pill) and its input over them |
| `halo` | the breathing glow on the rim: a canvas node over the whole screen |
| `captions` | the shell's lines of text over Home and over apps: status, what was heard, what Jarvis says |
| `sfx` | `sfx.play(name)`: beep, tick, ok, error, chime, alarm, win, lose |
| `motion` | the badge in the hand: `motion.pose()` ({tilt, tip, turn, still, face_down}, degrees from where it was at the start or `motion.center()`), `motion.steer(axis, range)` (-1..1 for games, axis `'tilt'` (default), `'tip'` or `'turn'`, range 30), `motion.available()`; gestures reach an app's update as events |


### Widgets, text and motion

"Show a 25-minute countdown" needs no program at all: Jarvis's `badge_show` tool sends the screen to
the shell (`shell_msg`), checked field by field (`server/jarvis/scripts/screens/`), and it shows at
once (a tap closes one; a countdown rings, can have Jarvis say something, and tells Jarvis
`widget_done`; while an app holds the screen, an answer covers it until tapped or timed out, and a
countdown is one line over it, moved below the breathing glow while Jarvis is active). While Jarvis is active the glow tells
its state apart (listening cyan and calm, thinking violet and quick, speaking warm), and the shell
captions what was heard and what Jarvis says, over apps too, so a turn reads with the sound off. A program written for the badge only needs to do what the widgets cannot.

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
(`lib/gestures.lua`, on the kernel's `motion` events: 25 a second while the badge moves, 5 while it
is still).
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
are untouched.

User apps live in writable storage and run offline. Send one or more files
over USB with the badge ID or its last four hex digits.

```sh
python3 scripts/badge.py app-send --badge A1:B2 /path/to/app.lua
```

The uploader reads the originals and sends them through the process that owns the
badge's USB reader (the bridge, or one started on demand), waiting its turn behind other tools.
The badge checks the SHA-256 digest and reads back the file. Changed versions
arrive in Inbox for review. An identical file keeps its current folder and
number. While you iterate on an app you already kept, replace it in place:

```sh
python3 scripts/badge.py app-send --replace "/path/to/Jade Xiangqi.lua"
```

`--replace` finds the one Kept USB app whose title or badge name matches the
file name (or takes `--slot N`) and gives it the new version in its own slot.
The number, title, folder, badge name and the app's store stay. A running copy
switches to the new code once it has started cleanly; a version that does not
start (or, when the app is not running, does not compile) is refused and the
old one keeps running. No Inbox duplicate is made and the old version is not
kept. Only the enrolled Mac's USB channel can do this: it can already replace
the whole UI.

Every Kept app gets new versions one way: a version from the network (Jarvis
editing an app that is not open, or one the wearer left while Jarvis wrote it)
is staged and waits in Kept for **Apply & open** or **Discard update**; Jarvis
editing the app on screen replaces it in place (`edit@`, tried on and retried
like a new app; the badge keeps the old version if it does not start; "undo that" puts back the version before
the last edit, and undo again redoes it); a version from the enrolled Mac over USB applies
at once. Both go through the same badge job: start or compile the version,
then write it (new records before the swap), relaunch what was running and
keep the app's store. Apps from the network still arrive in Inbox, and the
Mac cannot replace a Jarvis-generated app (Jarvis owns its identity). There are 64 slots, each up to 128 KiB. Vacant slots can be reused.

CMake runs `scripts/bundle_system_libraries.py` to generate the offline shell and shared library bundle
in the build directory.

Swipe up from the bottom edge for Kept. When Kept is empty, tap Open Inbox to choose apps. Swipe horizontally
between pages of six snapshots. Tap a tile to launch, or hold it for half
a second and release to open details. The amber border and play symbol mark the running
app. Tapping it resumes the app. In its details, **Remove** asks whether
to stop the session. **Cancel** keeps it running. **To Trash** stops it
and moves the app to Trash. Restoring the app starts no session.
Run starts a fresh
local session. Tap Resume or drag the grid down to return to the current app.
Opening the panels preserves the app's frame callbacks and timers. The shell
sets the app's frame rate: 60 per second while it shows, 15 while a panel fully
covers it, and none while the screen rests (its timers still run). The scheduler spaces out expensive
frames using their measured render time so the shell can respond to input.
The display finishes each transfer before reusing its pixels. Timers and
touch events run independently of transfers. Use
`e.dt` or `e.now` for motion and elapsed time because the actual frame rate
depends on how much drawing the app does. Launching
a different app ends the previous session. Double-click the button to stop the app. Local apps cannot call
Jarvis. Asking Jarvis for a new app while a local app runs
replaces it on screen; the local app stays in Kept and finds its store when it runs again. Jarvis creates each new app in its own writable Kept slot. Editing updates the open app in place. Reboot reopens the Jarvis app that ran last. Scripts
that wait for input or a timer may have no first-frame preview.

An app that calls `touch()` or registers `on("touch", fn)` owns presses on its
canvas. Say “Jarvis” or hold the physical button to talk to Jarvis. The first tap arrives
immediately. A second tap within 400 ms and 16 pixels arrives as `double_tap`.
Handle both kinds when each press should count, such as on a counter or keypad.

## Quick controls and connection details

Swipe down from the top rim for quick controls. Tap Jarvis status for diagnostics
or Wi-Fi to choose a network. Low, Mid and High set brightness to 20%, 60% and
100%, kept across restarts. An app's `brightness(pct)` is a wish the shell
honours (at least 5%) while the app runs and the screen is lit; choosing a level here wins
over it until the app asks again. `brightness()` gives the wish back and returns the level
the app is shown: its own while it holds one, else the wearer's. Swipe up to return. Both panels track the drag.
Pull back before lifting your finger to cancel.

Tap Speaker to adjust output in 10% steps. Mute and Unmute remember the previous
level across restarts. These settings are the shell's: `prefs.lua` keeps them in
the shell's own store and sets them again when the shell starts; the kernel holds
only the live values (in safe mode, its defaults). Hold-to-talk still works while the speaker is muted.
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
Choose Wi-Fi in Quick Controls to manage networks. To erase the registration, choose Settings → Wi-Fi & Jarvis → Advanced → Reset pairing → Erase key. This changes the cloud fingerprint. A pairing request waits on Jarvis's admin page until approved.

### Hands-free voice

The firmware runs the pinned ESP-SR Jarvis model locally. Only a detected wake
phrase or physical button hold starts sending a voice turn to Jarvis Cloud.
The screen turns off after 30 seconds of inactivity; the microphone and detector
remain powered. This standby uses more battery than deep sleep. Three clicks
still power off, disabling voice and touch wake.

A broad cyan ring breathes slowly while listening, purple while thinking, and green during
speaker playback. The app stays visible, running and touchable underneath.
Settings → Sound & voice → Voice replies switches spoken answers on or off.
This preference survives restarts (`prefs.lua`) and leaves app sounds alone. The
trusted shell reads or changes it now with `sys('voice_replies', enabled)`. Spoken answers also
respect the speaker volume and mute setting. Recognition
is suppressed while the speaker plays to avoid waking on Jarvis's own voice.

The trusted shell can query `sys('wake_word')` to show the wake hint only when
recognition is ready. `sys('backlight', 0)` turns the display off; the shell
lights it again at the kept brightness. The `standby` event requests screen-off; `voice_wake`
restores it and indicates whether the Cloud turn started. Voice endpointing
stops after 1.2 seconds of silence following speech, five seconds without a
command, or a maximum 15-second recording.
