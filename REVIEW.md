# Review rules

Read this before changing firmware, the Lua UI, synchronization or LLM prompts (see
[AGENTS.md](AGENTS.md)), and apply the rules whose paths match your change. It is a checklist, not
an approval gate: run the checks that touch the change, not unrelated tests. The rules come from
mistakes in this project: treating missed taps as a button-size problem, leaving alternate UI paths
in place, blocking the network with storage work, and describing local changes as though the badge
or Cloud already had them. When a new failure exposes a missing check, add a rule.

Use the [journey inventory](JOURNEYS.md) to choose repeatable USB tests, and
[USB screen capture and input](USB_DEBUG.md) (`scripts/badge.py`) to operate the badge.
`python3 tests/run_suite.py --changed` runs the suite jobs that cover what you changed.

**Format.** Each rule is a `###` heading with its ID, then a `paths:` line (globs of the tracked
files it applies to; `*` stays within a folder, `**` crosses folders), an optional `tests:` line
(the test files that enforce or exercise it), then the check in one or two sentences. IDs are
`<area>-<number>` and stable: never renumber or reuse one; add a rule at the end of its area with
the next free number, or start an area. Separate rules by a blank line so branches merge cleanly.
`tests/test_review_rules.py` (the suite's `review_rules` job) checks the format, unique IDs, that
each glob matches a tracked file and that each named test exists.

## proc: how to work and what to report

### proc-1
- paths: `firmware/**`, `badge_scripts/lib/**`, `server/jarvis/**`, `scripts/**`

Before changing code, trace the failing operation and identify which firmware, UI package and
server version are actually running.

### proc-2
- paths: `firmware/**`, `badge_scripts/lib/**`, `server/jarvis/**`, `scripts/journeys/**`
- tests: `tests/test_badge_journeys.py`, `tests/test_native_journeys.py`

Choose repeatable USB tests from the journey inventory (`JOURNEYS.md`) and report skipped and
untested workflows.

### proc-3
- paths: `firmware/**`, `badge_scripts/lib/**`, `server/jarvis/**`, `tests/**`

Test the failure, then the workflow: cover delayed rendering, refresh during a press, slow or failed
storage, reconnects and interrupted updates where relevant.

### proc-4
- paths: `tests/**`, `scripts/checkout_tmp.py`
- tests: `tests/run_suite.py`

Run suites that share ports sequentially. Do not edit sources or rebuild shared test binaries
during a suite; use a fixed snapshot.

### proc-5
- paths: `**`
- tests: `tests/run_suite.py`

After an edit, rerun the affected checks (`tests/run_suite.py --changed`). Do not weaken assertions
simply to make a changed test pass.

### proc-6
- paths: `firmware/**`, `badge_scripts/lib/**`, `server/jarvis/**`, `deploy/**`

Report exactly what shipped: record the tested source, firmware and UI hashes, and distinguish
local edits, a GitHub push, a successful Vercel deployment and installation on the badge. Check the
deployment status for the pushed commit.

### proc-7
- paths: `firmware/**`, `badge_scripts/lib/**`

Simulator gestures do not prove physical touch reliability: state when hardware testing remains.
Respect a request to defer flashing.

### proc-8
- paths: `**`

Before handing off, state the root cause, the change, the evidence that it works, and anything not
yet installed or verified. Documentation-only edits need link and diff checks, not a firmware
rebuild.

## usb: the USB link, its owner and its tools

### usb-1
- paths: `scripts/badge*.py`, `scripts/usb_*.py`, `firmware/ear-voice/main/usb_debug.c`, `firmware/ear-voice/main/debug_*.h`
- tests: `tests/test_badge_debug.py`

Operate the actual badge over USB (`scripts/badge.py screen`, `tap`, `status`): send a single
gesture and verify the resulting screen and state. A gesture or transport acknowledgement alone
does not prove that a button, saved setting or app state changed.

### usb-2
- paths: `firmware/ear-voice/main/usb_debug.c`, `firmware/ear-voice/main/debug_*.h`, `firmware/ear-voice/main/system_ui.c`

Keep injected input distinguishable from physical sensor evidence, and never let a screenshot
consume display damage or interfere with an LCD transfer.

### usb-3
- paths: `firmware/ear-voice/main/usb_*.c`, `firmware/ear-voice/main/jarvis/jv_tls_usb.c`, `scripts/usb_*.py`
- tests: `tests/test_usb_secure.py`, `tests/test_tls_usb.py`

Test USB enrollment on the hardware with no certificate, an unrelated key, plaintext commands and
an encrypted replay. Verify rapid reconnection, a trusted capture and input, interrupted
maintenance and Cloud relay recovery.

### usb-4
- paths: `firmware/**`, `scripts/usb_identity.py`, `scripts/badge.py`
- tests: `tests/test_usb_secure.py`

Keep the generic firmware image free of credentials. Report open hardware recovery paths.

### usb-5
- paths: `scripts/badge_studio.py`, `scripts/studio_access.py`, `scripts/studio/**`, `scripts/usb_*.py`
- tests: `tests/test_badge_studio.py`, `tests/test_studio_trust.py`

Local tools add no approval step beyond the Mac account's own USB identity: Studio opens with the
owner link and survives reloads, restarts and replugs.

### usb-6
- paths: `scripts/badge*.py`, `scripts/usb_*.py`, `scripts/update_badge_ui.py`, `scripts/send_app_to_inbox.py`
- tests: `tests/test_usb_debug_transport.py`

No tool opens the serial port itself: all go through the one owner process and wait their turn
there instead of failing busy while Studio mirrors or an install runs.

### usb-7
- paths: `scripts/usb_*.py`, `scripts/badge_usb.py`
- tests: `tests/test_usb_debug_transport.py`, `tests/test_usb_bridge.py`

Test two tools at once, a client that disconnects mid-request, a transfer with a debug request
racing it, the owner starting while the badge is still authenticating, flashing while the owner
runs, and the bridge taking over from an on-demand owner.

### usb-8
- paths: `scripts/usb_bridge.py`, `scripts/usb_broker.py`, `scripts/usb_debug_transport.py`
- tests: `tests/test_usb_debug_transport.py`, `tests/test_badge_journeys.py`

The owner relays Cloud by default: check that the badge comes online over USB with Wi-Fi off, that
unplugging ends the stream, and that `relay_paused` stops its hellos.

### usb-9
- paths: `scripts/usb_*.py`, `scripts/badge_usb.py`, `scripts/journeys/**`
- tests: `tests/test_usb_debug_transport.py`

Online USB tests share the bridge's reader: a second reader can consume encrypted Cloud frames and
lose a pending question even during a short capture. Verify complete debug responses and Cloud
traffic together, including a slow or disconnected debugger.

### usb-10
- paths: `scripts/usb_*.py`, `scripts/journeys/**`, `tests/test_*journeys.py`

Do not pause the bridge to test popup answers. To simulate a lost USB link, pause the relay through
the owner (`relay_paused`), never by freezing the bridge process.

### usb-11
- paths: `scripts/usb_bridge.py`, `scripts/usb_debug_transport.py`
- tests: `tests/test_usb_bridge.py`, `tests/test_usb_debug_transport.py`

Keep the debugger polling through a bridge reconnect: it never opens a second serial reader, and
restarting the bridge closes orphaned streams so the badge reconnects.

### usb-12
- paths: `firmware/ear-voice/main/usb_link.c`, `firmware/ear-voice/main/wifi.c`, `firmware/ear-voice/main/wifi_retry.h`
- tests: `firmware/ear-voice/tests/host/test_wifi_retry.c`

A returning trusted USB route interrupts Wi-Fi backoff.

### usb-13
- paths: `firmware/ear-voice/main/usb_*.c`, `firmware/ear-voice/main/jarvis/jv_crypto.c`, `firmware/ear-voice/main/jarvis/jv_tls_usb.c`

Exercise a complete spoken turn after USB reauthentication. A driver may log with the AES lock
held: the log hook never encrypts or waits for USB, and queued logs belong to the authenticated
session that produced them.

### usb-14
- paths: `scripts/badge_studio.py`, `scripts/studio/**`

A tool that mirrors the badge costs the badge its CPU: each 259 KB screen read is encrypted on the
badge. Read the screen only when it can have changed (Studio keeps a resting badge's last frame), and
check the badge log's `cpu:` lines with the tool open.

### usb-15
- paths: `firmware/ear-voice/main/jarvis/jv_client.c`, `firmware/ear-voice/main/jarvis/jv_ws.c`, `scripts/usb_broker.py`

A dropped link says why, on the side that dropped it: every way out of the badge's Jarvis loop logs
its reason, and the broker logs the error that ended its USB session (a dropped session takes the
badge's link and log with it, so the badge cannot report that one). Sixty-three silent drops were
in the broker's log before this.

### usb-16
- paths: `scripts/usb_secure.py`, `scripts/usb_broker.py`, `firmware/ear-voice/main/usb_link.c`
- tests: `tests/test_usb_secure.py`

The Mac's reader never waits on a write. The badge cannot read while it sends (one TLS context, one
lock) and cuts a packet short after 0.2 s without the Mac reading; a reader blocked on the write
lock (its ping) while another thread sent an app left both sides waiting, and the cut packet ended
the session ("Corrupt USB packet") and cancelled the turn. Writes go out from a writer thread.

### usb-17
- paths: `firmware/ear-voice/main/lua_runtime.c`, `firmware/ear-voice/main/usb_debug.c`, `scripts/badge_debug.py`
- tests: `tests/test_badge_debug.py`

A sensor an app uses can be fed over USB, so it is tested on the badge and not left for a hand to
try: `tilt` (an app's pose), `move` (a gesture motion where the fused pose comes in, so the shell's
detector sees it) and `mic` (what `mic_level()` reads). Status names what is injected (usb-2). A
Sensor Lab's gestures and clap counter went untested until these existed.

### usb-18
- paths: `firmware/ear-voice/main/usb_link.c`, `firmware/ear-voice/main/usb_owner.c`, `scripts/usb_secure.py`, `server/jarvis/scripts/install.py`
- tests: `tests/test_badge_workspaces.py`

The badge ends its encrypted USB session only on evidence that lasts: ESP-IDF's "connected" flag
turns false after one 10 ms tick without the host's 1 ms frames (its 3 ms tolerance is 0 ticks at
100 Hz), and one such look ended the session about 6 s after the link woke, so the first install's
answer never came (4 in 5; with or without a screenshot on the wire). USB counts as unplugged after
0.5 s of it, and a write's stall counts only the time spent waiting (a flash write freezes tasks).
Every end records why (`usb_owner_ended`), logged as the session goes, and the next session first
replays the last log lines, which went out on the dying link before. An install whose answer was lost
with a dropped link counts when the badge comes back running it (`install.runs_now`). Test a USB
change with installs right after the screen wakes, and with a screenshot during the install: about 1
in 10 such installs still ends the session on a corrupt packet the Mac reads (about 120 bytes, a
valid record start, the badge seeing no error); the Mac's error says what the packet was.

### usb-19
- paths: `scripts/usb_secure.py`

A corrupt packet from the badge is saved raw with the three before it (`logs/usb_corrupt/`, encrypted
bytes, private) as the session ends: they show whether bytes went missing, came twice or ran two
packets together. The drops so far came as a voice turn ended while the screen was being mirrored
(twice exactly 1045 bytes where a packet is at most 1030); read a dump before changing the link.

### usb-20
- paths: `scripts/usb_broker.py`
- tests: `tests/test_usb_debug_transport.py`

After a session that dropped moments ago (under 20 s) with the badge awake, the broker sends hellos at
once instead of first asking the badge's screen whether it rests: the question waited behind the screen
mirror's frames, and the badge stayed off Jarvis 10 s after every drop. A badge first found, or one that
dropped while resting, is still asked.

### usb-21
- paths: `firmware/ear-voice/main/usb_link.c`, `firmware/ear-voice/main/usb_debug.c`, `firmware/ear-voice/main/lua_runtime.c`

Only framed bytes go out on the USB link, and diagnostics never starve the app. The ROM's printf has
a second channel on this USB port (ESP-IDF leaves it on with a UART console): the task watchdog's
print landed raw inside a link packet ("Corrupt USB packet", a TLS record failure) and the session
dropped. The watchdog fired because Studio's mirror, served by `usb_debug` at the script task's
priority, took half a core beside a game drawing every frame; taps felt stuck. `usb_debug` runs at
the idle priority. Try a frame-drawing app with Studio's mirror open for a minute: no `task_wdt` in
`logs/usb_corrupt/` or the badge log, no dropped session in `logs/usb_broker.log`.

### usb-22
- paths: `firmware/ear-voice/main/lua_runtime.c`, `firmware/ear-voice/main/usb_debug.c`

A status read is cheap: Studio's mirror asks for one every frame. It read every system library
from storage and hashed it each time (about 200 ms of a core); the hashes are kept until the UI
release is swapped (`ui_exchange`). Time `status` over USB after a change to what it reports.

### usb-23
- paths: `firmware/ear-voice/main/usb_link.c`

The link reads fast while bytes flow, relay or not. With the relay resting (the badge idle), the
receiver napped 20 ms between 64-byte reads: a tool's upload crawled at 3 KB/s (a 1 KB debug request
took 400 ms, a silent wake check's set 15 minutes). Time a 1 KB request (`voice.test` chunks) while the
badge rests, not only right after a boot: about 40 ms.

### net-1
- paths: `firmware/ear-voice/main/wifi.c`, `firmware/ear-voice/main/wifi_retry.h`, `badge_scripts/lib/wifi.lua`
- tests: `firmware/ear-voice/tests/host/test_wifi_retry.c`

Automatic Wi-Fi joins require a visible saved network; with none nearby, back off discovery scans
and say so on screen. Keep explicit user retries responsive and separate from automatic recovery.

### net-2
- paths: `firmware/ear-voice/main/wifi.c`, `badge_scripts/lib/wifi.lua`

Selecting the unchanged current network must not disconnect it.

### net-3
- paths: `firmware/ear-voice/main/wifi.c`, `firmware/ear-voice/main/jarvis/**`, `badge_scripts/lib/wifi.lua`, `scripts/journeys/**`

Diagnose association, DHCP, captive-portal access, HTTPS/TLS, Jarvis authentication and completed
requests separately, and check Wi-Fi association apart from direct Cloud reachability. A laptop on
another Wi-Fi band is not proof of badge coverage.

### net-4
- paths: `firmware/ear-voice/main/wifi.c`, `firmware/ear-voice/main/jarvis/**`, `scripts/badge_debug.py`

A public-network login redirect plus a wrong-host certificate is evidence to inspect the portal
(`badge.py network`), not a reason to disable TLS checks. Verify Internet and Jarvis connectivity
after sign-in.

### net-5
- paths: `firmware/ear-voice/main/usb_link.c`, `firmware/ear-voice/main/jarvis/**`, `scripts/usb_bridge.py`

Check USB recovery even when a direct connection fails.

### net-6
- paths: `firmware/ear-voice/main/wifi.c`, `badge_scripts/lib/wifi.lua`, `badge_scripts/lib/settings.lua`
- tests: `tests/test_badge_journeys.py`

Saved Wi-Fi records survive a missing scan result or a failed Cloud connection. Verify the exact
names before and after a batch, protect a network that becomes active during review, and wait for
each storage result.

### net-7
- paths: `badge_scripts/lib/wifi.lua`, `badge_scripts/lib/settings.lua`
- tests: `tests/test_badge_journeys.py`

A second tap at Review or at the first Forget location never confirms deletion.

### net-8
- paths: `server/jarvis/admin.html`, `server/jarvis/gateway.py`, `server/jarvis/session.py`, `deploy/vercel/**`, `scripts/usb_broker.py`, `badge_scripts/lib/shell.lua`
- tests: `tests/test_usb_debug_transport.py`

A resting badge and a background admin tab leave Jarvis Cloud idle: any open connection or periodic
poll keeps the Vercel instance running and uses up the free tier.

### net-9
- paths: `firmware/ear-voice/main/jarvis/jv_client.c`, `firmware/ear-voice/main/jarvis/jv_client.h`
- tests: `tests/test_link_rest.py`

An unused Cloud link rests (closed after 2 minutes without use, a look-in every 15 minutes) and the wearer
never sees it offline; whatever needs Jarvis (a press, the wake word, an app's request or send, a gesture)
wakes it, and a press keeps the words said while it reconnects. A connection held open all day spent four
days of Vercel's free memory allowance a day.

### net-10
- paths: `firmware/ear-voice/main/jarvis/jv_client.c`, `firmware/ear-voice/main/jarvis/jv_ws.c`, `server/jarvis/gateway.py`, `server/jarvis/auth.py`
- tests: `tests/test_link_rest.py`, `tests/test_device_approval.py`

A refused badge (unknown, rejected, waiting for approval) backs off from a minute to an hour, not a fixed
minute, and one Jarvis does not know is refused with HTTP 403 before any WebSocket opens. A forgotten badge
retrying every 62 s kept Jarvis Cloud's instance running around the clock.

## touch: presses, replays and dense layouts

### touch-1
- paths: `badge_scripts/lib/**`, `firmware/ear-voice/main/system_ui.c`, `firmware/common/badge_hal/**`

Find the cause before changing the appearance: trace touch down, capture, movement, release, action
dispatch and completion, and tell a missing sensor event from a cancelled press or a failed
operation. A larger-looking button is not evidence that the fault is fixed.

### touch-2
- paths: `badge_scripts/lib/layout.lua`, `badge_scripts/lib/chrome.lua`, `badge_scripts/lib/appkit.lua`, `badge_scripts/lib/gestures.lua`
- tests: `tests/shell_policy.lua`, `tests/test_badge_navigation.py`

Keep a press attached to what the user saw: the target covers the visible button and its identity
is captured on down. Release may tolerate small drift, but never activates a neighbour, a disabled
control or a newly opened confirmation.

### touch-3
- paths: `badge_scripts/lib/**`, `firmware/ear-voice/main/system_ui.c`
- tests: `tests/test_badge_navigation.py`

For touch changes, include a repeatable off-center landing, a slow release and a drag that returns
to its starting target. Check the visible selection and tap count on the native simulator and the
badge, and record the seed or timed path of a failure.

### touch-4
- paths: `badge_scripts/lib/chrome.lua`
- tests: `tests/test_badge_navigation.py`, `tests/test_badge_journeys.py`

Footer audits include secondary text actions such as Empty Trash, not just filled buttons: they
share `C.footer`'s touch coverage toward the rim, whatever they look like.

### touch-5
- paths: `badge_scripts/lib/chrome.lua`, `badge_scripts/lib/rows.lua`, `badge_scripts/lib/layout.lua`
- tests: `tests/test_recorded_touches.py`

Replay missed coordinates from hardware logs through down and up: the first tap opens the
confirmation, a repeat cannot confirm it, and Cancel preserves data. Never encode a known missed
touch as an expected miss.

### touch-6
- paths: `badge_scripts/lib/rows.lua`, `badge_scripts/lib/chrome.lua`, `badge_scripts/lib/settings.lua`

A repeated tap at any point on a destructive entry control misses the confirmation.

### touch-7
- paths: `badge_scripts/lib/layout.lua`, `badge_scripts/lib/rows.lua`, `badge_scripts/lib/keyboard.lua`

For dense touch layouts, replay off-center taps and taps between eligible points; check the
enlarged choice, Cancel, and changed options while it is open. Exercise a deliberate 720 ms press at
a chooser cell edge and a drag through it, and use a real finger to assess comfort.

### touch-8
- paths: `badge_scripts/lib/layout.lua`, `badge_scripts/lib/appkit.lua`, `badge_scripts/lib/rows.lua`
- tests: `tests/test_recorded_touches.py`

For dense touch surfaces, replay measured contacts against their original geometry. Check preview
while held, correction across a boundary, unavailable-item feedback and cancellation without
activation, and stationary contacts near adjacent rows apart from deliberate corrections.

### touch-9
- paths: `badge_scripts/lib/appkit.lua`, `badge_scripts/lib/layout.lua`, `server/jarvis/scripts/prompts.py`
- tests: `tests/test_xiangqi_touch.py`

When points sit closer than a fingertip (a full game board), only legal choices are targets and a
touch resolves to the nearest legal choice within reach (a piece owns touches close to it), with a
short reason for a touch that reaches none: the app does this from a drag on its board canvas
(`tests/fixtures/xiangqi_full.lua`).

### touch-10
- paths: `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/theme.lua`, `tests/fixtures/touches/*.json`
- tests: `tests/test_recorded_touches.py`

Size the rim from recorded contacts (Badge Studio's touch reports, `~/Downloads/badge-touch-report*.html`),
not from debug paths at the very edge: a finger on this round screen's bottom lands 28-49 px in
from the rim.

### touch-11
- paths: `badge_scripts/lib/**`, `tests/fixtures/touches/*.json`, `scripts/touch_fixture.py`
- tests: `tests/test_recorded_touches.py`

Replay recorded low and high contacts on edge rows, not just centred ones: save each real-finger
miss as a fixture in `tests/fixtures/touches/` (`scripts/touch_fixture.py`) so it replays on every
run.

### touch-12
- paths: `badge_scripts/lib/apps.lua`, `badge_scripts/lib/chrome.lua`, `firmware/ear-voice/main/app_catalog.c`

When investigating a grid miss, compare both touch coordinates with the occupied cells in that
folder at that moment.

### touch-13
- paths: `badge_scripts/lib/appkit.lua`
- tests: `tests/test_appkit_drag.py`

Every drag an app is given ends, with `up` or `cancel`: one still open when the next finger comes
down, or 300 ms after the finger has left (`rt.touch()`), is cancelled and logged. A Sensor Lab that
waited for the end of a drag stopped reading motion; its release was lost once and never found.

### touch-14
- paths: `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/shell.lua`, `badge_scripts/lib/appkit.lua`, `firmware/ear-voice/main/lua_runtime.c`
- tests: `tests/test_shell_policy.py`

A sideways swipe across an app (as far as Kept's page turn, mostly across) turns a paged screen's page,
as its "1/2 ›" does; else the app gets it as a gesture (swipe_left, swipe_right). It goes to the app
alone (`sys('gesture', name, true)`): a gesture to Jarvis wakes a resting Cloud link. A swipe right after
a drag the app was given is that drag's, not a page turn.

### touch-15
- paths: `badge_scripts/lib/appkit.lua`
- tests: `tests/test_appkit_drag.py`

A press shows while the finger is down: the control's pill is lighter (darker when it is light) until
the finger lifts or slides 24 px off, recoloured in the finished scene (a copy of its node, so the
layout's reuse never keeps it). A tap acted only on release, and nothing said the press was felt.
Disabled controls and drawings that take drags never light.

## shell: the system shell over apps

### shell-1
- paths: `badge_scripts/lib/shell.lua`, `badge_scripts/lib/captions.lua`, `badge_scripts/lib/halo.lua`, `badge_scripts/lib/chrome.lua`

Shell status that lasts (link state, a timer or counter) never covers a running app: check a
full-screen board's edge rows and a square app's corners (they reach under the ring's band) while
offline and with a timer running, and look for key-colour fringes on shell text over an app.

### shell-2
- paths: `badge_scripts/lib/shell.lua`, `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/check.lua`
- tests: `tests/test_app_corpus.py`

Run app control checks through the shell as well as the Lua VM: controls drawn in the top and
bottom system gesture strips never receive app taps, so keep app targets in the central square.

### shell-3
- paths: `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/shell.lua`
- tests: `tests/shell_policy.lua`, `tests/test_shell_policy.py`

While an app that takes touch is on screen, only the outer `zones.strip` px at the top and bottom
rim can become a system swipe, after `G.PULL` px of deliberate travel or a flick; a finger low on
the app is the app's. Home, panels and taps-only apps keep the wide strip.

### shell-4
- paths: `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/shell.lua`
- tests: `tests/test_badge_navigation.py`

Check rim gestures on the badge with timed `badge.py trace` paths: a low slow drag keeps the app
(a slow 10 px drift once opened Kept over an app whose eyes follow the finger), a long rim swipe and
a short fast rim flick open Kept, and a short slow rim pull settles back.

### shell-5
- paths: `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/shell.lua`, `badge_scripts/lib/appkit.lua`
- tests: `tests/shell_policy.lua`

An app that takes touch hears every press in its own coordinates, a square app's above and below
its square too (a Happy Face's eyes once ignored a tap at the bottom), and a rim press until it
becomes a pull, which cancels the app's press; an unmoved rim press is the app's tap.

### shell-6
- paths: `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/shell.lua`
- tests: `tests/shell_policy.lua`, `tests/test_ui_sleep.py`

The touch that wakes a dark screen only wakes it.

### shell-7
- paths: `badge_scripts/lib/gestures.lua`, `tests/shell_policy.lua`
- tests: `tests/shell_policy.lua`, `tests/test_shell_policy.py`

Status, link and touch decisions (routing, when a press becomes a pull, commit or retract, tap or
double tap, what a release does) are pure functions in `gestures.lua`: extend `tests/shell_policy.lua`
(plain Lua, milliseconds) for every new case, and keep simulator runs for drawing and timing.

### shell-8
- paths: `badge_scripts/lib/shell.lua`

The shell loads its panels on first use: a module it queries every frame needs an idle answer in
its proxy, never a load.

### shell-9
- paths: `firmware/ear-voice/main/jarvis/jv_client.c`, `firmware/ear-voice/main/wifi.c`, `badge_scripts/lib/gestures.lua`, `abi/kernel.toml`
- tests: `tests/test_abi.py`, `tests/shell_policy.lua`

The kernel reports why it is offline and why Wi-Fi failed as codes (`abi/kernel.toml`
`offline_reasons`, `wifi_problems`); `gestures.lua` words them. Never match a kernel sentence in Lua:
a new reason is a code in the spec, in C and in `G.OFFLINE` or `G.WIFI_PROBLEMS`.

### shell-10
- paths: `firmware/ear-voice/main/lua_runtime.c`
- tests: `tests/test_ui_sleep.py`

An app call the kernel forwards to the shell as an event (such as `brightness()`, which a fade calls
every frame) is coalesced to its latest value per tick and retried when the queue is full; one event
per call can crowd out the wearer's touches.

## ui: the shared UI libraries

### ui-1
- paths: `badge_scripts/lib/*.lua`, `badge_scripts/DESIGN.md`

Each ui library has one job and uses only those listed before it (`badge_scripts/DESIGN.md`,
"Libraries": theme, typeset, pen, shapes, rows, layout, appkit, ui); a widget or shape lives in
exactly one of them.

### ui-2
- paths: `badge_scripts/lib/chrome.lua`, `badge_scripts/lib/captions.lua`, `badge_scripts/lib/widgets.lua`, `server/jarvis/scripts/widgets.py`

`chrome.lua` builds the shell's screens on the ui libraries (tiles, rows, footers, the status pill)
and holds the shell's input over what was shown; `captions.lua` the shell's text over Home and
apps; Jarvis's widgets are ui pages as apps are.

### ui-3
- paths: `badge_scripts/lib/*.lua`, `firmware/ear-voice/main/system_ui.c`

There is one way to build a screen, a tree shown with `gfx.scene`: no compatibility layers, old
widget paths, or a second button or hit-test implementation (the badge, its UI and Jarvis ship
together).

### ui-4
- paths: `badge_scripts/lib/theme.lua`, `badge_scripts/lib/typeset.lua`, `badge_scripts/lib/pen.lua`, `badge_scripts/lib/shapes.lua`, `badge_scripts/lib/rows.lua`, `badge_scripts/lib/layout.lua`, `badge_scripts/lib/appkit.lua`, `badge_scripts/lib/ui.lua`

Keep the ui libraries lean: every app carries them in its 512 KiB of Lua memory (about a quarter of
it). The check (`check.lua`) loads only in the sandbox that checks an app.

### ui-5
- paths: `badge_scripts/lib/*.lua`
- tests: `tests/test_app_corpus.py`

`gfx.measure` returns two values (the width, whether the font has every letter): pass it to
`math.max`/`math.min` or as a call's last argument only in parentheses, or the boolean leaks in
(twice an "attempt to compare number with boolean", caught only by running the writer's examples).

### ui-6
- paths: `badge_scripts/lib/*.lua`

When moving code within a library, a function that names a local declared further down reads a
global instead, silently.

### ui-7
- paths: `badge_scripts/lib/*.lua`

Audit every affected screen, including dialogs, keyboards and configuration pages.

### ui-8
- paths: `badge_scripts/lib/*.lua`, `server/jarvis/scripts/prompts.py`

Keep the rows of a screen the same across its states so it does not jump.

### ui-9
- paths: `badge_scripts/lib/theme.lua`, `server/jarvis/zones.py`, `badge_scripts/lib/shell.lua`
- tests: `tests/test_shell_policy.py`

Screen zones live once in `ui.zones`; a number repeated elsewhere (shell, guide, docs, tests) is a
bug.

### ui-10
- paths: `badge_scripts/lib/rows.lua`, `badge_scripts/lib/ui.lua`, `badge_scripts/lib/settings.lua`
- tests: `tests/test_app_preview_pixels.py`

Run public row and switch controls in an app VM as well as in the shell; check the label, the
switch and both ends of each row.

### ui-11
- paths: `badge_scripts/lib/rows.lua`, `badge_scripts/lib/typeset.lua`, `firmware/ear-voice/main/text.c`

Compare actual widget pixels for ten-digit numbers, hours, Chinese text and long choices.

### ui-12
- paths: `badge_scripts/lib/keyboard.lua`, `firmware/ear-voice/main/text.c`
- tests: `firmware/common/badge_script/tests/test_badge_script.c`

Text editing preserves complete UTF-8 characters, and an answer rejected by the send queue stays
editable.

### ui-13
- paths: `badge_scripts/lib/layout.lua`, `badge_scripts/lib/rows.lua`, `badge_scripts/lib/pen.lua`, `badge_scripts/lib/check.lua`
- tests: `tests/test_app_corpus.py`

A page too tall even shrunk pages itself (at most three screens, its title on each) instead of
being refused; page overflow was the writer's most common refusal. Paging must not hide what the
screen is for: the main button on another screen is a working button in the bottom row, up to four
choices never page one at a time, and a page that fits again forgets its paging. Try a paged app on
the badge: an answer and its Next, a keypad and its value.

### ui-14
- paths: `badge_scripts/lib/ui.lua`
- tests: `tests/test_app_corpus.py`

A builder called wrong says how it is called, at the app's line (the builders tail-call `node`, so
the app is level 2): `ui.dots(5)` failed deep in the library with no widget named, and
`ui.checks(items, done)` or `ui.segments(items, 'id')` were silently ignored and passed the check.

### ui-15
- paths: `badge_scripts/lib/rows.lua`
- tests: `tests/test_app_corpus.py`

Try a widget with the data an app really shows, not only small positive numbers: a chart of winter
temperatures drew its negatives as 0 (a flat line with spikes), and twelve month labels were all cut,
which the check refused. Its scale includes 0 and the negatives, and its labels thin out.

### ui-16
- paths: `badge_scripts/lib/apps.lua`, `badge_scripts/lib/chrome.lua`, `badge_scripts/lib/theme.lua`, `badge_scripts/lib/rows.lua`

Text a wearer must read stays readable: a Kept name too long at 16 px is shown at 14 or 13 before it is
cut (most were cut that fit a little smaller; at 78 px wide neighbours touched, so 76), and a disabled
button's label is `muted` (about 4:1 on its pill; the edge colour was 1.75:1). Look at the screen on the
badge after such a change, and test with long Latin and Chinese names.

### ui-17
- paths: `badge_scripts/lib/ui.lua`, `badge_scripts/lib/rows.lua`
- tests: `tests/test_app_corpus.py`

A builder never drops what an app gives it in silence, and a stricter one keeps the apps already kept
working: a game's field passed its shapes as `shapes = list`, which `ui.group` ignored, so the field
was blank; now named children are an error that shows the form. `ui.choices(items, id)` (a chosen
city) was ignored, then an error that broke kept apps on every tap; it lights that choice. Replay the
vault (`scripts/writer_replay.py --vault`) before making a builder stricter.

### ui-18
- paths: `badge_scripts/lib/rows.lua`

A chart says how much, not only how things compare: its peak's value stands above it, small, with room
kept for it (`peak = false` leaves it out); try it with negative, decimal and large values.

## gfx: drawing, previews and status rings

### gfx-1
- paths: `badge_scripts/lib/halo.lua`, `firmware/ear-voice/main/system_ui.c`
- tests: `tests/test_halo_mask.py`

Status rings share one painter and its buffers: test colour changes under the production memory
and frame budgets, over a running app, through recovery, and while asleep.

### gfx-2
- paths: `firmware/ear-voice/main/app_preview.c`, `firmware/ear-voice/main/system_ui.c`, `firmware/ear-voice/main/thumbnail.h`
- tests: `tests/test_app_preview_pixels.py`, `firmware/ear-voice/tests/host/test_app_preview.c`

Preview tests assert the composed pixels after cached redraws and status-ring frames: a successful
cache request does not prove an image survived publication. Native UI drawing shares the Lua
framebuffer transaction.

### gfx-3
- paths: `firmware/common/badge_script/**`, `firmware/ear-voice/main/system_ui.c`, `firmware/ear-voice/main/lua_runtime.c`
- tests: `firmware/common/badge_script/tests/test_badge_script.c`, `firmware/ear-voice/tests/host/test_screen_snapshot.c`

Graphics tests use the production call and frame limits: exercise a complete board with more than
64 commands, native clipping at extreme coordinates, resource exhaustion through pcall/coroutines,
and pixel output after composition.

### gfx-4
- paths: `firmware/common/badge_script/**`, `firmware/ear-voice/main/system_ui.c`, `firmware/ear-voice/tests/host/*.c`

Native drawing needs its own bounded work budget. Long input simulations yield between samples
rather than silently raising the test VM's limit.

### gfx-5
- paths: `firmware/common/badge_script/**`, `badge_scripts/lib/layout.lua`, `badge_scripts/lib/shapes.lua`

Shared drawing primitives publish incremental changes without an unrelated region or dirty call.
Check composed pixels, clearing of old marks, rapid successive taps, and unchanged paints that
should stay idle.

### gfx-6
- paths: `badge_scripts/lib/layout.lua`, `firmware/common/badge_script/**`, `firmware/ear-voice/main/system_ui.c`
- tests: `tests/test_ui_performance.py`

A screen updated with only a value changed repaints only that value's box: read the rectangles a
scene repainted (the simulator's SCREEN lines, `gfx.scene`'s return) and compare against a fresh
full repaint pixel for pixel.

### gfx-7
- paths: `firmware/ear-voice/main/app_preview.c`, `badge_scripts/lib/apps.lua`

A Kept tile draws the app's first screen under `BADGE_SCRIPT_PREVIEW_STEPS`; when a tile shows only
its initial, read the badge log for the preview's error.

### gfx-8
- paths: `badge_scripts/lib/apps.lua`, `badge_scripts/lib/chrome.lua`, `firmware/ear-voice/main/app_preview.c`

Force a grid repaint while a tile is held: cached thumbnails wait for the grid to paint, and
release restores the running or selected marker.

### gfx-9
- paths: `firmware/common/badge_script/badge_script.c`, `firmware/ear-voice/main/thumbnail.h`, `firmware/ear-voice/main/lua_runtime.c`
- tests: `tests/test_xiangqi_touch.py`, `firmware/ear-voice/tests/host/test_thumbnail.c`

Shape edges are smooth: a pixel an edge of a disc, ring, arc, rounded rectangle or thick line crosses
is blended with what is under it by how much the shape covers it (hard edges stepped on every pill and
ring), and so are a Home tile icon's round corners (`thumbnail.h` icon_cover). Interiors stay solid
runs, so only edge pixels cost more; the outer size is as before. A test
that reads a shape's pixels allows blended edge colours (a 3 px ring is exactly its colour only in
its middle), and a repaint must draw what is under a shape before it (the scene fills the background
first).

### gfx-10
- paths: `badge_scripts/lib/facekit.lua`, `firmware/common/badge_script/badge_script.c`, `abi/kernel.toml`
- tests: `firmware/common/badge_script/tests/test_badge_script.c`

Home's face is smooth: an eye is a mood's outline (made a few heights a frame, the neutral one at
start; a mood change is a quick blink, closing on the old shape and opening on the new: blending two
shapes edge by edge left holes and stray pieces half way) sent as one `gfx.poly` of strips, which the kernel fills with smooth edges as one shape (strips
blended one by one leave seams; points rounded to whole pixels stepped again). Count a face change's
Lua instructions on the host before installing it: the shell's start may spend 200 000 and a frame
60 000, and a UI that goes over is refused on install (an outline made in one frame was).

### gfx-11
- paths: `firmware/common/badge_script/raster.c`, `firmware/common/badge_script/include/badge_raster.h`, `firmware/common/badge_script/badge_script.c`
- tests: `firmware/ear-voice/tests/host/test_raster.c`, `firmware/common/badge_script/tests/test_badge_script.c`

The vector shapes live in raster.c with no Lua (a frame buffer, a clip, a work callback, scratch);
badge_script.c's gfx calls and scene nodes draw through it. Test a shape change there alone
(test_raster.c), and add raster.c to every build that compiles badge_script.c.

### gfx-12
- paths: `firmware/common/badge_script/badge_script.c`, `firmware/ear-voice/main/thumbnail.h`, `badge_scripts/lib/settings.lua`, `badge_scripts/lib/chrome.lua`
- tests: `firmware/common/badge_script/tests/test_badge_script.c`, `firmware/ear-voice/tests/host/test_thumbnail.c`

No hard-cornered square on the round screen. A 240 app that paints its own background (a face's black)
had it end in a square inside the theme's ring: the ring takes the colour the square's four corners
agree on (`gfx.scene`, repainted only when it changes). A Kept tile's picture of such an app fills the
tile, so its round corners are the tile's: a 20% margin left a 48 px hard-cornered square in it. Every
shell surface box (`C.box`) has a radius. Look at the badge's screens zoomed in (Kept, Quick controls,
an app with a dark background), not only at the tests.

### gfx-13
- paths: `badge_scripts/lib/check.lua`, `badge_scripts/lib/chrome.lua`, `badge_scripts/lib/shapes.lua`, `firmware/common/badge_script/include/badge_raster.h`, `firmware/ear-voice/main/lua_runtime.c`, `server/jarvis/scripts/prompts.py`
- tests: `tests/test_app_corpus.py`, `firmware/common/badge_script/tests/test_badge_script.c`

One shape for each round corner, decided once. A tile icon's radius is the shell's (`ui.icon{radius}`),
masked by the host with `raster_round_cover`, the edge `raster_rect` draws (`raster_corner`): the C
side kept its own copy of the tile's size, radius and grid, and that copy hid the hard corner. `C.box`
is round unless told (`C.ROUND`); `C.rect` is square on purpose. Jarvis's apps: the check refuses a
square rect over a rounded rect's corner (`ux-corner`, unless what lies under that corner is the
rect's own colour: `tests/apps/round_ground.lua`), and the writer's guide says so. The app preview
shows the whole screen, not its middle square.

## text: fonts and glyphs

### text-1
- paths: `firmware/ear-voice/main/text.c`, `firmware/ear-voice/main/fonts/*.c`, `firmware/ear-voice/tools/gen_zh16.py`, `server/jarvis/data/badge_builtin16.txt`
- tests: `tests/test_text.py`, `firmware/ear-voice/tests/host/test_text.c`

Missing text needs font evidence: compare each code point's lookup, measured advance and painted
pixels. Generate coverage from the font cmap rather than application-specific lists, and keep the
server manifest paired with the firmware.

### text-2
- paths: `firmware/ear-voice/main/text.c`, `badge_scripts/lib/typeset.lua`
- tests: `firmware/ear-voice/tests/host/test_text.c`

Test fallback sizing, supplementary characters and visible replacements for unsupported glyphs.
Verify the same stored Lua app before and after a renderer fix, without replacing its labels.

### text-3
- paths: `firmware/ear-voice/main/text.c`, `badge_scripts/lib/typeset.lua`, `badge_scripts/lib/pen.lua`
- tests: `tests/test_badge_journeys.py`

Clip nothing to a text's advance width: glyphs overhang it (a final "e" lost its last column until
the text box took the overhang, caught by the journeys' label matching).

### text-4
- paths: `server/jarvis/scripts/writer.py`, `server/jarvis/check.py`
- tests: `tests/test_app_corpus.py`

Text the badge's font cannot draw (emoji) is refused by the writer's lint, never shown as boxes.

## perf: measuring cost

### perf-1
- paths: `firmware/**`, `badge_scripts/lib/**`, `abi/kernel.toml`
- tests: `tests/test_ui_performance.py`

Measure rendering against the production budget before raising limits. Performance changes need a
workload measurement (frame callbacks, paints, font measurements or transport wakeups), not just a
lower requested frame rate.

### perf-2
- paths: `badge_scripts/lib/**`, `firmware/ear-voice/main/*.c`

Keep caches bounded by entry count and source size. Compare visible Wi-Fi state rather than raw
RSSI jitter, and preserve immediate input, moving-panel cadence and sleep/wake behaviour.

### perf-3
- paths: `badge_scripts/lib/**`, `firmware/common/badge_script/**`, `firmware/ear-voice/main/lua_runtime.c`

Measure Lua cost on the badge, not the Mac: a tight loop there runs at ~5 M instructions a second,
but real code (many functions, the string and table libraries, the font) misses the 16 KB
instruction cache and runs ~10x slower, so a Mac benchmark or an
instruction count understates it (a 425-instruction layout took 3.5 ms).

### perf-4
- paths: `badge_scripts/lib/**`, `firmware/common/badge_script/**`, `firmware/ear-voice/main/lua_runtime.c`

Time pieces with an app that prints `now()` deltas, pushed with `scripts/badge.py app-send --replace`
(a changed byte relaunches it). The Lua heap's small blocks come from the kernel's pool, not the
PSRAM allocator (100 us a table before).

### perf-5
- paths: `badge_scripts/lib/**`, `firmware/common/badge_script/**`, `firmware/ear-voice/main/system_ui.c`

Measure drawing cost on the badge (a Lua benchmark pushed with local Jarvis's `POST /api/script`,
`print` lines in the badge log): scaled text, a full-screen clear and present, and Lua allocation
each cost milliseconds there.

### perf-6
- paths: `firmware/ear-voice/main/*.c`, `badge_scripts/lib/**`

A per-task CPU share over 100% is a broken report, not load. When a tap feels slow, read the tap's
handler and present time (status `app_last_call`) and the rectangles it repainted.

## sleep: sleep, wake and the key

### sleep-1
- paths: `badge_scripts/lib/shell.lua`, `badge_scripts/lib/halo.lua`, `firmware/ear-voice/main/kernel.c`, `firmware/ear-voice/main/imu.c`
- tests: `tests/test_ui_sleep.py`

Background connection or idle notifications may update status, but never wake a sleeping screen
or motion sensor.

### sleep-2
- paths: `badge_scripts/lib/shell.lua`, `firmware/ear-voice/main/system_ui.c`, `scripts/update_badge_ui.py`
- tests: `tests/test_ui_sleep.py`

Install the UI while already asleep, then test key, touch and voice wake.

### sleep-3
- paths: `badge_scripts/lib/shell.lua`, `badge_scripts/lib/prefs.lua`
- tests: `tests/test_ui_sleep.py`

Brightness restoration comes from the shell's store (`prefs.lua`), which survives a reload and a
reboot, never from a plain Lua variable; replayed app or mood state never wakes the screen, and an
app's `brightness()` (the `app_light` event) never lights a resting screen. A framebuffer image is
not proof the backlight is on.

### sleep-4
- paths: `firmware/ear-voice/main/kernel.c`, `firmware/common/badge_hal/**`, `badge_scripts/lib/shell.lua`, `badge_scripts/lib/gestures.lua`
- tests: `tests/test_physical_key.py`, `tests/test_ui_sleep.py`

Button checks cover native debounce and the delayed single-click action as well as Lua wake: a
wake press never puts the screen back to sleep after release. Confirm the physical switch
separately with key/backlight telemetry and no injected touch.

### sleep-5
- paths: `firmware/ear-voice/main/main.c`, `firmware/ear-voice/main/kernel.c`, `firmware/ear-voice/sdkconfig*`

Check the CPU retention allocation at boot before assessing sleep power.

### sleep-6
- paths: `badge_scripts/lib/shell.lua`, `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/wifi.lua`
- tests: `tests/shell_policy.lua`

Nothing but use keeps the screen lit: a panel left open rests after 30 s like Home (`G.rests`), and
only work the wearer waits on counts as use (`G.lively`: talking, a voice turn, a Wi-Fi join or the
hotspot). In the badge log, `frames: ... panel 1` must not last past the rest delay with no input.

## motion

### motion-1
- paths: `firmware/common/motion/**`, `firmware/ear-voice/main/pose.c`, `firmware/ear-voice/main/imu.c`, `badge_scripts/lib/motion.lua`
- tests: `firmware/common/motion/tests/test_motion_fusion.c`, `firmware/ear-voice/tests/host/test_motion_api.c`

Test flat and upright gravity vectors, stale samples, sensor restart, library-only consumers and
previews.

### motion-2
- paths: `firmware/common/motion/**`, `firmware/ear-voice/main/pose.c`, `firmware/ear-voice/main/imu.c`, `badge_scripts/lib/motion.lua`

Compare the live sensor with Lua reads over USB (`badge.py motion`) and verify both directions and
recovery in a Kept app. Tell injected tilts from physical motion, and check gyro calibration at
rest on hardware.

## voice: turns, speech and conversation

### voice-1
- paths: `server/jarvis/turn.py`, `server/jarvis/conversation.py`, `firmware/ear-voice/main/voice.c`
- tests: `tests/test_turn_ack.py`, `tests/test_clarification.py`

Interrupt a voice turn and a question, reconnect, and check the next turn for stale text.

### voice-2
- paths: `firmware/ear-voice/main/voice.c`, `firmware/ear-voice/main/jarvis/jv_ws.c`, `firmware/ear-voice/main/jarvis/jv_client.c`
- tests: `tests/test_voice_uplink.py`

A continuously producing microphone never monopolizes the network loop: bound each upload burst,
seal the sample boundary at stop, and test slower-than-real-time uplinks with the mic still
running. Verify that stop reaches the server and that replies and pings still run.

### voice-3
- paths: `server/jarvis/turn.py`, `server/jarvis/tools.py`, `server/jarvis/badge_tools.py`
- tests: `tests/test_turn_ack.py`

Long-running app generation acknowledges the user's request before starting, including silent
tool calls. Test actual audio ordering, a model-supplied acknowledgement, retries, cancellation and
TTS failure.

### voice-4
- paths: `server/jarvis/turn.py`, `server/jarvis/tools.py`, `server/jarvis/badge_tools.py`
- tests: `tests/test_turn_ack.py`

Confirm success only after the tool succeeds; keep fast resets quiet until their result. Preserve
the badge's voice-reply preference.

### voice-5
- paths: `server/jarvis/turn.py`, `server/jarvis/tools.py`
- tests: `tests/test_clarification.py`

Clarification popups get the same voice check before waiting for input: test silent question tool
calls and later question rounds, not just speech after the user answers. Keep a model-supplied
question without adding a duplicate acknowledgement.

### voice-6
- paths: `server/jarvis/turn.py`, `server/jarvis/tools.py`, `server/jarvis/scripts/**`
- tests: `tests/test_clarification.py`

For clarification before app generation, verify that the popup waits, a single answer reaches the
next model round and the generated app uses that choice. Test cancellation and stale popup answers.

### voice-7
- paths: `server/jarvis/audio.py`, `server/jarvis/turn.py`, `firmware/ear-voice/main/voice.c`

For multi-sentence speech, delay audio delivery and verify that synthesis can advance while
playback and popup acknowledgements stay ordered.

### voice-8
- paths: `server/jarvis/audio.py`, `firmware/ear-voice/main/voice.c`, `firmware/ear-voice/main/jarvis/**`, `firmware/ear-voice/sdkconfig*`

Judge speech on the badge's own Wi-Fi to Cloud too, not only over USB (status `last_reply_underruns`
after plugging back in): underruns stay near zero, the audio sent ahead fits the playback buffer,
and the TCP window ÷ the round trip to Cloud exceeds the stream's rate (speech is ~33 KB/s; 5760
bytes at 205 ms gave 28 KB/s).

### voice-9
- paths: `firmware/ear-voice/main/voice.c`, `firmware/ear-voice/main/debug_voice.c`, `firmware/ear-voice/main/wake_word.c`, `scripts/quiet_voice.py`
- tests: `tests/test_quiet_voice.py`, `tests/test_wake_word.py`

After a hardware debugger pause, check that microphone blocks advance in standby. Use a quiet USB
voice turn (`badge.py quiet-voice`) to verify wake detection, transcription and reply samples at
the muted output; cancellation and USB loss release the test mute before the next ordinary turn.

### voice-10
- paths: `badge_scripts/lib/captions.lua`, `badge_scripts/lib/halo.lua`, `badge_scripts/lib/shell.lua`, `badge_scripts/lib/facekit.lua`

Watch the screen through a voice turn (`badge.py screen` every second, over an app and on Home):
listening, thinking and speaking look different at a glance, what was heard and what Jarvis says
are readable with the sound off, and an answer Jarvis shows (a card or list) is readable over an
app, not reduced to a title under the glow.

### voice-11
- paths: `server/jarvis/conversation.py`, `server/jarvis/session.py`, `server/jarvis/scripts/writer.py`
- tests: `tests/test_clarification.py`

For conversational follow-ups, inspect the actual message lists sent to both the chat model and the
Lua writer. Carry a specific request and a clarification through a direct reconnect and a fresh
Cloud worker.

### voice-12
- paths: `server/jarvis/conversation.py`, `server/jarvis/session.py`, `server/jarvis/registry.py`

Return to a worker with older history and verify every choice from a full popup. Check a second
badge with different context and permissions. USB diagnostics may report prior turn counts but
never record conversation text.

### voice-13
- paths: `firmware/ear-voice/main/wake_word.c`, `firmware/ear-voice/main/wake_gate.h`, `firmware/ear-voice/main/wake_gain.h`, `firmware/ear-voice/main/debug_voice.c`, `scripts/wake_check.py`
- tests: `tests/test_wake_word.py`, `firmware/ear-voice/tests/host/test_wake_gate.c`, `firmware/ear-voice/tests/host/test_wake_gain.c`

"Jarvis" is heard the first time, and the model rests through quiet. WakeNet runs only around sound
(a permissive VAD opens `wake_gate.h`), first hearing the 768 ms kept while it rested; it cost 11-13%
of a core all day. The aggressive mode (`DET_MODE_95`): the normal one often needed the name twice.
The audio ring holds 4 s (a game's frame stalled the model 200 ms, a UI install or an app save up to 1.8 s; 512 ms overflowed) and a gap deafens it for 300 ms, not
1.5 s. WakeNet's input has an automatic gain (`wake_gain.h`, at most 4x: the microphone gives speech
at -24 to -30 dBFS). Measure with `badge.py wake-check` (silent: clips at the microphone's levels fed
as its input, no sound, no turn, no model): in December 2026 normal speech 18/20, soft 8/20, look-alike
false wakes 3/20; a lower threshold (0.58) heard soft 12/20 but false-woke 6/20, so the model's stays.
Run a `badge.py ui-install`: `dropped_samples` stays 0. Read the 30 s `wake_word:` line: `resting` near 100% in quiet and near 0% while someone talks
(macOS `say` near the badge, without the name: no turn, no model call), `dropped_samples` flat.

## gen: generated apps, the writer and its prompts

### gen-1
- paths: `server/jarvis/scripts/prompts.py`, `server/jarvis/scripts/writer.py`, `badge_scripts/lib/ui.lua`, `badge_scripts/README.md`
- tests: `tests/test_script_sync.py`, `tests/test_app_corpus.py`

Update `server/jarvis/scripts/prompts.py`, examples and documentation together with public library
changes: `tests/test_script_sync.py` holds the guide to ui.lua's builders and `tests/test_app_corpus.py`
runs every example under the check.

### gen-2
- paths: `server/jarvis/scripts/prompts.py`, `server/jarvis/scripts/writer.py`
- tests: `tests/test_script_sync.py`

Do not invent graphics calls or revive removed screen gestures in prompts or examples.

### gen-3
- paths: `server/jarvis/scripts/**`, `badge_scripts/lib/**`, `server/jarvis/check.py`

Fix a generated app that failed on the badge in the library, the check or the prompt's general
rules, never with app-specific advice.

### gen-4
- paths: `server/jarvis/scripts/prompts.py`, `server/jarvis/scripts/writer.py`, `scripts/app_lab.py`

Check a prompt or library change for generated apps with `scripts/app_lab.py` (billed model calls;
no badge or Vercel): compare its sheet before and after, and look at the screens, not only the pass
count.

### gen-5
- paths: `server/jarvis/scripts/prompts.py`, `server/jarvis/scripts/writer.py`

Name the app's on-screen language explicitly (left alone, the writer picked Spanish for English
requests), and ask the writer for complete, polished apps.

### gen-6
- paths: `server/jarvis/scripts/prompts.py`, `badge_scripts/lib/ui.lua`, `badge_scripts/lib/layout.lua`

Generated screens are pages of rows, groups of shapes and canvases, never coordinates added up for
a whole screen (when the writer added up pixels, about half its tries failed on arithmetic). Extend
`ui` when a screen it cannot express keeps coming up.

### gen-7
- paths: `server/jarvis/scripts/**`, `server/jarvis/check.py`, `badge_scripts/lib/motion.lua`
- tests: `tests/test_app_corpus.py`

Run the selected motion prompt example under `check_app` and in the simulator with a tap and a
moving object; repeat the spoken request after deployment and check the install's check result.

### gen-8
- paths: `server/jarvis/scripts/**`, `server/jarvis/check.py`, `badge_scripts/lib/check.lua`
- tests: `tests/test_app_corpus.py`

Generation fails before sending and in the check on an error, a layout rule or a dead control.

### gen-9
- paths: `server/jarvis/scripts/prompts.py`, `badge_scripts/lib/check.lua`, `badge_scripts/lib/shell.lua`
- tests: `tests/test_app_corpus.py`

Prompt guidance and shared controls agree on app bounds: reject unreachable app controls during
generation with actionable errors, and preserve the shell's own edge controls.

### gen-10
- paths: `server/jarvis/scripts/**`, `deploy/**`

Test the unchanged spoken request again through deployed Jarvis, not a hand-edited replacement
app.

### gen-11
- paths: `server/jarvis/scripts/**`, `badge_scripts/lib/check.lua`, `scripts/app_lab.py`

When reading a generation failure, replay the stored revisions (`badge_scripts/.revisions`) with
`check_app` and `scripts/app_lab.py OUT --code DIR`.

### gen-12
- paths: `server/jarvis/scripts/**`, `badge_scripts/lib/check.lua`, `badge_scripts/UX.md`, `tests/apps/*.lua`
- tests: `tests/test_app_corpus.py`

For any app UX problem follow `badge_scripts/UX.md`: name a rule, add the app to `tests/apps`
expecting it, fix the platform or the writer, and run the corpus and `scripts/ux_check.py` on the
badge.

### gen-13
- paths: `server/jarvis/scripts/**`, `badge_scripts/lib/**`

An interactive app changes state, not merely draws its controls: test a selection and a following
action on the actual saved source. Inspect the result's visible values as well as its buttons (a
running timer with truncated digits is not a readable app).

### gen-14
- paths: `server/jarvis/scripts/**`, `badge_scripts/lib/*.lua`, `firmware/ear-voice/main/lua_runtime.c`

A local-app ownership rejection is not a code error: check it before generation and installation,
and never regenerate or roll back over it.

### gen-15
- paths: `badge_scripts/lib/ui.lua`, `server/jarvis/scripts/prompts.py`
- tests: `tests/test_writer_api.py`

The writer's reference to the ui library lives once, as `--@ row` / `--@ shape` lines above each
builder in `ui.lua`; change a builder and its line together, never a copy in `prompts.py`.

### gen-16
- paths: `badge_scripts/templates/*.lua`, `server/jarvis/scripts/templates.py`
- tests: `tests/test_templates.py`

A template's parameters reach its app only as an escaped Lua literal (they can never become code);
every template passes lint and the badge's check in each of its shapes and needs no permission.

### gen-17
- paths: `server/jarvis/scripts/writer.py`, `server/jarvis/turn.py`
- tests: `tests/test_script_sync.py`

A failed tool result says what happens next. After badge_program's tries are spent the turn cannot run
it again, so the result tells the model not to promise another try; read the final reply of a failed
turn in `logs/turns.jsonl`.

### gen-18
- paths: `server/jarvis/tools.py`, `server/jarvis/scripts/templates.py`, `badge_scripts/templates/**`
- tests: `tests/test_templates.py`

A tool's instructions to the model say whose words they are for: "call the user 'the user'" meant
for a description reached the app's screen ("Choose one answer, user."). A template is used only
when it does everything asked; a counter that "resets each day" needed `daily`, not a promise.

### gen-19
- paths: `server/jarvis/scripts/prompts.py`, `server/jarvis/scripts/writer.py`, `badge_scripts/lib/motion.lua`
- tests: `tests/test_script_sync.py`, `tests/test_writer_tape.py`

A library's guide for the writer is the library's own header, units included (a summary without
"degrees" made a level read every tilt as 90). What the text alone shows is wrong is the lint's: a
'drag' handled with nothing drag = true. The writer's examples pass the lint and the check; the
seed tape keeps a copy of each, updated with it.

### gen-20
- paths: `server/jarvis/scripts/prompts.py`, `firmware/common/badge_script/badge_script.c`, `firmware/ear-voice/main/lua_runtime.c`
- tests: `firmware/common/badge_script/tests/test_badge_script.c`

Give an app the truth it would otherwise make up. `brightness()` returns the level the app is
shown (its own while it holds one, else the wearer's): without it a Sensor Lab invented 50%,
showed it and set it on every start.

### gen-21
- paths: `badge_scripts/lib/appkit.lua`, `badge_scripts/README.md`, `server/jarvis/scripts/prompts.py`

An answer's shape is documented where the writer and app authors read it (README, the permission
prompt), and a failure looks like one: an HTTP 404 or 500 from `fx.fetch` arrived as `ok = true`
with the error page as its value; it is `ok = false`, `error = 'HTTP 404'`, the body still in `value`.

### gen-22
- paths: `scripts/writer_replay.py`, `tests/writer_tape/accepted.jsonl`

A recorded answer the platform now refuses on purpose (a rule added since caught a real bug in it) is
named in `tests/writer_tape/accepted.jsonl` by its code's fingerprint, the rule and why, and counts as
refused, not REGRESSED, so a new REGRESSED stands out. Never put a request's words there: the local
tape holds the wearer's.

### gen-23
- paths: `server/jarvis/scripts/repair.py`, `server/jarvis/scripts/install.py`
- tests: `tests/test_repair.py`

When an app Jarvis wrote crashes on the badge, Jarvis says so on the badge and offers the fix ("<app>
crashed. Fix it?"), once a revision and never during a turn or another question; the writer runs only
on "Fix it" (a billed call the wearer chose), with the error in its request so it works after the app
was left. Test the offer and a decline on the badge; the fix itself with the writer stood in.

### gen-24
- paths: `server/jarvis/scripts/writer.py`
- tests: `tests/test_script_sync.py`

While the writer works the badge says what it is doing in the wearer's language: writing or updating,
then after a refusal what it is fixing, named from the refusal's rule ("让文字放得下", "Fixing a
crash"). It said "Fixing an error (2/3)..." in English whatever went wrong and whoever asked.

### gen-25
- paths: `server/jarvis/scripts/opening.py`, `server/jarvis/scripts/install.py`, `server/jarvis/tools.py`, `firmware/ear-voice/main/app_host.c`, `firmware/ear-voice/main/app_catalog.c`, `firmware/ear-voice/main/jarvis/jv_client.c`
- tests: `tests/test_app_open.py`

The wearer can open any Kept app by voice (`app_open`: "open my habits", the badge's `tiles` read and
`open@<id>`, as a tap on its tile); Jarvis could write, edit and restore apps but not open one. It lists
every Kept app, USB and Inbox ones too, by `tiles`, not `catalog`: `catalog` feeds the vault and edits,
whose `source@`/`stage@` take Jarvis revisions only, and must stay Jarvis apps. Inbox and Trash apps do
not open. A name that matches several apps or none comes back with the names so Jarvis asks; try it on
the badge from Home and from another app, with a USB app Kept (`POST /api/open {"title": ...}`, no model).

## check: the app check

### check-1
- paths: `badge_scripts/lib/check.lua`, `badge_scripts/lib/theme.lua`, `firmware/ear-voice/tests/host/check_app.c`
- tests: `tests/test_app_corpus.py`

A fingertip covers about 60 px: an app's controls are at least `ui.zones.tap` px each way and do not
overlap, and its text overlaps neither other text nor a control's edge (a mark wholly inside its
control is its own). The check enforces this on every screen an app can reach before install.

### check-2
- paths: `badge_scripts/lib/check.lua`, `server/jarvis/check.py`
- tests: `tests/test_app_corpus.py`

A rule that refuses a good app is as wrong as one that passes a bad one: after changing a rule, run
the writer's examples and the corpus under `check_app` (a won game's idle cells once read as dead
controls; a right answer in the accent colour once read as a second main button).

### check-3
- paths: `badge_scripts/lib/check.lua`, `server/jarvis/check.py`, `server/jarvis/scripts/writer.py`

A check that passes while the screen shows nothing the request asked for is a missing rule; an
unchanged edit goes back to the writer once. A check is done when the installed screen shows the
request, not when it rejects the bad version.

### check-4
- paths: `badge_scripts/lib/check.lua`, `firmware/ear-voice/tests/host/check_app.c`
- tests: `tests/test_app_corpus.py`

The check answers every request an app makes and fails it once, so code that runs only when a reply
arrives is tried: a crash there that reaches the badge is a missing event in the check.

### check-5
- paths: `badge_scripts/lib/check.lua`, `firmware/ear-voice/main/lua_runtime.c`, `firmware/ear-voice/tests/host/check_app.c`

The check runs in a sandbox of its own before an app loads (`check_trial`): `check_app` passing
proves the app passes the check, not that it fits its memory while it runs, so run a heavy app in
the simulator or on the badge too.

### check-6
- paths: `badge_scripts/lib/ui.lua`, `badge_scripts/lib/check.lua`, `server/jarvis/scripts/writer.py`, `firmware/ear-voice/tests/host/check_app.c`
- tests: `tests/test_writer_tape.py`

Before changing the ui library, the writer's lint or the check, replay what the model wrote
(`.venv/bin/python scripts/writer_replay.py`, plus `--vault`): a REGRESSED answer is an app the model
got right that the platform now refuses. The host's `check_app` and the badge share their limits
(`BADGE_SCRIPT_CHECK_MEMORY`, 768 KB: the app plus the check; a running app has `BADGE_SCRIPT_APP_MEMORY`, 512 KB).

### check-7
- paths: `badge_scripts/lib/check.lua`, `badge_scripts/lib/layout.lua`

A layout refusal names the limit the writer needs, not only the clash: the square's size, or how tall
a drawing may be on that page. A model fed only "outside the touch area" kept a 270 px group for three
tries.

### check-8
- paths: `badge_scripts/lib/layout.lua`, `badge_scripts/lib/ui.lua`
- tests: `tests/test_app_corpus.py`

What the check passes must look right on the badge. A shape drawn outside its page-row group lands on
the rows around it, so the check refuses it; and a hint must not lead the model to a degenerate fix
(told "a group may be at most 34 px tall", it squeezed a game field to a strip and passed). Replay
the tape (`scripts/writer_replay.py`) after changing a refusal's wording.

### check-9
- paths: `badge_scripts/lib/check.lua`
- tests: `tests/test_app_corpus.py`

The check lets time pass (about 12 s of ticks, or 24 frames) before it judges the screen: a circle
that grew over the title after the first second passed when only the first 300 ms were laid out.

### check-10
- paths: `badge_scripts/lib/check.lua`
- tests: `tests/test_app_corpus.py`

The check judges every screen the controls reach, the same on the badge and the Mac: after the
rounds it taps, on each screen (its title and controls), a control not tried there yet; and it
feeds a swaying pose and a varying microphone level instead of the real sensors. A Sensor Lab's
third screen went unjudged (Prev undid Next) with its labels cut short, and a motion app's Center
was dead on the sensorless Mac but passed on the badge on sensor noise. A drawing that takes drags
may ignore a press at its middle and may reach into the system's strips.

### check-11
- paths: `badge_scripts/lib/check.lua`, `server/jarvis/scripts/prompts.py`
- tests: `tests/test_app_corpus.py`

A screen showing the time (a time standing alone, not under a label like Started) or the battery %
shows it right a minute later: the check's clock and battery move on, only the ticks the app asks
for run, and an unchanged one is `ux-stale`. A Sensor Lab read both once at start, and its Status
screen asked for no ticks.

### check-12
- paths: `badge_scripts/lib/check.lua`, `server/jarvis/scripts/samples.py`, `server/jarvis/scripts/install.py`, `firmware/ear-voice/tests/host/check_app.c`
- tests: `tests/test_app_corpus.py`

The check judges the screen that shows fetched data, with what the URL really answered (the
`samples` library; `ux-sample` while Jarvis tries the app on): answered `{}`, a weather app passed
on its empty screen with every reading on its data screen cut short, and a planted crash there passed
too. The library is on the badge only while Jarvis tries an app on and is removed explicitly (the
retired-library path keeps files when Jarvis has no library folder: a switch left behind refused an
app that fetched seven URLs), so an install from Kept never stops at `ux-sample`; samples stay small
(the check loads them into the app's 512 KiB).

### check-13
- paths: `badge_scripts/lib/check.lua`, `server/jarvis/scripts/prompts.py`
- tests: `tests/test_app_corpus.py`

What a frame costs includes the pixels the badge repaints, not only the Lua: a game whose 360 px canvas
was redrawn every frame ran at 12 frames a second while the check counted 1,000 instructions, and the
writer's own example game was such a canvas. Measure a game's frame rate on the badge after changing
the cost (`PX_US`) or the example.

### check-14
- paths: `badge_scripts/lib/check.lua`
- tests: `tests/test_app_corpus.py`

The check runs a canvas's draw function whenever its rev changes, as the badge repaints it, through a
gfx that checks each call's arguments and paints nothing: a crash in draw passed the check (it only
laid screens out) and the app failed as it started on the badge.

### check-15
- paths: `badge_scripts/lib/layout.lua`, `badge_scripts/lib/check.lua`
- tests: `tests/test_app_corpus.py`

A group that takes a page row and draws nothing is `ux-empty`: the wearer sees a blank where a game
field or drawing should be, and the check passed a game whose field was empty.

### check-16
- paths: `firmware/common/badge_script/include/badge_script.h`, `firmware/ear-voice/main/lua_runtime.c`, `firmware/ear-voice/tests/host/check_app.c`

The check's sandbox has its own memory (`BADGE_SCRIPT_CHECK_MEMORY`, 768 KB), the app plus the check's
code and exploration: at the app's 512 KB a 16 KB app peaked at 382 KB in the check, so a large app
would fail a check it runs fine without. The badge and check_app keep the same limit.

## apps: Kept apps, versions, stores and sources

### apps-1
- paths: `firmware/ear-voice/main/app_*.c`, `firmware/ear-voice/main/kernel.c`, `firmware/common/app_data_store/**`
- tests: `firmware/ear-voice/tests/host/test_app_state.c`

Keep input and networking responsive: never run flash writes or thumbnail generation inline on
those paths. Bound queued work, acknowledge storage only after it succeeds, preserve the old data
on failure, and discard replies belonging to disconnected sessions.

### apps-2
- paths: `firmware/ear-voice/main/app_*.c`, `firmware/ear-voice/main/system_ui.c`

Check protected UI ownership before writing anything.

### apps-3
- paths: `firmware/ear-voice/main/app_*.c`, `server/jarvis/scripts/install.py`, `server/jarvis/vault.py`
- tests: `tests/test_badge_client.py`, `tests/test_badge_navigation.py`

Every app Jarvis installs is a Kept app (`new@`/`edit@` with its `-- jarvis-app` line); no path may
bring back a second kind of app or a slot outside the catalog. Check reboot relaunch and the crash
pause on the Jarvis app that ran last.

### apps-4
- paths: `firmware/ear-voice/main/app_catalog.c`, `firmware/ear-voice/main/app_state.c`, `badge_scripts/lib/apps.lua`
- tests: `firmware/ear-voice/tests/host/test_app_state.c`

Change the catalog revision in the middle of a batch, including while a write is pending: count
acknowledged writes, check the result shown in the original folder, and verify that the UI never
submits another old slot after the change.

### apps-5
- paths: `server/jarvis/scripts/install.py`, `firmware/ear-voice/main/app_*.c`, `server/jarvis/grants.py`
- tests: `tests/test_staged_edits.py`

For an app edit, switch to a second app during generation, replace the Cloud worker and check the
pixels after applying from the original tile. Exercise a stale revision, duplicate names and a
failed candidate.

### apps-6
- paths: `firmware/ear-voice/main/app_*.c`, `server/jarvis/scripts/install.py`, `server/jarvis/badge.py`
- tests: `tests/test_staged_edits.py`

A storage acknowledgement never changes which app Cloud treats as running.

### apps-7
- paths: `firmware/ear-voice/main/app_*.c`, `server/jarvis/scripts/install.py`, `server/jarvis/grants.py`
- tests: `tests/test_staged_edits.py`

Submit malformed Lua to Kept and verify that the badge rejects it before saving. A corrected edit
waits for Apply, and an identical edit reports the permissions actually recorded for that revision.

### apps-8
- paths: `firmware/ear-voice/main/app_catalog.c`, `firmware/ear-voice/main/app_state.c`, `server/jarvis/scripts/install.py`
- tests: `tests/test_staged_edits.py`, `tests/test_native_journeys.py`

A Kept app gets new versions through one catalog job (`install_version`): a staged network version
applied from Kept, or the owner's USB version applied directly.

### apps-9
- paths: `server/jarvis/scripts/install.py`, `server/jarvis/scripts/writer.py`, `server/jarvis/tools.py`, `server/jarvis/grants.py`
- tests: `tests/test_staged_edits.py`, `tests/test_script_sync.py`

Jarvis stages only an edit of an app that is not on screen (or that the wearer left while it was
written); an edit of the app on screen installs in place with `edit@`, tried on and retried like a
new app, and identical bytes never grant a newly asked permission.

### apps-10
- paths: `server/jarvis/scripts/writer.py`, `server/jarvis/scripts/prompts.py`, `server/jarvis/tools.py`
- tests: `tests/test_native_journeys.py`, `tests/test_staged_edits.py`

An edit is only a change to that app: a request for an app with another purpose, even while one is
open, is a new app with its own tile and name; check that the writer's NEW APP answer turns an edit
into a create.

### apps-11
- paths: `firmware/ear-voice/main/app_catalog.c`, `firmware/ear-voice/main/app_source_store.c`, `firmware/ear-voice/main/usb_debug.c`
- tests: `firmware/ear-voice/tests/host/test_app_state.c`

An in-place USB replace changes a content-addressed app's identity in one slot: write the new
identity's folder and name records before the source swap and erase the old ones after it, so an
interruption leaves one complete app. Never let two slots hold one identity.

### apps-12
- paths: `firmware/ear-voice/main/app_*.c`, `firmware/ear-voice/main/usb_debug.c`, `scripts/send_app_to_inbox.py`
- tests: `tests/test_badge_debug.py`

Refuse Inbox, Trash and Jarvis-generated apps over USB. A version that will run starts before it is
written; one that will not is compiled.

### apps-13
- paths: `firmware/ear-voice/main/app_*.c`, `firmware/ear-voice/main/lua_runtime.c`, `scripts/send_app_to_inbox.py`

Replace a running app and check that it restarts on the new code and that a version failing at
startup leaves the old one stored and running; repeat the same file and check that it answers the
same slot.

### apps-14
- paths: `firmware/ear-voice/main/app_*.c`, `badge_scripts/lib/apps.lua`
- tests: `tests/test_staged_edits.py`

Apply a staged update from Kept, including one that fails at startup. Reboot and read back the
folder, title, name and the app's store.

### apps-15
- paths: `firmware/common/app_data_store/**`, `firmware/ear-voice/main/app_*.c`
- tests: `firmware/ear-voice/tests/host/test_app_data_store.c`

An app's store (`store.get` / `store.set`) belongs to its slot: it survives a reboot, a Jarvis edit,
an applied update and a USB replace; a new app in a reused slot starts empty; deleting from Trash
erases it first (a failed erase keeps the app in Trash).

### apps-16
- paths: `firmware/common/app_data_store/**`, `firmware/ear-voice/main/lua_runtime.c`
- tests: `firmware/ear-voice/tests/host/test_app_data_store.c`

The Lua task never waits for a store write (the storage worker writes it, at once after a switch
and at most once a second while the app keeps saving). A damaged store file is never overwritten.

### apps-17
- paths: `firmware/ear-voice/main/app_*.c`, `server/jarvis/scripts/install.py`
- tests: `tests/test_native_journeys.py`

A Jarvis `new@` naming a running local app replaces it: the local app stays in Kept, its store
returns when it runs again, a request naming another hash is refused with "App changed", and a
failed new app restores the local app (still local: no Jarvis calls).

### apps-18
- paths: `server/jarvis/vault.py`, `server/jarvis/registry.py`
- tests: `tests/test_vault.py`

Jarvis keeps every version of its apps that it installs or finds in Kept (`server/jarvis/vault.py`;
`vault.sqlite3` beside the device registry, the shared database in the Cloud), so emptying Trash
never loses one.

### apps-19
- paths: `server/jarvis/vault.py`, `server/jarvis/tools.py`
- tests: `tests/test_vault.py`

Empty Trash on the badge, reconnect, and check that `app_restore` lists the app as removed and
brings it back to Kept and open with its permissions, that an app still in Trash is refused rather
than duplicated, and that a version gone for under 30 days is still there.

### apps-20
- paths: `server/jarvis/grants.py`, `firmware/ear-voice/main/lua_runtime.c`
- tests: `tests/test_grants.py`

Reject a failed app's startup calls, and check permissions when switching between apps with
different grants.

### apps-21
- paths: `firmware/ear-voice/main/app_source_store.c`, `firmware/common/app_data_store/**`
- tests: `firmware/ear-voice/tests/host/test_app_data_store.c`

Exercise a maximum-size script with PSRAM allocations denied during flash verification: a source
read preserves the file and reports failure when PSRAM is exhausted.

### apps-22
- paths: `firmware/ear-voice/main/app_source_store.c`, `server/jarvis/badge.py`, `server/jarvis/scripts/install.py`

Verify source retrieval from a cold Cloud worker, and relaunch the last Jarvis app after reconnecting.

### apps-23
- paths: `firmware/ear-voice/main/app_source_store.c`, `firmware/ear-voice/main/usb_debug.c`, `server/jarvis/protocol.py`, `abi/kernel.toml`
- tests: `tests/test_badge_debug.py`

Count the signed header and UTF-8 bytes at the source limit, exercise JSON escaping in both
directions, and reject a one-byte overflow on USB and Cloud.

### apps-24
- paths: `firmware/common/badge_hal/appdata_mount.c`, `firmware/ear-voice/main/app_*.c`, `server/jarvis/pairing.py`
- tests: `firmware/ear-voice/tests/host/test_appdata_mount.c`

After a factory erase, verify registration and the first app creation: use the production library
sync, save an app to Inbox, then reboot and read back its identity and source.

### apps-25
- paths: `firmware/common/badge_hal/appdata_mount.c`, `firmware/ear-voice/main/app_*.c`
- tests: `firmware/ear-voice/tests/host/test_appdata_mount.c`

An online session and an empty Inbox can both occur when app storage failed to mount: exercise
blank, populated and unreadable storage separately.

### apps-26
- paths: `server/jarvis/vault.py`, `server/jarvis/scripts/writer.py`
- tests: `tests/test_vault.py`, `tests/test_script_sync.py`

An app's intent (`vault.py` `jarvis_specs`) is its source: every successful create, edit, undo and
rebuild adds its ask, an undo takes its edit back out of the asks, and a rebuild sends the model the
asks alone, never the old code or the conversation.

### apps-27
- paths: `server/jarvis/scripts/writer.py`, `server/jarvis/scripts/install.py`, `server/jarvis/vault.py`
- tests: `tests/test_script_sync.py`

The vault keeps only versions the badge accepted: it lists apps to restore, and a refused writer
attempt is not one. The attempt's source is still written for the badge to ask back.

### apps-28
- paths: `server/jarvis/scripts/install.py`
- tests: `tests/test_badge_client.py`

Every install path keeps a version in the vault only after a badge accepts it: the admin install
(`/api/script`) kept refused code as an app to restore, as the writer once did (apps-27).

### apps-29
- paths: `server/jarvis/scripts/install.py`
- tests: `tests/test_badge_workspaces.py`

An install no badge took is not a success: `/api/script` for a badge gone offline (its workspace
stays) answered `ok` with `"sent": []`, and recorded the app's revision and permissions as if it ran.

### apps-30
- paths: `firmware/ear-voice/main/app_catalog.c`, `firmware/ear-voice/main/app_host.c`, `firmware/common/app_data_store/app_data_store.c`

Installing a Jarvis app that is already in Kept (its id) while it is not open updates its slot, as an
edit does; it failed as "check badge storage". A failed save says which: Kept full, the partition full
(with the KB left), or else; and the store logs why a file was not saved. Try an install of an app
already kept, and one on a nearly full badge.

## release: UI packages, the kernel interface and firmware builds

### release-1
- paths: `scripts/update_badge_ui.py`, `badge_scripts/lib/**`, `firmware/ear-voice/main/system_ui.c`
- tests: `tests/test_badge_ui_update.py`

Update one complete UI package: include its dependencies, report hashes of the code actually used,
and keep recovery working.

### release-2
- paths: `badge_scripts/lib/**`, `firmware/**`, `server/jarvis/**`

Remove obsolete implementations and compatibility branches when replacing them; never leave a
blocking fallback reachable.

### release-3
- paths: `badge_scripts/lib/**`, `firmware/ear-voice/main/app_*.c`, `scripts/**`, `server/jarvis/**`

Never remove the user's apps or Mac originals as cleanup.

### release-4
- paths: `badge_scripts/lib/**`, `firmware/**`

Lua-only design changes ship with the installer (`badge.py ui-install`); native changes need
firmware.

### release-5
- paths: `firmware/ear-voice/main/system_ui.c`, `scripts/update_badge_ui.py`, `badge_scripts/lib/shell.lua`
- tests: `tests/test_badge_ui_update.py`

A system UI release is taken only when its shell loads and draws a frame: test a release whose
shell fails only on its first frame.

### release-6
- paths: `firmware/**`, `scripts/update_badge_ui.py`
- tests: `tests/test_badge_ui_update.py`

Test a signed empty update separately from an explicit reset.

### release-7
- paths: `abi/kernel.toml`, `scripts/gen_abi.py`, `server/jarvis/badge.py`
- tests: `tests/test_abi.py`, `tests/test_release_inputs.py`

Bump the kernel interface when lowering limits, and never send new libraries to firmware that lacks
their native API.

### release-8
- paths: `firmware/ear-voice/main/CMakeLists.txt`, `firmware/common/*/CMakeLists.txt`, `firmware/ear-voice/sdkconfig*`

Optimize per component (the Lua VM, badge_script, text.c and the heap build at -O2), and check a
compiler-level change over USB for minutes before it stays: the whole firmware at -O2 hangs its USB
TLS link.

### release-9
- paths: `vercel.json`, `deploy/vercel/ignore_build.sh`, `.dockerignore`, `Dockerfile`
- tests: `tests/test_ignore_build.py`

Jarvis Cloud builds only when a container input changed since the last deployment (the paths
`.dockerignore` lets in), and builds when it cannot tell; a new container input goes into
`.dockerignore`, never around it. Firmware-only pushes each built and stored a fresh image.

### release-10
- paths: `firmware/common/badge_script/badge_script.c`, `firmware/ear-voice/main/*.c`

A static array in the firmware comes out of the chip's internal RAM, which the voice task needs: 22 KB
of drawing buffers (`gfx.poly`'s) left it unable to start (`voice: ESP_ERR_NO_MEM` at boot, no wake
word and no Jarvis link) while everything else looked fine. Put large buffers in PSRAM, made on first
use, and after flashing read the boot log for `ESP_ERR_NO_MEM`.

## journey: scripted journeys

### journey-1
- paths: `scripts/journeys/**`, `scripts/badge_journeys.py`
- tests: `tests/test_badge_journeys.py`

Run new journeys through the shared input guards (`scripts/journeys/guards.py`). Declare the exact
catalog transition before any confirmation, and keep permanent actions in disposable storage.

### journey-2
- paths: `scripts/journeys/**`, `scripts/badge_journeys.py`
- tests: `tests/test_badge_journeys.py`

Stop after uncertain delivery, and separate unattempted cases from misses.

### journey-3
- paths: `scripts/journeys/**`, `badge_scripts/lib/shell.lua`
- tests: `tests/test_native_journeys.py`

Verify panel continuity with a changing value and one score increment per tap.

## game: game apps

### game-1
- paths: `server/jarvis/scripts/**`, `tests/test_chess_app.py`
- tests: `tests/test_chess_app.py`

When testing a generated opponent, play a legal move and verify the reply on the board. For a local
neural opponent, inspect the installed Lua for the forward pass and move selection, then repeat
with Jarvis unreachable.

### game-2
- paths: `server/jarvis/scripts/**`, `server/jarvis/tools.py`
- tests: `tests/test_chess_app.py`

Validate a Cloud opponent's response against the current legal moves. Include move generation and
input callbacks when measuring Lua budgets.

### game-3
- paths: `badge_scripts/lib/**`, `tests/test_xiangqi_touch.py`
- tests: `tests/test_xiangqi_touch.py`

For a gameplay complaint, read the active slot, app title and installed ui-library hash before
choosing a replay, and record which version each result covers.

### game-4
- paths: `badge_scripts/lib/**`, `tests/test_xiangqi_touch.py`
- tests: `tests/test_xiangqi_touch.py`

Replay the same seeded landings from a reset board, including adjacent pieces and sparse
destinations. Count a success only when the intended piece was selected, reached the intended
square and the opponent replied (a different legal move also changes the board and triggers a
reply); report the numerator and denominator apart from physical-finger observations.

## mem: Jarvis's event stream and memory

### mem-1
- paths: `server/jarvis/events.py`, `server/jarvis/memory.py`, `server/jarvis/standing.py`, `server/jarvis/turn.py`
- tests: `tests/test_memory_events.py`

Check who reads what: words a program chose (an event's data, a non-plain event name) stay out of
the status note, the apps' memory reaches the model only through `memory_recall`, marked as data,
and the user's facts never reach a program's turn or an app. Offer and refuse the `memory_*` tools by
the turn's origin, not by the model's judgement.

### mem-2
- paths: `server/jarvis/memory.py`, `server/jarvis/events.py`
- tests: `tests/test_memory_events.py`

A subscriber that raises never ends the badge's connection. Change the memory file only through a
temporary file and a rename, keep the old one until the new one is written, and never write over a
file that could not be read; test an interrupted migration and a full disk.
