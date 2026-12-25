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
(the test files that enforce or exercise it), then the check in one or two sentences: what must hold
and how to check it, not the incident behind it (no stories, dates or measurements; the commit
message keeps the history). IDs are `<area>-<number>` and stable: never renumber or reuse one; add
a rule at the end of its area with the next free number, or start an area. Separate rules by a blank line so branches merge cleanly.
`tests/test_review_rules.py` (the suite's `review_rules` job) checks the format, unique IDs, that
each glob matches a tracked file and that each named test exists.

## proc: how to work and what to report

### proc-1
- paths: `firmware/**`, `badge_scripts/lib/**`, `server/jarvis/**`, `scripts/**`

Before changing code, trace the failing operation and identify which firmware, UI package and server
version are actually running.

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

Run suites that share ports sequentially. Do not edit sources or rebuild shared test binaries during
a suite; use a fixed snapshot.

### proc-5
- paths: `**`
- tests: `tests/run_suite.py`

After an edit, rerun the affected checks (`tests/run_suite.py --changed`). Do not weaken assertions
simply to make a changed test pass.

### proc-6
- paths: `firmware/**`, `badge_scripts/lib/**`, `server/jarvis/**`, `deploy/**`

Report exactly what shipped: record the tested source, firmware and UI hashes, and distinguish local
edits, a GitHub push, a successful Vercel deployment and installation on the badge. Check the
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

### proc-9
- paths: `server/jarvis/turn.py`, `scripts/log_check.py`, `scripts/turn_eval.py`
- tests: `tests/test_log_check.py`, `tests/test_turn_eval.py`, `tests/test_turn_ack.py`

A real failed turn is the best check case: each turn records the status note and the dialogue the
model saw, and log_check keeps each failed one as a draft in logs/turn_eval/drafts.jsonl (private,
never committed; --peek writes none). When it reports one, find whether the model or Jarvis was
wrong; a model mistake becomes a case in turn_eval.py with a judge, its right and wrong move in
test_turn_eval.py, rewritten without the wearer's private words where they are not the point. A
failed turn's spoken apology is in the language the wearer last spoke (turn.failure_phrase).

## usb: the USB link, its owner and its tools

### usb-1
- paths: `scripts/badge*.py`, `scripts/usb_*.py`, `firmware/ear-voice/main/usb_debug.c`, `firmware/ear-voice/main/debug_*.h`
- tests: `tests/test_badge_debug.py`

Operate the actual badge over USB (`scripts/badge.py screen`, `tap`, `status`): send a single
gesture and verify the resulting screen and state. A gesture or transport acknowledgement alone does
not prove that a button, saved setting or app state changed.

### usb-2
- paths: `firmware/ear-voice/main/usb_debug.c`, `firmware/ear-voice/main/debug_*.h`, `firmware/ear-voice/main/system_ui.c`

Keep injected input distinguishable from physical sensor evidence, and never let a screenshot
consume display damage or interfere with an LCD transfer.

### usb-3
- paths: `firmware/ear-voice/main/usb_*.c`, `firmware/ear-voice/main/jarvis/jv_tls_usb.c`, `scripts/usb_*.py`
- tests: `tests/test_usb_secure.py`, `tests/test_tls_usb.py`

Test USB enrollment on the hardware with no certificate, an unrelated key, plaintext commands and an
encrypted replay. Verify rapid reconnection, a trusted capture and input, interrupted maintenance
and Cloud relay recovery.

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

No tool opens the serial port itself: all go through the one owner process and wait their turn there
instead of failing busy while Studio mirrors or an install runs.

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

Online USB tests share the bridge's reader and never add a second one, which can consume encrypted
Cloud frames and lose a pending question. Verify complete debug responses and Cloud traffic
together, including a slow or disconnected debugger.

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

Exercise a complete spoken turn after USB reauthentication. The log hook never encrypts or waits for
USB (a driver may log with the AES lock held), and queued logs belong to the authenticated session
that produced them.

### usb-14
- paths: `scripts/badge_studio.py`, `scripts/studio/**`

A tool that mirrors the badge reads the screen only when it can have changed (Studio keeps a resting
badge's last frame), since each read is encrypted on the badge. Check the badge log's `cpu:` lines
with the tool open.

### usb-15
- paths: `firmware/ear-voice/main/jarvis/jv_client.c`, `firmware/ear-voice/main/jarvis/jv_ws.c`, `scripts/usb_broker.py`

A dropped link logs why on the side that dropped it: every way out of the badge's Jarvis loop logs
its reason, and the broker logs the error that ended its USB session, which the badge cannot report.

### usb-16
- paths: `scripts/usb_secure.py`, `scripts/usb_broker.py`, `firmware/ear-voice/main/usb_link.c`
- tests: `tests/test_usb_secure.py`

The Mac's reader never waits on a write: writes go out from a writer thread, because the badge
cannot read while it sends and cuts a packet short when the Mac stops reading.

### usb-17
- paths: `firmware/ear-voice/main/lua_runtime.c`, `firmware/ear-voice/main/usb_debug.c`, `scripts/badge_debug.py`
- tests: `tests/test_badge_debug.py`

Test app sensors on the badge by feeding them over USB: `tilt` (an app's pose), `move` (a gesture
motion where the fused pose comes in, so the shell's detector sees it) and `mic` (what `mic_level()`
reads). Status names what is injected (usb-2).

### usb-18
- paths: `firmware/ear-voice/main/usb_link.c`, `firmware/ear-voice/main/usb_owner.c`, `scripts/usb_secure.py`, `server/jarvis/scripts/install.py`
- tests: `tests/test_badge_workspaces.py`

The badge ends its encrypted USB session only after 0.5 s of USB reading unplugged (a write's stall
counts only waiting time), records why (`usb_owner_ended`) and replays the last log lines next
session; a lost install answer counts when the badge returns running it (`install.runs_now`). Test
installs right after screen wake and with a screenshot during the install.

### usb-19
- paths: `scripts/usb_secure.py`

A corrupt packet from the badge is saved raw with the three before it (`logs/usb_corrupt/`,
encrypted bytes, private) as the session ends; read a dump before changing the link.

### usb-20
- paths: `scripts/usb_broker.py`
- tests: `tests/test_usb_debug_transport.py`

After a session that dropped under 20 s ago with the badge awake, the broker sends hellos at once
instead of first asking whether the screen rests. A badge first found, or one that dropped while
resting, is still asked.

### usb-21
- paths: `firmware/ear-voice/main/usb_link.c`, `firmware/ear-voice/main/usb_debug.c`, `firmware/ear-voice/main/lua_runtime.c`

Only framed bytes go out on the USB link (the ROM printf channel included), and `usb_debug` runs at
idle priority so diagnostics never starve the app. Run a frame-drawing app with Studio's mirror open
for a minute: no `task_wdt` in `logs/usb_corrupt/` or the badge log, no dropped session in
`logs/usb_broker.log`.

### usb-22
- paths: `firmware/ear-voice/main/lua_runtime.c`, `firmware/ear-voice/main/usb_debug.c`

A status read stays cheap: system library hashes are kept until the UI release is swapped
(`ui_exchange`), not reread and rehashed each time. Time `status` over USB after a change to what it
reports.

### usb-23
- paths: `firmware/ear-voice/main/usb_link.c`

The link reads fast while bytes flow, relay or not. Time a 1 KB request (`voice.test` chunks) while
the badge rests, not only right after a boot: about 40 ms.

### usb-24
- paths: `firmware/ear-voice/main/usb_link.c`, `firmware/ear-voice/main/kernel.c`, `scripts/log_check.py`
- tests: `tests/test_log_check.py`

Nothing but framed bytes reaches the USB link. The ESP32-S3 ROM's printf writes to it by two ways, its
second channel and its character writer while `g_usb_print` is set (ESP-IDF's UART printf setup sets
it): usb_link_start turns off both. A print from an interrupt (the task watchdog's) otherwise lands
inside a frame and the Mac drops the session. What such prints said reaches the logs another way: the
kernel logs a task watchdog through the framed log, with the tasks that held the cores ("task_wdt"),
and log_check names a watchdog print it finds in a corrupt-packet dump.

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

A resting badge and a background admin tab leave Jarvis Cloud idle: no open connection or periodic
poll keeps the Vercel instance running.

### net-9
- paths: `firmware/ear-voice/main/jarvis/jv_client.c`, `firmware/ear-voice/main/jarvis/jv_client.h`
- tests: `tests/test_link_rest.py`

An unused Cloud link rests (closed after 2 minutes without use, a look-in every 15 minutes) and the
wearer never sees it offline. Whatever needs Jarvis (a press, the wake word, an app's request or
send, a gesture) wakes it, and a press keeps the words said while it reconnects.

### net-10
- paths: `firmware/ear-voice/main/jarvis/jv_client.c`, `firmware/ear-voice/main/jarvis/jv_ws.c`, `server/jarvis/gateway.py`, `server/jarvis/auth.py`
- tests: `tests/test_link_rest.py`, `tests/test_device_approval.py`

A refused badge (unknown, rejected, waiting for approval) backs off from a minute to an hour, not a
fixed minute. Jarvis refuses a badge it does not know with HTTP 403 before any WebSocket opens.

## touch: presses, replays and dense layouts

### touch-1
- paths: `badge_scripts/lib/**`, `firmware/ear-voice/main/system_ui.c`, `firmware/common/badge_hal/**`

Find the cause before changing the appearance: trace touch down, capture, movement, release, action
dispatch and completion, and tell a missing sensor event from a cancelled press or a failed
operation. A larger-looking button is not evidence of a fix.

### touch-2
- paths: `badge_scripts/lib/layout.lua`, `badge_scripts/lib/chrome.lua`, `badge_scripts/lib/appkit.lua`, `badge_scripts/lib/gestures.lua`
- tests: `tests/shell_policy.lua`, `tests/test_badge_navigation.py`

Keep a press attached to what the user saw: the target covers the visible button and its identity is
captured on down. Release may tolerate small drift, but never activates a neighbour, a disabled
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

For dense touch layouts, replay off-center taps and taps between eligible points; check the enlarged
choice, Cancel, and changed options while it is open. Exercise a deliberate 720 ms press at a
chooser cell edge and a drag through it, and use a real finger to assess comfort.

### touch-8
- paths: `badge_scripts/lib/layout.lua`, `badge_scripts/lib/appkit.lua`, `badge_scripts/lib/rows.lua`
- tests: `tests/test_recorded_touches.py`

For dense touch surfaces, replay measured contacts against their original geometry. Check preview
while held, correction across a boundary, unavailable-item feedback and cancellation without
activation, and stationary contacts near adjacent rows apart from deliberate corrections.

### touch-9
- paths: `badge_scripts/lib/appkit.lua`, `badge_scripts/lib/layout.lua`, `server/jarvis/scripts/prompts.py`
- tests: `tests/test_xiangqi_touch.py`

When points sit closer than a fingertip, only legal choices are targets: a touch resolves to the
nearest legal choice within reach (a piece owns touches close to it), with a short reason when none
is in reach, from a drag on the app's board canvas (`tests/fixtures/xiangqi_full.lua`).

### touch-10
- paths: `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/theme.lua`, `tests/fixtures/touches/*.json`
- tests: `tests/test_recorded_touches.py`

Size the rim from recorded contacts (Badge Studio's touch reports,
`~/Downloads/badge-touch-report*.html`), not from debug paths at the very edge.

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

Every drag an app is given ends with `up` or `cancel`: one still open when the next finger comes
down, or 300 ms after the finger has left (`rt.touch()`), is cancelled and logged.

### touch-14
- paths: `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/shell.lua`, `badge_scripts/lib/appkit.lua`, `firmware/ear-voice/main/lua_runtime.c`
- tests: `tests/test_shell_policy.py`

A sideways swipe across an app (as far as Kept's page turn, mostly across) turns a paged screen's
page; otherwise only the app gets it (`sys('gesture', name, true)`, swipe_left or swipe_right), not
Jarvis. A swipe right after a drag the app was given belongs to that drag.

### touch-15
- paths: `badge_scripts/lib/appkit.lua`
- tests: `tests/test_appkit_drag.py`

While the finger is down, a pressed control's pill is lighter (darker when it is light) until the
finger lifts or slides 24 px off, drawn on a copy of its node so layout reuse never keeps it.
Disabled controls and drawings that take drags never light.

## shell: the system shell over apps

### shell-1
- paths: `badge_scripts/lib/shell.lua`, `badge_scripts/lib/captions.lua`, `badge_scripts/lib/halo.lua`, `badge_scripts/lib/chrome.lua`

Lasting shell status (link state, a timer or counter) never covers a running app: check a
full-screen board's edge rows and a square app's corners while offline and with a timer running, and
look for key-colour fringes on shell text over an app.

### shell-2
- paths: `badge_scripts/lib/shell.lua`, `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/check.lua`
- tests: `tests/test_app_corpus.py`

Run app control checks through the shell as well as the Lua VM: controls in the top and bottom
system gesture strips never receive app taps, so keep app targets in the central square.

### shell-3
- paths: `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/shell.lua`
- tests: `tests/shell_policy.lua`, `tests/test_shell_policy.py`

While an app that takes touch is on screen, only the outer `zones.strip` px at the top and bottom
rim can become a system swipe, after `G.PULL` px of deliberate travel or a flick; a finger low on
the app is the app's. Home, panels and taps-only apps keep the wide strip.

### shell-4
- paths: `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/shell.lua`
- tests: `tests/test_badge_navigation.py`

Check rim gestures on the badge with timed `badge.py trace` paths: a low slow drag keeps the app, a
long rim swipe and a short fast rim flick open Kept, and a short slow rim pull settles back.

### shell-5
- paths: `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/shell.lua`, `badge_scripts/lib/appkit.lua`
- tests: `tests/shell_policy.lua`

An app that takes touch hears every press in its own coordinates, including a square app's presses
above and below its square, and a rim press until it becomes a pull, which cancels the app's press;
an unmoved rim press is the app's tap.

### shell-6
- paths: `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/shell.lua`
- tests: `tests/shell_policy.lua`, `tests/test_ui_sleep.py`

The touch that wakes a dark screen only wakes it.

### shell-7
- paths: `badge_scripts/lib/gestures.lua`, `tests/shell_policy.lua`
- tests: `tests/shell_policy.lua`, `tests/test_shell_policy.py`

Status, link and touch decisions (routing, when a press becomes a pull, commit or retract, tap or
double tap, what a release does) are pure functions in `gestures.lua`: extend
`tests/shell_policy.lua` for every new case, and keep simulator runs for drawing and timing.

### shell-8
- paths: `badge_scripts/lib/shell.lua`

The shell loads its panels on first use: a module it queries every frame needs an idle answer in its
proxy, never a load.

### shell-9
- paths: `firmware/ear-voice/main/jarvis/jv_client.c`, `firmware/ear-voice/main/wifi.c`, `badge_scripts/lib/gestures.lua`, `abi/kernel.toml`
- tests: `tests/test_abi.py`, `tests/shell_policy.lua`

The kernel reports why it is offline and why Wi-Fi failed as codes (`abi/kernel.toml`
`offline_reasons`, `wifi_problems`) that `gestures.lua` words; never match a kernel sentence in Lua.
A new reason is a code in the spec, in C and in `G.OFFLINE` or `G.WIFI_PROBLEMS`.

### shell-10
- paths: `firmware/ear-voice/main/lua_runtime.c`
- tests: `tests/test_ui_sleep.py`

An app call the kernel forwards to the shell as an event (such as `brightness()`) is coalesced to
its latest value per tick and retried when the queue is full, so it cannot crowd out the wearer's
touches.

### shell-11
- paths: `badge_scripts/lib/lang.lua`, `badge_scripts/lib/chrome.lua`, `badge_scripts/lib/settings.lua`, `badge_scripts/lib/apps.lua`, `badge_scripts/lib/wifi.lua`, `badge_scripts/lib/keyboard.lua`, `badge_scripts/lib/captions.lua`, `badge_scripts/lib/shell.lua`, `badge_scripts/words.txt`, `server/jarvis/words.py`
- tests: `tests/test_lang.py`

The system UI's words are English in the code and said in the wearer's language where they are
drawn: chrome's titles, rows and buttons translate themselves, a plain label of system words calls
lang (never one of the wearer's data: a network's or an app's name), and a new word goes in
`badge_scripts/words.txt`. The words of other languages are the model's (words.py), never a table in
the code: code only guards what the shell cannot use (its %s and %t, the font, one line), which stays
English; check a language's Settings on the badge after its words arrive.

## ui: the shared UI libraries

### ui-1
- paths: `badge_scripts/lib/*.lua`, `badge_scripts/DESIGN.md`

Each ui library has one job and uses only those listed before it (`badge_scripts/DESIGN.md`,
"Libraries": theme, typeset, pen, shapes, rows, layout, appkit, ui); a widget or shape lives in
exactly one of them.

### ui-2
- paths: `badge_scripts/lib/chrome.lua`, `badge_scripts/lib/captions.lua`, `badge_scripts/lib/widgets.lua`, `server/jarvis/scripts/widgets.py`

`chrome.lua` builds the shell's screens on the ui libraries (tiles, rows, footers, the status pill)
and holds the shell's input over what was shown; `captions.lua` holds the shell's text over Home and
apps; Jarvis's widgets are ui pages as apps are.

### ui-3
- paths: `badge_scripts/lib/*.lua`, `firmware/ear-voice/main/system_ui.c`

There is one way to build a screen, a tree shown with `gfx.scene`: no compatibility layers, old
widget paths, or a second button or hit-test implementation.

### ui-4
- paths: `badge_scripts/lib/theme.lua`, `badge_scripts/lib/typeset.lua`, `badge_scripts/lib/pen.lua`, `badge_scripts/lib/shapes.lua`, `badge_scripts/lib/rows.lua`, `badge_scripts/lib/layout.lua`, `badge_scripts/lib/appkit.lua`, `badge_scripts/lib/ui.lua`

Keep the ui libraries lean: every app carries them in its 512 KiB of Lua memory. The check
(`check.lua`) loads only in the sandbox that checks an app.

### ui-5
- paths: `badge_scripts/lib/*.lua`
- tests: `tests/test_app_corpus.py`

`gfx.measure` returns two values (the width, whether the font has every letter): pass it to
`math.max`/`math.min` or as a call's last argument only in parentheses, so the boolean does not leak
in.

### ui-6
- paths: `badge_scripts/lib/*.lua`

When moving code within a library, check that no function names a local declared further down: it
silently reads a global instead.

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

Run public row and switch controls in an app VM as well as in the shell; check the label, the switch
and both ends of each row.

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

A page too tall even shrunk pages itself (at most three screens, its title on each) rather than
being refused: the main button works in the bottom row, up to four choices never page one at a time,
and a page that fits again stops paging. Try an answer with its Next and a keypad on the badge.

### ui-14
- paths: `badge_scripts/lib/ui.lua`
- tests: `tests/test_app_corpus.py`

A builder called wrong says how it is called, at the app's line (the builders tail-call `node`, so
the app is level 2); check that calls like `ui.dots(5)`, `ui.checks(items, done)` and
`ui.segments(items, 'id')` fail this way.

### ui-15
- paths: `badge_scripts/lib/rows.lua`
- tests: `tests/test_app_corpus.py`

Try a widget with the data an app really shows, not only small positive numbers: a chart's scale
includes 0 and the negatives, and its labels thin out rather than being cut.

### ui-16
- paths: `badge_scripts/lib/apps.lua`, `badge_scripts/lib/chrome.lua`, `badge_scripts/lib/theme.lua`, `badge_scripts/lib/rows.lua`

Text a wearer must read stays readable: a Kept name too long at 16 px is shown at 14 or 13 px
(within 76 px) before it is cut, and a disabled button's label is `muted` (about 4:1 on its pill).
Check on the badge with long Latin and Chinese names.

### ui-17
- paths: `badge_scripts/lib/ui.lua`, `badge_scripts/lib/rows.lua`
- tests: `tests/test_app_corpus.py`

A builder never silently drops what an app gives it (named children in `ui.group` are an error that
shows the form; `ui.choices(items, id)` lights that choice). A shape is the table it is given
(`ui.circle{...}` marks it, nothing is copied): the check refuses one table given as two shapes.

### ui-18
- paths: `badge_scripts/lib/rows.lua`

A chart says how much, not only how things compare: its peak's value stands above it, small, with
room kept for it (`peak = false` leaves it out); try it with negative, decimal and large values.

### ui-19
- paths: `server/jarvis/scripts/screens/*.py`, `server/jarvis/scripts/widgets.py`, `badge_scripts/lib/widgets.lua`, `badge_scripts/lib/screen.lua`, `server/jarvis/tools.py`
- tests: `tests/test_data_apps.py`, `tests/test_native_journeys.py`

A badge_show screen is data, never code: Jarvis checks every row and shape field, refuses a screen
too big for the badge or a field it does not take, saying what to change, and the shell builds and
lays it out once in a protected call. A row kind lives in screens.py and screen.lua together; show
it with `POST /api/tool/badge_show` and look with `badge.py screen`.

### ui-20
- paths: `server/jarvis/face.py`, `badge_scripts/lib/facekit.lua`, `badge_scripts/lib/shell.lua`
- tests: `tests/test_face.py`, `tests/test_ui_cost.py`

A badge_face spec is checked against what facekit draws (each field, enum and range there), comes back
the same from the shell's store (`facekit.pack`/`unpack`: text that reads as a number stays text), and
a face accepted costs at most a quarter more than the built-in one (face.COST: each part the larger of
its host count, which the kernel's 60 000-instruction call limit shares with the rest of Home's frame,
and its time on the badge). Its description says which choices keep the face
still (perf-9), and a calm restyled face keeps its still key. A new face draws afresh (the
canvas's key reset) and reset brings the built-in one back.

### ui-21
- paths: `badge_scripts/lib/ui.lua`, `badge_scripts/lib/shapes.lua`, `badge_scripts/lib/pen.lua`
- tests: `tests/test_app_corpus.py`, `tests/test_script_sync.py`

A shape's guide line says where its box is: a label's `y` is its top and it is `size` tall, its `x`
the left, centre or right edge by `align`. A list as a label's `color` colours its letters in turn
(one text node a letter, judged as one text). Render a changed builder with
`scripts/app_lab.py OUT --code DIR` and look at the picture.


## gfx: drawing, previews and status rings

### gfx-1
- paths: `badge_scripts/lib/halo.lua`, `firmware/ear-voice/main/system_ui.c`
- tests: `tests/test_halo_mask.py`

Status rings share one painter and its buffers: test colour changes under the production memory and
frame budgets, over a running app, through recovery, and while asleep.

### gfx-2
- paths: `firmware/ear-voice/main/app_preview.c`, `firmware/ear-voice/main/system_ui.c`, `firmware/ear-voice/main/thumbnail.h`
- tests: `tests/test_app_preview_pixels.py`, `firmware/ear-voice/tests/host/test_app_preview.c`

Preview tests assert the composed pixels after cached redraws and status-ring frames, not just a
successful cache request. Native UI drawing shares the Lua framebuffer transaction.

### gfx-3
- paths: `firmware/common/badge_script/**`, `firmware/ear-voice/main/system_ui.c`, `firmware/ear-voice/main/lua_runtime.c`
- tests: `firmware/common/badge_script/tests/test_badge_script.c`, `firmware/ear-voice/tests/host/test_screen_snapshot.c`

Graphics tests use the production call and frame limits: exercise a complete board with more than 64
commands, native clipping at extreme coordinates, resource exhaustion through pcall/coroutines, and
pixel output after composition.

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

Force a grid repaint while a tile is held: cached thumbnails wait for the grid to paint, and release
restores the running or selected marker.

### gfx-9
- paths: `firmware/common/badge_script/badge_script.c`, `firmware/ear-voice/main/thumbnail.h`, `firmware/ear-voice/main/lua_runtime.c`
- tests: `tests/test_xiangqi_touch.py`, `firmware/ear-voice/tests/host/test_thumbnail.c`

Edge pixels of discs, rings, arcs, rounded rectangles, thick lines and a Home tile icon's round
corners (`thumbnail.h` icon_cover) blend with what is under them by coverage, and interiors stay
solid runs. Pixel tests allow blended edge colours, and a repaint draws what is under a shape first.

### gfx-10
- paths: `badge_scripts/lib/facekit.lua`, `firmware/common/badge_script/badge_script.c`, `abi/kernel.toml`
- tests: `firmware/common/badge_script/tests/test_badge_script.c`

Home's eyes are mood outlines, built a few heights a frame (neutral at start) and sent as one
`gfx.poly` of strips with unrounded points, which the kernel fills as one smooth shape; a mood
change is a quick blink. Count a face change's Lua instructions on the host first: at most 200 000
at the shell's start, 60 000 a frame.

### gfx-11
- paths: `firmware/common/badge_script/raster.c`, `firmware/common/badge_script/include/badge_raster.h`, `firmware/common/badge_script/badge_script.c`
- tests: `firmware/ear-voice/tests/host/test_raster.c`, `firmware/common/badge_script/tests/test_badge_script.c`

The vector shapes live in raster.c with no Lua (a frame buffer, a clip, a work callback, scratch),
and badge_script.c's gfx calls and scene nodes draw through it. Test a shape change there alone
(test_raster.c), and add raster.c to every build that compiles badge_script.c.

### gfx-12
- paths: `firmware/common/badge_script/badge_script.c`, `firmware/ear-voice/main/thumbnail.h`, `badge_scripts/lib/settings.lua`, `badge_scripts/lib/chrome.lua`
- tests: `firmware/common/badge_script/tests/test_badge_script.c`, `firmware/ear-voice/tests/host/test_thumbnail.c`

No hard-cornered square on the round screen: around an app that paints its own background the ring
takes the colour its four corners agree on, a Kept tile's picture of such an app fills the tile, and
every shell surface box (`C.box`) has a radius. Check the badge's screens zoomed in (Kept, Quick
controls, a dark app).

### gfx-13
- paths: `badge_scripts/lib/check.lua`, `badge_scripts/lib/chrome.lua`, `badge_scripts/lib/shapes.lua`, `firmware/common/badge_script/include/badge_raster.h`, `firmware/ear-voice/main/lua_runtime.c`, `server/jarvis/scripts/prompts.py`
- tests: `tests/test_app_corpus.py`, `firmware/common/badge_script/tests/test_badge_script.c`

Each rounded corner is defined once: tile icons take the shell's radius (`ui.icon{radius}`) and are
masked with `raster_round_cover`, `C.box` is round by default and `C.rect` square. The check refuses
a square rect over a rounded rect's corner (`ux-corner`) unless it is over its own colour.


### gfx-14
- paths: `firmware/common/badge_script/include/badge_raster.h`, `firmware/ear-voice/main/text.c`, `firmware/ear-voice/main/lua_runtime.c`
- tests: `firmware/ear-voice/tests/host/test_raster.c`

Over the shell layer's see-through key (`BADGE_KEY565`, #ff00ff), an edge or a glyph's soft edge is
the colour or the key, never a blend with it: the blend is a near-magenta the composer cannot tell
from a colour, a fringe around shell pills and text over an app. Check a caption over an app with
`badge.py screen`: no pixel near magenta.

### gfx-15
- paths: `firmware/common/badge_script/raster.c`, `firmware/common/badge_script/badge_script.c`, `firmware/common/badge_script/include/badge_raster.h`
- tests: `firmware/ear-voice/tests/host/test_raster.c`

A shape costs the pixels it draws, not the box around it: a ring or an arc visits only its band in
each row, and a scene bounds an arc by `raster_arc_box`, not by its circle. For a new or changed shape,
compare its pixels with a per-pixel reference and bound its work count in test_raster.c, then time an
app that moves it on the badge (`scripts/badge.py status`: `app_cpu_us.frames` over `app_frames`).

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

Clip nothing to a text's advance width: glyphs overhang it, so the text box includes the overhang.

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

Keep caches bounded by entry count and source size. Compare visible Wi-Fi state rather than raw RSSI
jitter, and preserve immediate input, moving-panel cadence and sleep/wake behaviour.

### perf-3
- paths: `badge_scripts/lib/**`, `firmware/common/badge_script/**`, `firmware/ear-voice/main/lua_runtime.c`

Measure Lua cost on the badge, not the Mac: a Mac benchmark or an instruction count understates real
code, which misses the badge's instruction cache.

### perf-4
- paths: `badge_scripts/lib/**`, `firmware/common/badge_script/**`, `firmware/ear-voice/main/lua_runtime.c`

Time pieces with an app that prints `now()` deltas, pushed with `scripts/badge.py app-send
--replace` (a changed byte relaunches it). The Lua heap's small blocks come from the kernel's pool,
not the PSRAM allocator.

### perf-5
- paths: `badge_scripts/lib/**`, `firmware/common/badge_script/**`, `firmware/ear-voice/main/system_ui.c`

Measure drawing cost on the badge with a Lua benchmark pushed through local Jarvis's `POST
/api/script`, reading its `print` lines in the badge log; include scaled text, a full-screen clear
and present, and Lua allocation.

### perf-6
- paths: `firmware/ear-voice/main/*.c`, `badge_scripts/lib/**`

A per-task CPU share over 100% is a broken report, not load. When a tap feels slow, read the tap's
handler and present time (status `app_last_call`) and the rectangles it repainted.

### perf-7
- paths: `server/jarvis/backends.py`, `server/jarvis/turn.py`, `scripts/log_check.py`
- tests: `tests/test_e2e.py`, `tests/test_log_check.py`

Each model round records the tokens billed (prompt, of them cached, out) in `logs/turns.jsonl`, and
the log check sums them since the last check: when a change touches the prompt or the tools, compare
the prompt tokens and the cached share before and after.

### perf-8
- paths: `firmware/ear-voice/main/voice.c`, `firmware/ear-voice/main/wake_word.c`, `firmware/ear-voice/main/jarvis/jv_client.c`, `firmware/ear-voice/components/sugarat_audio/src/sugarat_audio.c`, `firmware/ear-voice/main/usb_debug.c`, `scripts/studio/studio.js`
- tests: `tests/test_wake_word.py`

What runs on every microphone sample runs all day: no double-precision math there (the S3 has no
unit for it; one double sum per sample was 2% of a core), no division per sample, and integers or
float. A steady share of a task in the kernel's 30 s `cpu:` line has a name before it is fixed:
`usb_debug: served` says which requests a Mac tool sent (Studio's mirror asked a sleeping badge's
status once a second, 4% of a core), and holding the USB link shows what it costs.

### perf-9
- paths: `badge_scripts/lib/facekit.lua`, `badge_scripts/lib/shell.lua`
- tests: `tests/face_cost.lua`, `tests/test_ui_cost.py`

Home's face redraws only when it would draw something else: the shell keeps its canvas rev while
face.still gives the same key, and the kernel then skips the drawing (Home awake went from 36.5% of a
core to 4.5%). A face feature that moves with time (a background, bob, an animation, a mood's show)
makes still return nil while it moves; face_cost.lua checks that each still frame draws what the last
one with that key drew.


### perf-10
- paths: `firmware/ear-voice/main/lua_runtime.c`, `firmware/common/badge_script/badge_script.c`, `firmware/common/badge_script/include/badge_script.h`
- tests: `firmware/common/badge_script/tests/test_badge_script.c`

The script task never holds a core long enough to starve its idle task (the task watchdog): its loop
rests every REST_EVERY_MS even while frames are due, and one long call (a load, the app check) gives
the CPU back every BADGE_SCRIPT_BREATHE_MS (host breathe). Check the badge log while Jarvis writes an
app and speaks: `kernel: cpu:` keeps script under 100% and no `task_wdt` appears.

### perf-11
- paths: `badge_scripts/lib/layout.lua`, `badge_scripts/lib/appkit.lua`, `badge_scripts/lib/shapes.lua`
- tests: `tests/test_ui_cost.py`, `tests/layout_cost.lua`

Reuse in the layout is kept only where it costs less than laying out again: compare both ways in
instructions (`tests/layout_cost.lua`) and time a frame on the badge (`scripts/badge.py status`:
`app_cpu_us.frames` over `app_frames`) with everything moving and with everything still. A plain
shape is laid out afresh.

## sleep: sleep, wake and the key

### sleep-1
- paths: `badge_scripts/lib/shell.lua`, `badge_scripts/lib/halo.lua`, `firmware/ear-voice/main/kernel.c`, `firmware/ear-voice/main/imu.c`
- tests: `tests/test_ui_sleep.py`

Background connection or idle notifications may update status, but never wake a sleeping screen or
motion sensor.

### sleep-2
- paths: `badge_scripts/lib/shell.lua`, `firmware/ear-voice/main/system_ui.c`, `scripts/update_badge_ui.py`
- tests: `tests/test_ui_sleep.py`

Install the UI while already asleep, then test key, touch and voice wake.

### sleep-3
- paths: `badge_scripts/lib/shell.lua`, `badge_scripts/lib/prefs.lua`
- tests: `tests/test_ui_sleep.py`

Brightness restoration comes from the shell's store (`prefs.lua`), never a plain Lua variable;
replayed app or mood state never wakes the screen, and an app's `brightness()` (the `app_light`
event) never lights a resting screen. A framebuffer image is not proof the backlight is on.

### sleep-4
- paths: `firmware/ear-voice/main/kernel.c`, `firmware/common/badge_hal/**`, `badge_scripts/lib/shell.lua`, `badge_scripts/lib/gestures.lua`
- tests: `tests/test_physical_key.py`, `tests/test_ui_sleep.py`

Button checks cover native debounce and the delayed single-click action as well as Lua wake, and a
wake press never puts the screen back to sleep after release. Confirm the physical switch separately
with key/backlight telemetry and no injected touch.

### sleep-5
- paths: `firmware/ear-voice/main/main.c`, `firmware/ear-voice/main/kernel.c`, `firmware/ear-voice/sdkconfig*`

Check the CPU retention allocation at boot before assessing sleep power.

### sleep-6
- paths: `badge_scripts/lib/shell.lua`, `badge_scripts/lib/gestures.lua`, `badge_scripts/lib/wifi.lua`
- tests: `tests/shell_policy.lua`

Only use keeps the screen lit: a panel left open rests after 30 s like Home (`G.rests`), and only
work the wearer waits on counts as use (`G.lively`: talking, a voice turn, a Wi-Fi join or the
hotspot). In the badge log, `frames: ... panel 1` must not last past the rest delay with no input.

### sleep-7
- paths: `badge_scripts/lib/shell.lua`, `badge_scripts/lib/gestures.lua`
- tests: `tests/shell_policy.lua`

A link that rests with the badge (the Mac's USB relay sleeps) is not offline to the wearer: the
offline Wi-Fi offer (`G.wifi_offer`) counts only time the screen is on and never wakes it. On the
badge over USB, let it rest for three minutes: the log shows no `standby: screen on` without a touch,
the key or the wake word.

### sleep-8
- paths: `badge_scripts/lib/shell.lua`
- tests: `tests/test_ui_sleep.py`

The touch that wakes a dark screen only wakes it: every finger event while dark ends any press and
does nothing else, including a press the screen went dark under (its moves still arrive). Test with a
press left open across standby, then a drag from the top: Quick controls stay closed.

### sleep-9
- paths: `badge_scripts/lib/reminders.lua`, `badge_scripts/lib/widgets.lua`, `badge_scripts/lib/shell.lua`, `server/jarvis/standing.py`, `scripts/usb_bridge.py`
- tests: `tests/test_reminders.py`, `tests/reminders_lib.lua`, `tests/test_usb_debug_transport.py`

A timed reminder never depends on Jarvis being reachable when it is due: the badge holds its next times
and words, rings what Jarvis did not take, and says what it rang before Jarvis runs anything overdue, so
one is neither missed nor heard twice. Test each with Jarvis gone, asleep behind the relay, back late,
and failing mid-turn; the ring is the one thing besides use that lights a resting screen.

### sleep-10
- paths: `badge_scripts/lib/*.lua`, `server/jarvis/standing.py`

The badge has no wall clock: what it must do later is a time from now on `now()`'s wrapping 32 bits,
kept with the moment it was saved, and a time saved before a reboot is dropped, never counted again.

## motion

### motion-1
- paths: `firmware/common/motion/**`, `firmware/ear-voice/main/pose.c`, `firmware/ear-voice/main/imu.c`, `badge_scripts/lib/motion.lua`
- tests: `firmware/common/motion/tests/test_motion_fusion.c`, `firmware/ear-voice/tests/host/test_motion_api.c`

Test flat and upright gravity vectors, stale samples, sensor restart, library-only consumers and
previews.

### motion-2
- paths: `firmware/common/motion/**`, `firmware/ear-voice/main/pose.c`, `firmware/ear-voice/main/imu.c`, `badge_scripts/lib/motion.lua`

Compare the live sensor with Lua reads over USB (`badge.py motion`) and verify both directions and
recovery in a Kept app. Tell injected tilts from physical motion, and check gyro calibration at rest
on hardware.

### motion-3
- paths: `firmware/ear-voice/main/pose.c`, `firmware/ear-voice/main/lua_runtime.c`, `badge_scripts/lib/shell.lua`
- tests: `firmware/ear-voice/tests/host/test_motion_api.c`, `tests/test_link_rest.py`

What samples motion slowly while the badge is still wakes the moment it moves (`pose_on_move`), so a
gesture's first swing is seen, not the next still-pace tick; a simulated gesture must pass repeated
runs (`test_link_rest`'s shake), never one.

### motion-4
- paths: `firmware/ear-voice/main/*.c`
- tests: `tests/test_link_rest.py`

How long ago something happened is `now - then` in uint32_t, compared with the period; never
`(int32_t)(then + period - now)` when `then` may be 0 or weeks old: past 2^31 ms the wait comes out as
weeks. A signed difference is only for a deadline set a moment ago.

## voice: turns, speech and conversation

### voice-1
- paths: `server/jarvis/turn.py`, `server/jarvis/conversation.py`, `firmware/ear-voice/main/voice.c`
- tests: `tests/test_turn_ack.py`, `tests/test_clarification.py`

Interrupt a voice turn and a question, reconnect, and check the next turn for stale text.

### voice-2
- paths: `firmware/ear-voice/main/voice.c`, `firmware/ear-voice/main/jarvis/jv_ws.c`, `firmware/ear-voice/main/jarvis/jv_client.c`
- tests: `tests/test_voice_uplink.py`

Bound each upload burst so a continuously producing microphone never monopolizes the network loop,
and seal the sample boundary at stop. Test slower-than-real-time uplinks with the mic running: stop
reaches the server and replies and pings still run.

### voice-3
- paths: `server/jarvis/turn.py`, `server/jarvis/tools.py`, `server/jarvis/badge_tools.py`
- tests: `tests/test_turn_ack.py`

Long-running app generation acknowledges the user's request before starting, including on silent
tool calls. Test actual audio ordering, a model-supplied acknowledgement, retries, cancellation and
TTS failure.

### voice-4
- paths: `server/jarvis/turn.py`, `server/jarvis/tools.py`, `server/jarvis/badge_tools.py`
- tests: `tests/test_turn_ack.py`

Confirm success only after the tool succeeds and keep fast resets quiet until their result. Preserve
the badge's voice-reply preference.

### voice-5
- paths: `server/jarvis/turn.py`, `server/jarvis/tools.py`
- tests: `tests/test_clarification.py`

Clarification popups get the same voice check before waiting for input, tested on silent question
tool calls and later question rounds, not only speech after the answer. Keep a model-supplied
question without adding a duplicate acknowledgement.

### voice-6
- paths: `server/jarvis/turn.py`, `server/jarvis/tools.py`, `server/jarvis/scripts/**`
- tests: `tests/test_clarification.py`

For clarification before app generation, verify that the popup waits, a single answer reaches the
next model round and the generated app uses that choice. Test cancellation and stale popup answers.

### voice-7
- paths: `server/jarvis/audio.py`, `server/jarvis/turn.py`, `firmware/ear-voice/main/voice.c`

For multi-sentence speech, delay audio delivery and verify that synthesis can advance while playback
and popup acknowledgements stay ordered.

### voice-8
- paths: `server/jarvis/audio.py`, `firmware/ear-voice/main/voice.c`, `firmware/ear-voice/main/jarvis/**`, `firmware/ear-voice/sdkconfig*`

Judge speech over the badge's own Wi-Fi to Cloud, not only USB (status `last_reply_underruns` after
plugging back in). Underruns stay near zero, the audio sent ahead fits the playback buffer, and the
TCP window ÷ the round trip to Cloud exceeds the stream's rate (~33 KB/s).

### voice-9
- paths: `firmware/ear-voice/main/voice.c`, `firmware/ear-voice/main/debug_voice.c`, `firmware/ear-voice/main/wake_word.c`, `scripts/quiet_voice.py`
- tests: `tests/test_quiet_voice.py`, `tests/test_wake_word.py`

After a hardware debugger pause, microphone blocks advance in standby. A quiet USB voice turn
(`badge.py quiet-voice`) verifies wake detection, transcription and reply samples at the muted
output, and cancellation and USB loss release the test mute before the next ordinary turn.

### voice-10
- paths: `badge_scripts/lib/captions.lua`, `badge_scripts/lib/halo.lua`, `badge_scripts/lib/shell.lua`, `badge_scripts/lib/facekit.lua`

Watch a voice turn with `badge.py screen` every second, over an app and on Home. Listening, thinking
and speaking look different at a glance, heard and spoken text reads with the sound off, and a shown
card or list stays readable over an app, not reduced to a title under the glow.

### voice-11
- paths: `server/jarvis/conversation.py`, `server/jarvis/session.py`, `server/jarvis/scripts/writer.py`
- tests: `tests/test_clarification.py`

For conversational follow-ups, inspect the actual message lists sent to both the chat model and the
Lua writer. Carry a specific request and a clarification through a direct reconnect and a fresh
Cloud worker.

### voice-12
- paths: `server/jarvis/conversation.py`, `server/jarvis/session.py`, `server/jarvis/registry.py`

Return to a worker with older history and verify every choice from a full popup, and check a second
badge with different context and permissions. USB diagnostics may report prior turn counts but never
record conversation text.

### voice-13
- paths: `firmware/ear-voice/main/wake_word.c`, `firmware/ear-voice/main/wake_gate.h`, `firmware/ear-voice/main/wake_gain.h`, `firmware/ear-voice/main/debug_voice.c`, `scripts/wake_check.py`
- tests: `tests/test_wake_word.py`, `firmware/ear-voice/tests/host/test_wake_gate.c`, `firmware/ear-voice/tests/host/test_wake_gain.c`

WakeNet runs only while the gate's VAD hears sound that is also louder than the room (wake_gate_loud:
the room's mean level, learnt from the chunks that are not loud), hearing first the 768 ms kept before
it; the audio ring holds 4 s and the input gain is at most 4x. The VAD alone opened on a quiet room's
noise a third to half of the time, each opening about 11% of a core. A change to the gate or its
margin is checked with `badge.py wake-check --settings "gate off" auto-gain` (soft and normal
"Jarvis" heard as often as with no gate, look-alikes no more) and on the badge's 30 s `wake_word:` line:
`resting` near 100% in quiet, with `vad`, `loud` and `floor` saying which half shut it, and
`dropped_samples` 0 after a `badge.py ui-install`.

### voice-14
- paths: `firmware/ear-voice/main/wake_follow.h`, `firmware/ear-voice/main/wake_word.c`, `firmware/ear-voice/main/voice.c`, `badge_scripts/lib/shell.lua`, `abi/kernel.toml`, `server/jarvis/turn.py`
- tests: `firmware/ear-voice/tests/host/test_wake_follow.c`, `tests/test_wake_word.py`, `tests/test_turn_ack.py`

Only a reply the model tagged `[listen]` (a spoken one while replies are spoken), a badge_ask question,
or a silent `[wait]` (voice-19) opens the 5 s follow-up window, never in a program's turn and never with
the tag spoken; only lasting speech in it starts a turn, and a silent test closes its window. Check with `badge.py wake-check --follow-up` over room noise,
not white noise: words start turns; quiet, a short noise and words after the window do not.

### voice-15
- paths: `server/jarvis/turn.py`, `server/jarvis/tools.py`, `server/jarvis/standing.py`, `server/jarvis/memory.py`, `scripts/turn_eval.py`
- tests: `tests/test_turn_eval.py`

A change to the system prompt or to what a tool tells the model is judged on the real model with
`scripts/turn_eval.py --yes` (billed: only with the user's OK), before and after, comparing passes and
tokens; a decision newly given to the model gets a case, and its judge a right and a wrong move in
`tests/test_turn_eval.py`. A run of every case writes `scripts/turn_eval_record.json`: commit it with
the change it measures (the suite says when it is stale), and a case that passes only some of
`--repeat` runs is inconsistent, not passing.

### voice-16
- paths: `server/jarvis/turn.py`, `badge_scripts/lib/shell.lua`
- tests: `tests/test_turn_ack.py`, `tests/test_abi.py`

A reply's mood tag (`[happy]` ...: the spec's moods but neutral and thinking) is never spoken, reaches
the shell (`shell_msg {mood}`) before the reply's first words, shows only while Jarvis speaks and
5 s after, and a new turn's phase clears it; check on the badge that Home's face changes with it.

### voice-17
- paths: `server/jarvis/standing.py`, `server/jarvis/turn.py`
- tests: `tests/test_memory_events.py`, `tests/test_turn_eval.py`

A check-in Jarvis sets itself (standing_add own) is set only in a turn the wearer started, happens
once (in_minutes or at), is one of at most OWN_MOST pending, shows as Jarvis's own in standing_list
and the status note, and runs with OWN_PREFIX, never as if the user had asked for it.

### voice-18
- paths: `server/jarvis/turn.py`, `server/jarvis/tools.py`, `server/jarvis/standing.py`, `server/jarvis/memory.py`
- tests: `tests/test_turn_eval.py`

The system prompt holds judgment (how to answer, what to do unasked and its trigger); what a tool does
and when to use it lives in that tool's description, not repeated in the prompt. A rule moved between
them, or a trigger reworded, is judged with `turn_eval.py --repeat 3` on its cases and their neighbours
(a looser trigger fires where it should not), never on one run.

### voice-19
- paths: `server/jarvis/turn.py`, `server/jarvis/gateway.py`, `server/jarvis/waiting.py`, `firmware/ear-voice/main/wake_word.c`, `firmware/ear-voice/main/wake_turn.h`, `firmware/ear-voice/main/wake_go_on.h`, `firmware/ear-voice/main/voice.c`
- tests: `tests/test_initiative.py`, `tests/test_turn_eval.py`, `firmware/ear-voice/tests/host/test_wake_go_on.c`, `firmware/ear-voice/tests/host/test_wake_turn.c`

A `[wait]` (the wearer's words broke off) counts only in a wearer's turn with no words and no tool call:
it is never spoken, kept in the history or the dialogue checkpoint, opens the badge's follow-up window
though nothing was said (voice.c), and the next words within waiting.KEEP_S join it (the model and the
caption see the whole). Words that go on while Jarvis still decides (wake_go_on.h: begun within 2.5 s
of a hands-free pause) cut that turn and join it too, its transcript or, cut while transcribing, its
audio; only a start that soon after the pause joins (waiting.GO_ON_S), and a cancel, a turn that already spoke
or started a tool, joins nothing. Words that wait are never dropped: a cough or a tiny recording after
them answers them alone. Judge it on the real model with the
unfinished cases and short complete requests beside them, and on the badge by speaking with a pause.

### voice-20
- paths: `server/jarvis/backends.py`
- tests: `tests/test_backends.py`

Each call to a service a turn waits on has a connect limit of seconds and a limit on silence, not only a
total: the wearer hears of an unreachable service within about 15 s. It is asked again only when it was
never reached; a request it may have taken is never sent twice.

### voice-21
- paths: `server/jarvis/turn.py`, `server/jarvis/grants.py`, `badge_scripts/lib/shell.lua`
- tests: `tests/test_initiative.py`, `tests/test_making.py`

The badge shows as heard only words someone said (`grants.Kind.heard`: the wearer's, an app's tell()):
the text of a turn Jarvis starts itself (a due instruction, a crash, a result) is an instruction to the
model and never reaches the screen.

## gen: generated apps, the writer and its prompts

### gen-1
- paths: `server/jarvis/scripts/prompts.py`, `server/jarvis/scripts/writer.py`, `badge_scripts/lib/ui.lua`, `badge_scripts/README.md`
- tests: `tests/test_script_sync.py`, `tests/test_app_corpus.py`

Update `server/jarvis/scripts/prompts.py`, examples and documentation together with public library
changes: `tests/test_script_sync.py` holds the guide to ui.lua's builders and
`tests/test_app_corpus.py` runs every example under the check.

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

Name the app's on-screen language explicitly in the prompt, and ask the writer for complete,
polished apps.

### gen-6
- paths: `server/jarvis/scripts/prompts.py`, `badge_scripts/lib/ui.lua`, `badge_scripts/lib/layout.lua`

Generated screens are pages of rows, groups of shapes and canvases, never coordinates added up for a
whole screen. Extend `ui` when a screen it cannot express keeps coming up.

### gen-7
- paths: `server/jarvis/scripts/**`, `server/jarvis/check.py`, `badge_scripts/lib/motion.lua`
- tests: `tests/test_app_corpus.py`

Run the selected motion prompt example under `check_app` and in the simulator with a tap and a
moving object. Repeat the spoken request after deployment and check the install's check result.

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

Test the unchanged spoken request again through deployed Jarvis, not a hand-edited replacement app.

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
action on the actual saved source. Check that its visible values (such as a running timer's digits)
are readable, not only its buttons.

### gen-14
- paths: `server/jarvis/scripts/**`, `badge_scripts/lib/*.lua`, `firmware/ear-voice/main/lua_runtime.c`

A local-app ownership rejection is not a code error: check it before generation and installation,
and never regenerate or roll back over it.

### gen-15
- paths: `badge_scripts/lib/ui.lua`, `server/jarvis/scripts/prompts.py`
- tests: `tests/test_writer_api.py`

The writer's reference to the ui library lives once, as `--@ row` / `--@ shape` lines above each
builder in `ui.lua`; change a builder and its line together, never a copy in `prompts.py`.

### gen-17
- paths: `server/jarvis/scripts/writer.py`, `server/jarvis/turn.py`
- tests: `tests/test_script_sync.py`

A failed result says what happens next: once the writer's budget is spent, what Jarvis hears tells the
model that nothing more happens by itself and not to promise another try. Read the reply of the turn
that told the wearer in `logs/turns.jsonl`.

### gen-18
- paths: `server/jarvis/tools.py`
- tests: `tests/test_data_apps.py`

A tool's instructions to the model say whose words they are for, so wording meant for a description
never reaches the app's screen, and words the wearer reads on an app are the model's, in their language
(a deck's buttons), never a table of phrases in code.

### gen-19
- paths: `server/jarvis/scripts/prompts.py`, `server/jarvis/scripts/writer.py`, `badge_scripts/lib/motion.lua`
- tests: `tests/test_script_sync.py`, `tests/test_writer_tape.py`

A library's guide for the writer is the library's own header, units included, and what the text
alone shows is wrong (a 'drag' handled without drag = true) is the lint's to catch. The writer's
examples pass the lint and the check, and the seed tape keeps an updated copy of each.

### gen-20
- paths: `server/jarvis/scripts/prompts.py`, `firmware/common/badge_script/badge_script.c`, `firmware/ear-voice/main/lua_runtime.c`
- tests: `firmware/common/badge_script/tests/test_badge_script.c`

Give an app the truth it would otherwise make up: `brightness()` returns the level the app is shown
at (its own while it holds one, else the wearer's).

### gen-21
- paths: `badge_scripts/lib/appkit.lua`, `badge_scripts/README.md`, `server/jarvis/scripts/prompts.py`

Document an answer's shape where the writer and app authors read it (README, the permission prompt),
and make a failure look like one: an HTTP 404 or 500 from `fx.fetch` is `ok = false`, `error = 'HTTP
404'`, with the body in `value`.

### gen-22
- paths: `scripts/writer_replay.py`, `tests/writer_tape/accepted.jsonl`

A recorded answer the platform now refuses on purpose is named in `tests/writer_tape/accepted.jsonl`
by its code's fingerprint, the rule and why, and counts as refused, not REGRESSED. Never put a
request's words there: the local tape holds the wearer's.

### gen-23
- paths: `server/jarvis/scripts/repair.py`, `server/jarvis/scripts/install.py`
- tests: `tests/test_repair.py`

When an app Jarvis wrote crashes, Jarvis hears of it once per revision, never during a turn or
another question, in a turn of its own (origin "event") with the error quoted as data: it decides
whether and how to offer a fix, and its edit reaches the revision that crashed after the app was
left. An event's turn offers only the tools whose spec says events and never hears the user's facts.

### gen-24
- paths: `server/jarvis/scripts/writer.py`, `server/jarvis/scripts/widgets.py`, `badge_scripts/lib/widgets.lua`, `server/jarvis/vault.py`
- tests: `tests/test_script_sync.py`, `tests/test_vault.py`

Words Jarvis puts on the badge are the model's, in the wearer's language: the caption badge_program and
app_restore are given, what the writer says it is doing on each further try (the line before its code,
never shown once the writer is done), and a question's screen words (badge_ask words), never a table of
phrases or a language guessed from the text.

### gen-25
- paths: `server/jarvis/scripts/opening.py`, `server/jarvis/scripts/install.py`, `server/jarvis/tools.py`, `firmware/ear-voice/main/app_host.c`, `firmware/ear-voice/main/app_catalog.c`, `firmware/ear-voice/main/jarvis/jv_client.c`
- tests: `tests/test_app_open.py`

`app_open` opens any Kept app by name through `tiles` (Jarvis, USB and Inbox apps; `catalog` stays
Jarvis-only), never an Inbox or Trash app, and returns the names when none or several match. Test
with `POST /api/tool/app_open` from Home and from another app.

### gen-26
- paths: `badge_scripts/lib/check.lua`, `badge_scripts/lib/ui.lua`, `server/jarvis/scripts/prompts.py`
- tests: `tests/test_app_corpus.py`, `tests/apps/long_texts.lua`

A refusal names every flaw of its kind the writer can fix at once: texts cut short are gathered over
the whole run and named together within the room a refusal has (check.lua `ROOM`), and the guide gives each text
row's budget in letters and Chinese characters. Gather any rule that can fire many times in one app
the same way.

### gen-27
- paths: `server/jarvis/usage.py`, `server/jarvis/vault.py`, `server/jarvis/scripts/install.py`, `server/jarvis/tools.py`
- tests: `tests/test_usage.py`

Each app the badge opens (a tile tap, app_open, the app at boot) is recorded once from the badge's
activity and its status reply, in either order, with time on screen capped at 3 h, and an app's
versions count together by id; `apps_list` (`POST /api/tool/apps_list`, no model) answers from it. Test on
the badge: open apps by name, go Home, read `/api/tool/apps_list`.

### gen-28
- paths: `server/jarvis/scripts/opening.py`, `server/jarvis/tools.py`, `firmware/ear-voice/main/app_host.c`, `firmware/ear-voice/main/app_catalog.c`, `firmware/ear-voice/main/app_state.c`, `firmware/ear-voice/main/jarvis/jv_client.c`
- tests: `tests/test_app_open.py`

`app_remove` (`trash@<id>`) runs only when the wearer asked or agreed, never on an open app;
`app_data` (`data@<id>`) reads an app only after the wearer agreed in a later turn
(`grants.allow_read`), and both run only in the wearer's turns. Test with `POST /api/app-data` and
`/api/tool/app_remove` on an app that saves.

### gen-29
- paths: `server/jarvis/scripts/screens/*.py`, `server/jarvis/scripts/dataapps.py`, `badge_scripts/lib/screen.lua`
- tests: `tests/test_data_apps.py`, `tests/screen_lib.lua`

A data app is data the model writes, never code: Jarvis checks every field and expression as
screen.lua reads them (the test runs both on the same expressions), and the badge's check taps every
control of each example. A change is the whole app again, keeping its id, title and store, and its
data reads back only while its code is unchanged. Try one on the badge with `POST
/api/tool/badge_app`: create it, tap it, change it, and read its store with `/api/app-data`.

### gen-30
- paths: `server/jarvis/tools.py`, `server/jarvis/grants.py`, `server/jarvis/turn.py`
- tests: `tests/test_grants.py`, `tests/test_memory_events.py`

Each tool is one entry in `tools.SPECS`: what the model reads, who may use it (`who`), whether its own
words suffice (`fast`) and what it runs (`run`); grants and turns read these, never a list of names
kept elsewhere. Any tool runs without a model through `POST /api/tool/<name>`.

### gen-31
- paths: `server/jarvis/**`
- tests: `tests/test_grants.py`, `tests/test_repair.py`, `tests/test_script_sync.py`

Jarvis decides; code only guards. What the wearer means (a yes, their language, whether to offer
something, the words to say, which app "the medicine one" is) is the model's judgement, given as a
tool's field or made in a turn, never a pattern or a score matched on their words or a question written
in code (code acts on an exact name, or returns the choices); code holds the judgement to what must be
true (Jarvis asked first, the answer came in a later turn the wearer started, an event's turn has only
its tools).

### gen-32
- paths: `server/jarvis/scripts/runtime.py`, `server/jarvis/scripts/dataapps.py`, `badge_scripts/lib/screen.lua`
- tests: `tests/test_data_apps.py`

A data app's one command, change (screen.lua's, run by badge_app do), is Jarvis's own: it needs no
grant, and only a data app (screens.definition_of finds its definition) offering exactly that name gets
past the commands permission (runtime._own_change). It never becomes a tool the model sees
(command_schemas still asks for the grant), Jarvis checks every action against the app first
(screens.voice_ops), and the values it returns reach the model only when the wearer lets Jarvis read
that app. An exception wider than that one name lets any app hand the model tools unasked.

### gen-33
- paths: `server/jarvis/home.py`, `server/jarvis/scripts/install.py`, `badge_scripts/lib/shell.lua`, `badge_scripts/lib/gestures.lua`
- tests: `tests/test_home.py`, `tests/shell_policy.lua`

Home's lines are the model's (badge_home), filled on the Mac with no model turn, and only from a data
app the wearer let Jarvis read (opening.state_by_title); a line it cannot read now is left out, never
shown stale or guessed. They are filled again only when what they read may have changed: back Home
(the kernel's "parked" activity, not a script status: it sends none on Home), the shell starting again,
the day's change. The shell keeps them in its own store, and a message carrying only them never wakes
the screen.

### gen-34
- paths: `server/jarvis/scripts/screens/*.py`, `badge_scripts/lib/screen.lua`
- tests: `tests/test_data_apps.py`, `tests/screen_lib.lua`

A log entry takes its time from Jarvis's clock answer, never from a clock the badge does not have: one
made before an answer waits and is stamped by it, counted back to when it was made (the event's now,
not the answer's arrival), and once an answer came the badge counts on from it with now(). It is kept
at once ("? text" until stamped), in time order, the newest within LOG_MOST and LOG_BYTES, which
screens.py counts into the store's budget; the wearer's words from badge_app do are never read as
{expressions}.

### gen-35
- paths: `server/jarvis/notice.py`, `server/jarvis/scripts/opening.py`, `server/jarvis/turn.py`, `server/jarvis/standing.py`
- tests: `tests/test_notice.py`

Jarvis notices on its own without a model call or a wake: once a day, while the badge is online, it
reads only the data apps the wearer let it read and works out each habit's days (screens.runs: a day
not opened is a day at its start), with no threshold of its own; they wait in the status note of the
wearer's own turns and of a moment (initiative.py, mem-4), never a program's or a standing
instruction's, and the model judges what is worth bringing up, and whether to. Reading the
apps runs in its own task (the standing loop never waits on the badge) and a failed read waits before
trying again. Noticing never wakes the screen or calls the model itself: Jarvis speaks first only at a
moment the wearer made (mem-4), and anything more (waking the screen, a daily model call) is a change
to the power design, not a tweak here.


### gen-36
- paths: `server/jarvis/grants.py`, `server/jarvis/turn.py`, `server/jarvis/standing.py`
- tests: `tests/test_initiative.py`, `tests/test_repair.py`, `tests/test_memory_events.py`

What a turn may do and show by who started it (shown, listens, hears the user, habits, changes the
standing instructions, its tools) is its `grants.KINDS` entry, the one place that says it: code reads
`grants.kind()`'s fields, never an origin's name, and a new kind of turn is one row there.

### gen-37
- paths: `server/jarvis/scripts/making.py`, `server/jarvis/scripts/writer.py`, `server/jarvis/tools.py`, `server/jarvis/turn.py`
- tests: `tests/test_making.py`, `tests/test_script_sync.py`, `tests/test_badge_client.py`

Writing an app is never a turn's work: badge_program settles where it goes and answers at once, the
writer runs as its own task (one a badge), and words spoken meanwhile neither stop it nor are talked
over by its result. Its end is told in a turn of kind `result`, which offers no tools, so a failure
cannot start the work again by itself. Check with a turn started while it writes.

### gen-38
- paths: `server/jarvis/scripts/writer.py`, `server/jarvis/config.py`
- tests: `tests/test_script_sync.py`

The writer decides its own steps (a version to try, a library to read, stopping with a reason); code
guards only what may be installed (lint, the badge's check) and what one app may cost: every model
answer counts against `[jarvis] app_answers`, and `app_seconds` ends it. A new step for the writer is a
tool or an answer form it chooses, never a fixed sequence in the loop.

### gen-40
- paths: `server/jarvis/guides.py`, `server/jarvis/tools.py`, `server/jarvis/face.py`, `server/jarvis/scripts/dataapps.py`, `scripts/turn_eval.py`
- tests: `tests/test_guides.py`, `tests/test_turn_eval.py`

Every turn carries every tool's text, so a format only one tool needs, and only when it is used, is a
guide (`guides.py`) the model reads then, never part of the tool's description: the description says
what the tool is for and names its guide. A refusal, or a read the model will write from, carries the
guide once a conversation. A tool used in most turns, or one whose answer is waited for (badge_show),
keeps its format. After moving one, run the live check: the cases that write that format must still pass.

### gen-39
- paths: `server/jarvis/inbox.py`, `server/jarvis/scripts/repair.py`, `server/jarvis/scripts/making.py`
- tests: `tests/test_making.py`, `tests/test_repair.py`

What Jarvis should hear of unasked and can wait (a background job's end, a crash) is posted to
`inbox.py`, never started as a turn where it was noticed: the inbox alone decides when the badge is
free (online, nobody talking, no turn, no question on screen), one item a turn, each dropped after its
`keep` seconds.

### gen-41
- paths: `server/jarvis/eyes.py`, `server/jarvis/inbox.py`, `server/jarvis/turn.py`, `server/jarvis/backends.py`, `server/jarvis/scripts/making.py`, `server/jarvis/scripts/dataapps.py`
- tests: `tests/test_eyes.py`, `tests/test_making.py`, `tests/test_backends.py`, `tests/test_data_apps.py`, `tests/test_badge_client.py`

Jarvis tells the wearer what an app it made shows from the badge's picture of its screen (`eyes.py`),
not from what was meant: in the turn that reports a background app, and right after the tool that
made or changed an app within a turn. The picture and the words about it go with that turn's model
calls only: the history holds text, a model that refuses pictures gets the words alone from then on,
and no picture (Home, an older badge, a slow link, a check that fails) is no failure, never an error.
Jarvis looks only at the app the turn is about (its hash), and then by the rule for an app's data: a
new app or one whose code keeps nothing, never one that reads the apps' shared memory (`fx.recall`)
or keeps data unless the wearer let Jarvis read it. Check that no kept message is a list and that
the turn's record has `eyes`.


## check: the app check

### check-1
- paths: `badge_scripts/lib/check.lua`, `badge_scripts/lib/theme.lua`, `firmware/ear-voice/tests/host/check_app.c`
- tests: `tests/test_app_corpus.py`

An app's controls are at least `ui.zones.tap` px each way and do not overlap, and its text overlaps
neither other text nor a control's edge (a mark wholly inside its control is its own). The check
enforces this on every screen an app can reach before install.

### check-2
- paths: `badge_scripts/lib/check.lua`, `server/jarvis/check.py`
- tests: `tests/test_app_corpus.py`

A rule must neither refuse a good app nor pass a bad one: after changing a rule, run the writer's
examples and the corpus under `check_app`.

### check-3
- paths: `badge_scripts/lib/check.lua`, `server/jarvis/check.py`, `server/jarvis/scripts/writer.py`

A check that passes while the screen shows nothing the request asked for is a missing rule, and an
unchanged edit goes back to the writer once. A check is done when the installed screen shows the
request, not when it rejects the bad version.

### check-4
- paths: `badge_scripts/lib/check.lua`, `firmware/ear-voice/tests/host/check_app.c`
- tests: `tests/test_app_corpus.py`

The check answers every request an app makes and fails it once, so code that runs only when a reply
arrives is tried; a crash there that reaches the badge means an event is missing from the check.

### check-5
- paths: `badge_scripts/lib/check.lua`, `firmware/ear-voice/main/lua_runtime.c`, `firmware/ear-voice/tests/host/check_app.c`

The check runs in its own sandbox before an app loads (`check_trial`), so `check_app` passing does
not prove the app fits its memory while it runs: run a heavy app in the simulator or on the badge
too.

### check-6
- paths: `badge_scripts/lib/ui.lua`, `badge_scripts/lib/check.lua`, `server/jarvis/scripts/writer.py`, `firmware/ear-voice/tests/host/check_app.c`
- tests: `tests/test_writer_tape.py`

Before changing the ui library, the writer's lint or the check, replay what the model wrote
(`.venv/bin/python scripts/writer_replay.py`): a REGRESSED answer is a right app the
platform now refuses. `check_app` and the badge share `BADGE_SCRIPT_CHECK_MEMORY` (768 KB, app plus
check) and `BADGE_SCRIPT_APP_MEMORY` (512 KB, running app).

### check-7
- paths: `badge_scripts/lib/check.lua`, `badge_scripts/lib/layout.lua`

A layout refusal names the limit the writer needs, not only the clash: the square's size, or how
tall a drawing may be on that page.

### check-8
- paths: `badge_scripts/lib/layout.lua`, `badge_scripts/lib/ui.lua`
- tests: `tests/test_app_corpus.py`

What the check passes must look right on the badge: it refuses a shape drawn outside its page-row
group, and a refusal's hint must not lead the model to a degenerate fix (such as squeezing a game
field to a strip). Replay the tape (`scripts/writer_replay.py`) after changing a refusal's wording.

### check-9
- paths: `badge_scripts/lib/check.lua`
- tests: `tests/test_app_corpus.py`

The check lets time pass (about 12 s of ticks, or 24 frames) before it judges the screen, so what
changes after startup is judged too.

### check-10
- paths: `badge_scripts/lib/check.lua`
- tests: `tests/test_app_corpus.py`

The check judges every screen the controls reach, alike on badge and Mac: after its rounds it taps
an untried control on each screen, and it feeds a swaying pose and a varying microphone level, not
the real sensors. A drawing that takes drags may ignore a press at its middle and reach into the
system's strips.

### check-11
- paths: `badge_scripts/lib/check.lua`, `server/jarvis/scripts/prompts.py`
- tests: `tests/test_app_corpus.py`

A screen showing the time (standing alone, not under a label like Started) or the battery % shows it
right a minute later: the check's clock and battery move on, only the ticks the app asks for run,
and an unchanged one is `ux-stale`.

### check-12
- paths: `badge_scripts/lib/check.lua`, `server/jarvis/scripts/samples.py`, `server/jarvis/scripts/install.py`, `firmware/ear-voice/tests/host/check_app.c`
- tests: `tests/test_app_corpus.py`

The check judges the fetched-data screen with what the URL really answered (the `samples` library;
`ux-sample` while Jarvis tries the app on). The library is removed explicitly after the try-on, so
an install from Kept never stops at `ux-sample`; samples stay small enough to load into the app's
512 KiB.

### check-13
- paths: `badge_scripts/lib/check.lua`, `server/jarvis/scripts/prompts.py`
- tests: `tests/test_app_corpus.py`

What a frame costs includes the pixels the badge repaints, not only the Lua. After changing the cost
(`PX_US`) or the writer's example game, measure a game's frame rate on the badge.

### check-14
- paths: `badge_scripts/lib/check.lua`
- tests: `tests/test_app_corpus.py`

The check runs a canvas's draw function whenever its rev changes, as the badge repaints it, through
a gfx that checks each call's arguments and paints nothing, so a crash in draw fails the check.

### check-15
- paths: `badge_scripts/lib/layout.lua`, `badge_scripts/lib/check.lua`
- tests: `tests/test_app_corpus.py`

A group that takes a page row and draws nothing (a blank where a game field or drawing should be) is
`ux-empty`.

### check-16
- paths: `firmware/common/badge_script/include/badge_script.h`, `firmware/ear-voice/main/lua_runtime.c`, `firmware/ear-voice/tests/host/check_app.c`

The check's sandbox has its own memory (`BADGE_SCRIPT_CHECK_MEMORY`, 768 KB) for the app plus the
check's code and exploration, so a large app does not fail a check it runs fine without. The badge
and check_app keep the same limit.

### check-17
- paths: `badge_scripts/lib/check.lua`, `server/jarvis/scripts/writer.py`, `server/jarvis/scripts/install.py`
- tests: `tests/test_app_corpus.py`, `tests/apps/many_flaws.lua`

A refusal tells the writer all it needs for one more try: every layout flaw of that screen together
(`flaw`, never `fail`, inside `judge`), then what the screen held, each text and control with its
place. A new layout rule gathers the same way; only what ends the run (a crash, a slow event) is told
alone. After changing the report, run the tape through it (`scripts/writer_replay.py`: no REGRESSED).

### check-18
- paths: `abi/kernel.toml`, `badge_scripts/lib/check.lua`, `firmware/common/badge_script/badge_script.c`, `firmware/ear-voice/main/lua_runtime.c`, `firmware/ear-voice/main/app_host.c`
- tests: `tests/test_app_corpus.py`

An error's text has one size from the check to Jarvis, `limits.error_text`: every buffer it passes
through is that size (never a literal), the check's `ROOM` leaves room for the kernel's prefix, and
text cut to fit a buffer or a log line is made valid UTF-8 again before it leaves the badge.

### check-19
- paths: `badge_scripts/lib/check.lua`, `badge_scripts/lib/appkit.lua`, `badge_scripts/lib/layout.lua`
- tests: `tests/test_ui_cost.py`, `tests/test_app_corpus.py`, `tests/apps/busy_frame.lua`, `tests/apps/slow_frame.lua`

What the check charges an event is what the badge runs for it: the app's update and view and the
layout, not the check's own judging or signature, and the layout costs the badge what it costs the
check. A frame's budget stays under the kernel's limit for a frame (`frame_steps`) by the margin
check.lua states, since a wearer taps more than the check does. A frame over its budget is refused
with the number of shapes it drew.

### check-20
- paths: `badge_scripts/lib/shapes.lua`, `badge_scripts/lib/check.lua`, `badge_scripts/lib/pen.lua`
- tests: `tests/test_app_corpus.py`

A refusal's advice is the change that fixes it: a label too large for the width its app gave it is
told the size that fits that width, never to shorten its text; a text that wraps past its lines is
told to shorten. Replay the tape (`scripts/writer_replay.py`) after changing a refusal's advice.

### check-21
- paths: `badge_scripts/lib/check.lua`, `server/jarvis/scripts/prompts.py`, `badge_scripts/UX.md`
- tests: `tests/test_app_corpus.py`, `tests/apps/faint_text.lua`

Text must be readable against what it stands on: the check refuses a text within `FAINT` of the
filled rect or disc under its middle, or of the app's background (`ux-contrast`), and leaves alone
what it cannot know (a text over a polygon, a canvas or a picture, a named colour). The writer's
guide says which theme colours are for text and which are backgrounds. After changing the threshold,
replay the tape and the vault (`scripts/writer_replay.py`, `--vault`) and read each new refusal.

## apps: Kept apps, versions, stores and sources

### apps-1
- paths: `firmware/ear-voice/main/app_*.c`, `firmware/ear-voice/main/kernel.c`, `firmware/common/app_data_store/**`
- tests: `firmware/ear-voice/tests/host/test_app_state.c`

Keep input and networking responsive: never run flash writes or thumbnail generation inline on those
paths. Bound queued work, acknowledge storage only after it succeeds, preserve the old data on
failure, and discard replies belonging to disconnected sessions.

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

The Lua task never waits for a store write (the storage worker writes it, at once after a switch and
at most once a second while the app keeps saving). A damaged store file is never overwritten.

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

Verify source retrieval from a cold Cloud worker, and relaunch the last Jarvis app after
reconnecting.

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

The vault keeps only versions the badge accepted, since it lists apps to restore: a refused writer
attempt is not kept, but its source is still written for the badge to ask back.

### apps-28
- paths: `server/jarvis/scripts/install.py`
- tests: `tests/test_badge_client.py`

Every install path, including the admin install (`/api/script`), keeps a version in the vault only
after a badge accepts it.

### apps-29
- paths: `server/jarvis/scripts/install.py`
- tests: `tests/test_badge_workspaces.py`

An install no badge took is not a success: `/api/script` for a badge gone offline (its workspace
stays) must not answer `ok` with `"sent": []` or record the app's revision and permissions as if it
ran.

### apps-30
- paths: `firmware/ear-voice/main/app_catalog.c`, `firmware/ear-voice/main/app_host.c`, `firmware/common/app_data_store/app_data_store.c`

Installing a Jarvis app already in Kept (its id) while it is not open updates its slot, as an edit
does. A failed save names the cause (Kept full, partition full with the KB left, or other) and the
store logs why; test an already-kept install and one on a nearly full badge.

### apps-31
- paths: `server/jarvis/scripts/screens/*.py`, `server/jarvis/scripts/dataapps.py`, `badge_scripts/lib/screen.lua`
- tests: `tests/test_data_apps.py`

Every reader of a data app's rows walks its pages too (`all_rows`, `S.all_rows`): a key, log or
checklist on a page is the app's. Each page is opened by a button (`go`) and has one going back; an app
opens on its first page. A log's `key_last` and `ago()` give the same on the Mac and the badge, and an
app with a log ticks each minute while open so how long ago moves on.

### apps-32
- paths: `firmware/ear-voice/main/app_host.c`, `firmware/ear-voice/main/lua_runtime.c`, `firmware/ear-voice/main/jarvis/jv_client.c`, `abi/kernel.toml`, `server/jarvis/scripts/install.py`
- tests: `firmware/ear-voice/tests/host/test_screen_snapshot.c`, `tests/test_badge_client.py`

A picture leaves the badge only as a running Jarvis app's own layer, on Jarvis's signed read
(`screen`): never the shell's layer (its panels show networks, settings and the keyboard), never a
local app's (USB, Inbox), and nothing while no app holds the screen. Check `GET /api/look` on local
Jarvis with a Jarvis app open, with a local app open and on Home.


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

A system UI release is taken only when its shell loads and draws a frame: test a release whose shell
fails only on its first frame.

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

Optimize per component (the Lua VM, badge_script, text.c and the heap build at -O2), never the whole
firmware at -O2 (it hangs the USB TLS link), and check a compiler-level change over USB for minutes
before it stays.

### release-9
- paths: `vercel.json`, `deploy/vercel/ignore_build.sh`, `.dockerignore`, `Dockerfile`
- tests: `tests/test_ignore_build.py`

Jarvis Cloud builds only when a container input changed since the last deployment (the paths
`.dockerignore` lets in), and builds when it cannot tell; a new container input goes into
`.dockerignore`, never around it.

### release-10
- paths: `firmware/common/badge_script/badge_script.c`, `firmware/ear-voice/main/*.c`

Put large firmware buffers in PSRAM, made on first use, not in static arrays that take the internal
RAM the voice task needs; after flashing, read the boot log for `ESP_ERR_NO_MEM`. A copy of what Jarvis
sends (a message, an event's data) is made with `jv_alloc_big`, never `malloc` or `strdup`: internal RAM
often has no single block of that size, and a copy that fails logs what it dropped.

### release-11
- paths: `firmware/ear-voice/main/usb_link.c`, `scripts/badge_usb.py`, `scripts/update_badge_ui.py`, `abi/kernel.toml`
- tests: `tests/test_usb_debug_transport.py`

What the contract allows is what the link carries: a USB transfer's frames are numbered 0 to start,
then 1 to 255 round again, so a system UI up to `limits.ui_bytes` installs (numbers that ended at 254
refused a package over 259 KB, with "check version, size and checksum"). After the UI grows, install
it on the badge with `badge.py ui-install` before anything else depends on it.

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
neural opponent, inspect the installed Lua for the forward pass and move selection, then repeat with
Jarvis unreachable.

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
destinations. Count a success only when the intended piece was selected, reached the intended square
and the opponent replied; report the numerator and denominator apart from physical-finger
observations.

## mem: Jarvis's event stream and memory

### mem-1
- paths: `server/jarvis/events.py`, `server/jarvis/memory.py`, `server/jarvis/standing.py`, `server/jarvis/turn.py`
- tests: `tests/test_memory_events.py`

Check who reads what: program-chosen words (an event's data, a non-plain event name) stay out of the
status note, apps' memory reaches the model only through `memory_recall`, marked as data, and the
user's facts never reach a program's turn or an app. Offer and refuse `memory_*` tools by the turn's
origin, not the model's judgement.

### mem-2
- paths: `server/jarvis/memory.py`, `server/jarvis/events.py`
- tests: `tests/test_memory_events.py`

A subscriber that raises never ends the badge's connection. Change the memory file only through a
temporary file and a rename, keeping the old one until the new one is written and never writing over
a file that could not be read; test an interrupted migration and a full disk.

### mem-3
- paths: `server/jarvis/standing.py`, `server/jarvis/scripts/opening.py`, `server/jarvis/scripts/screens/*.py`
- tests: `tests/test_data_apps.py`, `tests/test_standing.py`

A standing instruction watches a data app only while the wearer lets Jarvis read it (`grants.readable`,
checked when it is added and each time it is due), and the status note shows the values of the data app
on screen only then, in the wearer's own turns. Its if and its "Say:" words are worked out on the
Mac as screen.lua would (the test compares both on the same expressions), so one whose if does not
hold, or that only says words, costs no model turn.

### mem-4
- paths: `server/jarvis/initiative.py`, `server/jarvis/events.py`, `badge_scripts/lib/shell.lua`, `firmware/ear-voice/main/lua_runtime.c`, `abi/kernel.toml`
- tests: `tests/test_initiative.py`, `tests/test_badge_client.py`

Code only gates which moments reach the model (the shell's back after a hand's wake past BACK_MIN, a
shake no standing instruction waits for; an app's send() of a shell event, `shell_events` in
abi/kernel.toml, is refused by the kernel, so no app starts one): never in the quiet hours, while the wearer or Jarvis talks,
past PER_HOUR or GAP, or with initiative off. A moment's [quiet] shows nothing: no thinking face, no
caption, no history and no failure phrase; check `logs/jarvis_local.out` for "moment" lines after a day.

### mem-5
- paths: `server/jarvis/memory.py`, `server/jarvis/turn.py`, `server/jarvis/gateway.py`, `server/jarvis/__main__.py`
- tests: `tests/test_notes.py`

Nothing leaves the conversation unread: what `_trim` cuts goes to the model with its notes so far, and
it writes its notes anew (code guards only their size; a failed call keeps the old ones). The notes are
the conversation's first message, known by their words: a message never carries a field of ours to the
model's service. "Forget everything" clears them.

### mem-6
- paths: `server/jarvis/memory.py`, `server/jarvis/turn.py`, `server/jarvis/__main__.py`, `.gitignore`
- tests: `tests/test_notes.py`, `tests/test_ignore_build.py`

The conversation is kept on disk (`history.json` beside the memory file) only by the real server
(`keeps_talk`, set in `__main__.py` and for a workspace): a test or tool context never writes the
owner's files, and every file Jarvis keeps of the wearer is ignored by git.
