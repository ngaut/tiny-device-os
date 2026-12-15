# Badge journey tests

Start on Home or an idle app with panels closed. Leave the badge untouched during the run. The standard checks open and cancel dialogs, scan nearby Wi-Fi, let the screen sleep and wake it. They never intentionally submit a password, erase pairing, save an edit, launch an app or commit a deletion. A failed check stops further input and can leave a panel open for inspection.

## Run on a badge

From the repository root, use the enrolled Mac account, the flash Python environment, a USB data cable and a C compiler. Substitute your badge suffix. The runner checks the complete managed Lua UI against this checkout. Use the normal UI installer separately if the hashes differ. It never flashes or installs a test app.

```sh
PY=.venv-flash/bin/python
$PY -m scripts.badge_journeys --list
$PY -m scripts.badge_journeys --badge A1:B2
$PY -m scripts.badge_journeys --badge A1:B2 --only close remove-cancel inbox-multi trash-cancel --screens
$PY -m scripts.badge_journeys --badge A1:B2 --settings --interrupt --require-cloud --screens
$PY -m scripts.badge_journeys --badge A1:B2 --only panel-snap-back tile-drag-cancel --repeat 3
$PY -m scripts.badge_journeys --badge A1:B2 --voice --only close voice --repeat 3
$PY -m scripts.badge_journeys --badge A1:B2 --network --only internet direct-cloud
$PY -m scripts.badge_journeys --badge A1:B2 --handoff --only wifi-handoff
$PY -m scripts.badge_journeys --isolated --screens
$PY -m scripts.badge_journeys --host --only host
```

- **Standard run** goes through the process that owns the badge's USB reader (the bridge, or an owner started on demand) and takes turns with Studio and other tools. Wi-Fi and Jarvis can be offline. Add `--require-cloud` to require a working Jarvis session.
- **Settings** temporarily changes brightness, speaker volume, mute and spoken replies. The script checks restoration. If the cable is pulled or the screen changes, inspect the settings before trying again.
- **Voice** sends a synthesized wake phrase and arithmetic question through the trusted USB debugger. Both speakers stay silent. Enable spoken replies so the test can verify returned audio. Add `--acoustic` to play the fixture through the Mac speaker and listen to the badge in the room. `--gain` controls acoustic playback only. `--wake-file` supplies a recorded wake phrase. Each case makes one attempt.
- **Interruption** requires an active USB Cloud bridge. It temporarily takes over USB during a test turn and returns the port to the bridge. It includes a fresh voice test after recovery unless `--only` restricts the list.
- **Network** tests direct HTTPS separately from Jarvis over the relay. An HTTP response establishes reachability and certificate validation. It cannot prove a successful Jarvis login. No portal terms or credentials are submitted.
- **Handoff** briefly suspends the USB internet relay. It requires a healthy USB Cloud session and associated Wi-Fi. Only a signed session on the configured direct route triggers the spoken test. Recovery checks the original USB route even if the direct leg fails. Run direct HTTPS and handoff separately so a failed probe cannot skip the second check.
- **Fixture** requires the unmodified [journey app](tests/fixtures/journey.lua) freshly launched with a zero score. Use `--fixture --only fixture` to send taps and injected tilt. It leaves the score at four. The debugger checks the visible fixture and active slot. It cannot attest to the installed source.
- **Isolated** builds the native host simulator and exercises the same label, gesture and invariant checks in temporary storage. It accepts no badge, opens no USB port and uses no live service. Local peers start in Inbox on each process launch. Restart checks cover the relaunched app and UI revision. Local peer folder persistence requires the storage tests.
- **Owner** requires closing the bridge and other serial tools first. Run `--owner --only owner`, then restart the bridge. It tests the running firmware. Hardware download and recovery paths remain enabled.
- **Motion and app recipes** can change a running app's state. Use them only on an app you want to exercise. Never run a recipe from an untrusted source.

## Reading a run

A new private directory under `output/journeys` holds `report.json`. Use `--out PATH` for a new directory of your choice. Each completed case records elapsed time, observations, gestures, measurements and PASS, FAIL or SKIP. The report lists cases that never ran and records the firmware and UI hashes. `preserved` means the final catalog metadata, active slot, saved network list and input counters passed their checks. It does not attest to every byte of private app data. The host suite has its own log.

Use `--repeat 1` through `--repeat 10` with standard, voice, HTTPS or isolated cases. The summary distinguishes attempted, passed, skipped and unattempted cases. Success rate is passes divided by attempts, with no value when none ran. A failure stops the sequence. Voice records wake and playback counts plus timing when logged. Fixture tap timings include debugger overhead. Close verifies one release followed by a closed panel at four positions per run.

A failed run exits 1. A run with no passes or a skipped explicitly selected case exits 2. Otherwise it exits 0. An unavailable fixture in a standard run is marked SKIP. Do not count SKIP or an unselected case as coverage. The runner waits for expected pixels or telemetry and never retries a lost tap or a voice command.

Screenshots are opt-in. They may contain network names, app content or other private details. Review them and any host logs before sharing. The runner compares RGB565 pixels against the native font renderer and shared palette. It stops on missing or ambiguous labels. The gesture path still depends on stable screen ownership, so do not operate the badge concurrently.

## Executable inventory

Each ID works with `--only`. Select the associated option for nonstandard cases. The registry and this table are checked by the test suite.

| ID | Option | What the script checks |
|---|---|---|
| `health` | standard | Check firmware, UI hashes, app storage, private USB, memory, battery, uptime and a decodable frame. |
| `connectivity` | standard | Separate Wi-Fi association, IP and signal from authenticated Jarvis transport. |
| `internet` | `--network` | Require HTTP 204 from Cloudflare’s connectivity check over badge Wi-Fi. A failure can be specific to this endpoint. |
| `direct-cloud` | `--network` | Probe HTTPS on the configured Cloud host over badge Wi-Fi, without USB routing. |
| `edges` | standard | Top and bottom taps, short pulls and a long edge press never open panels or start voice. A full-screen touch app may receive the taps (a board edge row); short pulls cancel its press. |
| `panels` | standard | Swipe each panel open and closed with the same app still active. |
| `close` | standard | Release once with drift at the left, middle and right of Kept Close or Resume. |
| `imu` | standard | Verify fresh physical IMU samples while the screen is awake. |
| `connection-page` | standard | Open diagnosis and hold Back across a live status refresh. |
| `help` | standard | Read key, power and swipe instructions, then return through Settings. |
| `sound` | standard | Visit Sound from both shortcuts and check the displayed voice preference. |
| `pairing-cancel` | standard | Inspect the pairing reset warning, cancel and leave the key alone. |
| `nearby` | standard | Open the nearby Wi-Fi list, wait for scanning to settle and leave without joining. |
| `wifi-manage` | standard | Visit Saved through Nearby. Review an inactive network and cancel when several are saved. Verify the single-network card or empty state otherwise. Never confirm deletion. |
| `saved-wifi` | standard | Review saved networks and the forget warning, cancel and preserve the list. |
| `folders` | standard | Reach Apps through Settings and check all three tabs and any empty states. |
| `password-cancel` | standard | Type one dummy character, verify masking, reveal only that character and discard. |
| `previews` | standard | Check that Kept tile pixels survive a redraw and reopening the grid. |
| `kept-edit-cancel` | standard | Select a Kept tile with Edit, open the removal confirmation, cancel and return to the same app. |
| `remove-cancel` | standard | Hold a kept tile, open Remove and cancel with the app untouched. |
| `app-info` | standard | Open a kept app's information and full preview, then return without running it. |
| `rename-cancel` | standard | Edit an app name with the shared keyboard, delete and cancel without saving. |
| `inbox-multi` | standard | Select two Inbox apps, cancel batch Remove, clear the selection and close. |
| `trash-cancel` | standard | Inspect Restore and To Inbox, clear selection and cancel Empty Trash. |
| `panel-snap-back` | standard | Release a short closing swipe in each panel. Check the panel settles open and accepts one Close or Resume tap. |
| `tile-drag-cancel` | standard | Drag from one Inbox tile to its neighbor and back, with a deliberate tap after each drag. Verify the selection never moves to the wrong tile. Requires two Inbox apps. |
| `folder-selection` | standard | Keep Inbox and Trash selections separate, clear just one, close the manager and check selections reset. Requires two Inbox apps and one Trash app. |
| `details-swipe` | standard | Swipe between two kept apps and back. Compare the slot and fingerprint row in App info without saving the names in the report. |
| `rename-dismiss` | standard | Type uppercase and numeric characters, dismiss by swiping up, and verify the original name and lowercase keyboard on reopening. |
| `volume-step` | `--settings` | Change volume by ten percentage points and restore it. Verify both Sound and Quick controls. Skip a muted speaker to preserve its remembered level. |
| `brightness` | `--settings` | Switch brightness presets and restore the starting level. |
| `replies` | `--settings` | Toggle spoken replies and restore the initial preference. |
| `mute` | `--settings` | Mute then restore a non-muted speaker and compare the displayed volume. |
| `standby` | standard | Wait for automatic screen-off, check IMU sleep and wake by edge tap. |
| `interruption` | `--interrupt` | Break USB Cloud during Thinking, verify Link lost and Ask again, then time recovery. |
| `voice` | `--voice` | Wake from standby and verify transcription, reply audio and return to idle. |
| `tilt` | `--motion` | Inject a brief tilt into a running motion app and verify real input resumes. |
| `app-recipe` | `--recipe` | Run a reviewed JSON sequence on one active Lua app and check each region's pixels. |
| `owner` | `--owner` | With the bridge stopped, check unauthorized commands, certificates, replay and reconnect. |
| `fixture-preview` | `--fixture` | Launch the [two-color fixture](tests/fixtures/preview_swatch.lua) from Kept, then match both colors in its live screen and its tile on two openings. |
| `fixture` | `--fixture` | Verify exact scores and one tap per release, timer continuity under both panels, both tilt directions and override expiry. |
| `finger-picker` | `--isolated` | Replay imperfect landings on an app of close stops. Verify the chosen ID, the choice a press between two stops asks for, one tap after a slow cell-edge press, and zero taps after dragging away and back. |
| `lifecycle` | `--isolated` | Batch Keep, rename, switch, run the fixture, update asleep, stop and remove, restore, relaunch, empty Trash and check deletion after reboot. |
| `popup` | `--isolated` | Answer single and multiple choices, cancel and disconnect over an active app. Verify the app keeps its state. Server delivery and acknowledgement ordering are checked separately in `test_clarification.py`. |
| `batch-pages` | `--isolated` | Select Inbox entries 1 and 7 across pages. Cancel once, confirm Remove, then use To Inbox. Check every folder and all eight source files. |
| `tile-offline` | `--isolated` | Cancel removal of the running app, resume by tapping its tile, switch to another app and start a fresh session while offline. Verify taps and state after reconnection. |
| `invalid-name` | `--isolated` | Submit an empty name, correct it in the same editor, reopen to check it and verify the running app retained its score. |
| `widget-readability` | `--isolated` | Match native pixels for screens: Chinese text with a line break, a ten-digit value, a progress value, an hour-long countdown and a list with a note. |
| `popup-replaced` | `--isolated` | Deliver the next question between press and release on the same choice. Require a fresh tap before Answer sent and ensure no tap reached the app. |
| `update-recovery` | `--isolated` | Try a busy panel, truncated package, failing shell and failed storage write. Verify rollback, live app input and a successful update. |
| `wifi-handoff` | `--handoff` | Authenticate directly over Wi-Fi, complete speech, then return to USB Cloud. |
| `host` | `--host` | Run the isolated firmware, Lua, Mac, Cloud and Studio regression suites. |

## Test an interactive Lua app

Inspect the current screen and slot with the [USB debugger](USB_DEBUG.md). Save a reviewed JSON recipe under the ignored `output/` directory. Select a static region that shows the actual result, such as a score or a destination square. Keep clocks, the status ring and animations outside it. A toggling button can use this structure, with the slot, button centre and indicator bounds adjusted for the app.

```json
{
  "slot": 7,
  "steps": [
    {"gesture": [180, 236, 180, 236, 90], "region": [130, 110, 100, 36], "result": "changed"},
    {"gesture": [180, 236, 180, 236, 90], "region": [130, 110, 100, 36], "result": "initial"}
  ]
}
```

```sh
.venv-flash/bin/python -m scripts.badge_journeys --badge A1:B2 --recipe output/app.json --only app-recipe --screens
.venv-flash/bin/python -m scripts.badge_journeys --badge A1:B2 --motion --only tilt
```

Gesture fields are start x/y, end x/y and duration in milliseconds. Region fields are left, top, width and height. Coordinates use the full display. Add 60 to each axis for a Lua app drawn on the central 240-pixel square. Change the endpoint to drag or increase the duration to hold. Every region must be stable before its gesture. For a change or a return to the initial image, the runner waits up to four seconds after the first result capture and checks the requested digest when supplied. It sends the gesture once. `changed` and `same` compare with the previous frame. `initial` compares with the frame at the beginning of the recipe. An optional `sha256` on a step checks its exact final region against a reviewed reference. Use 64 lowercase hex digits over the cropped, row-major RGB565 big-endian bytes. The report records the observed digests. A different pixel alone does not prove the right game rule fired. Pair the relevant pixels with a rule-level host test.

The runner validates the entire sequence before sending it. It restricts gestures to the app square, pins the active slot and allows app tap counts to increase. Slot numbers can be reused. Confirm the app before starting. App actions can themselves write data or invoke services. There is no automatic undo.

## Journeys exercised in isolation

Use `--host --only host` or `bash tests/run_all.sh`. The suite uses disposable storage and simulated inputs or services. These checks supplement the physical badge run. The file names below are under `tests/` unless indicated.

| User journey | Checks and test entry points |
|---|---|
| Install, upgrade, boot and recover | Flash planning, partition and checksum safeguards, package integrity, failed install and recovery in `test_badge_tool.py`, `test_badge_ui_update.py`, `test_release_inputs.py` |
| Switch games while a timed action is pending | `NativeJourneys.test_switching_apps_discards_the_old_pending_timer` in `test_native_journeys.py` arms a timer, switches through Kept, and verifies the new app still receives its own timer and taps after the old deadline. |
| Trust a Mac, connect, disconnect, reconnect | Certificate and USB framing checks, dropped replies, busy readers, slow debugger, reconnect and Cloud traffic in `test_usb_secure.py`, `test_usb_debug_transport.py`, `test_usb_bridge.py`, `test_tls_usb.py` |
| Open Studio in a browser | Temporary approval, telemetry privacy, signed reconnection, badge changes, revocation and stale gestures in `test_badge_studio.py` and `test_studio_trust.py`. On a Mac with Chrome, run `.venv-flash/bin/python -m tests.studio_browser_smoke` for a real page reload and simulated USB interruption in a disposable profile. |
| One click, double click, triple click, hold, bounce | Sleep/wake, Home, shutdown and talk arbitration in `test_physical_key.py` and the Lua shell tests |
| Install UI during sleep and restore brightness | Wake by key, touch and voice, preserve the sleeping app across replay and background link events in `test_ui_sleep.py` |
| Drag a panel partway, reverse, flick or dismiss | Motion tracking, live app drawing, suppressed stray taps, quick repeated taps, redraw and release drift in `test_badge_navigation.py`, `test_ui_performance.py` and the Lua shell tests |
| See an error or voice ring without losing the app | Palette, blending, frame budget, preview preservation and interrupted question or turn in `test_halo_mask.py`, `test_app_preview_pixels.py` and the Lua shell tests |
| Discover, join, rejoin or forget Wi-Fi | Missing networks, retry timing, IP wait, unchanged current network, secured keypad, reordered rows, phone setup and close in `test_badge_client.py`, `test_badge_navigation.py`, Lua shell tests and `firmware/ear-voice/tests/host/test_wifi_retry.c` |
| Register, reconnect, revoke or reject a peer | Offline approval, cross-worker revocation, retired credentials and signed handshakes in `test_device_approval.py`, `test_badge_client.py` and `test_cloud.py` |
| Ask an ordinary question or interrupt a reply | Wake detection boundaries, end of speech, slow microphone uplink, session cancellation and audio sequencing in `test_wake_word.py`, `test_voice_uplink.py`, `test_turn_ack.py` and `test_e2e.py` |
| Ask for an app, answer or cancel a question | Spoken acknowledgement before popup or generation, choice forwarded, cancellation, timeouts and retries in `test_turn_ack.py`, `test_clarification.py`, `test_badge_client.py` and the Lua shell tests |
| Generate invalid Lua or fail to save | Lint, syntax, startup, first drawing, early timer, prior app retention and explicit reset in `test_script_sync.py`, `test_badge_client.py` and `test_library_transport.py` |
| Reconnect to a server with missing files | Preserve writable app and UI, parked or local sessions, unreadable sources, interrupted transfers and stale replies in `test_script_sync.py`, `test_library_transport.py` and `test_badge_navigation.py` |
| Import and organize many apps | Previews, paging, multi-select across pages, Keep, rename, More, Move to Inbox, selection retention and batch retry in the Lua shell and storage tests |
| Run, switch, pause and resume apps | Kept, local sessions, Home, paused startup, missing dependency, Retry and restart in `test_badge_navigation.py`, `test_badge_client.py` and Lua shell tests |
| Remove a running app, restore or empty Trash | Confirmation before stopping, preserve source, restore, permanent deletion, slot reuse and crash-safe files in `test_badge_navigation.py`, Lua shell and storage tests |
| Use prompts, permissions and standing instructions | Voice commands, grants and revocation, app isolation, denied startup calls, memory, triggers and widget timers in `test_badge_client.py`, `test_grants.py`, `test_standing.py`, `test_script_sync.py` |
| Play a tilt game, draw text or move chess pieces | Prompt examples, centering and movement, Chinese glyphs, legal move, capture, undo and illegal move in `test_text.py`, `test_chess_app.py`, `test_badge_navigation.py` and native motion tests |
| Work under load or poor connectivity | Delayed display, frame cadence, preview reuse, network writes, TLS, storage worker and Lua budgets in `test_ws_send.py`, `test_ui_performance.py`, `test_library_transport.py` and host runtime tests |

The Lua shell tests are in `firmware/common/badge_script/tests/test_badge_script.c`. The native app storage, display, input and motion tests are in `firmware/ear-voice/tests/host/`. Review the host log for individual results.

## Hardware and service checks that still need a person or a dedicated fixture

| Journey | What remains to verify |
|---|---|
| Power off and restart | Press the physical button three times, verify a touch cannot wake the powered-off badge, then wake with the switch. Repeat after a UI update. USB has no physical key injection. |
| Physical touch and drag | Try wet or dry fingers, rim taps, very short taps, a paused drag and a reversal. Compare touch IRQ, LCD and input counters with the scripted result. |
| Acoustic reliability and response quality | Try different speakers, accents, distances and room noise. Listen for correct words, interruption and volume. Test false wakes over time. |
| Wi-Fi roaming, captive portal and direct Jarvis | Use real access points, weak coverage and a USB unplug. Check association, portal, TLS, Jarvis authentication and recovery separately. A portal requires the wearer's consent. |
| Charging and standby battery use | Measure current with USB removed and while charging, with the screen and wake detection in each supported state. Battery percentage alone cannot establish drain. |
| IMU alignment and gameplay | Physically rotate and shake the badge. Check axis sign, drift, latency and gameplay against the live sensor. |
| Production generation and popup | Use a disposable app slot or badge. Check a real model's question, spoken acknowledgement, choices, resulting Lua and state changes. Use a reviewed app recipe after generation. |
| Factory installation, key loss and storage failures | Use a spare badge for recovery, launcher replacement, re-enrollment, full storage, power loss, actual deletion and rollback. The default runner never commits these changes. |
| Browser and multi-device UX | Inspect a real Studio session, switch badges, revoke access, reload and test browser navigation. Backend policy tests alone do not establish the browser experience. |

## Adding a journey

Register a small case in `scripts/journeys/`. Start and finish with panels closed, match rendered controls, send one action, then verify its effect. Use SKIP for missing fixtures. Put changes with side effects behind a separate option. Add the case to the inventory and run `tests.test_badge_journeys` plus the hardware case. Keep dangerous actions in disposable host tests.


### Edit a Kept app while another app runs

Run `.venv/bin/python -m unittest tests.test_staged_edits` after the native host build. The test uses temporary badge storage, authenticated loopback workers and a deterministic app generator. It checks source recovery on a fresh worker, switching apps during generation, a pending update across restart, rendered Apply and Discard controls, the resulting screen pixels, named edits and refusal of ambiguous or stale targets.

App recipes accept a `trace` in place of a `gesture`. Each sample is `[elapsed_ms,x,y]` in full-screen pixels. Every sample must stay inside the active app (60–299 on both axes), and the contact must finish within 2.5 seconds. The report records the path that was sent. Use `finger-picker` for a repeatable native simulator example.
