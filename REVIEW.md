# Review checklist

Use the [journey inventory](JOURNEYS.md) to choose repeatable USB tests.
Report skipped and untested workflows. A gesture acknowledgement alone
does not establish that a button, saved setting or app state changed.

Test USB enrollment on the hardware with no certificate, an unrelated key,
plaintext commands and an encrypted replay. Verify rapid reconnection, a
trusted capture and input, interrupted maintenance and Cloud relay recovery.
Check Wi-Fi association and direct Cloud reachability separately. Keep the
generic image free of credentials. Report open hardware recovery paths.
Check that a resting badge and a background admin tab leave Jarvis Cloud
idle: any open connection or periodic poll keeps the Vercel instance running
and uses up the free tier.

Run the selected motion prompt example with the native display library. Check
label, rectangle and circle arguments together with a tap and a moving object.
Repeat the spoken request after deployment and check startup and frame errors.
Fail generation before sending and during startup, the first frame and an
early timer. Check the badge's saved app with a missing or stale server copy.
Test a signed empty update separately from an explicit reset. Interrupt a
voice turn and a question, reconnect, and check the next turn for stale text.
Keep the debugger polling through a bridge reconnect. Check that it never
opens a second serial reader and that a returning trusted route interrupts
Wi-Fi backoff. Reject a failed app's startup calls and check permissions
when switching between apps with different grants.

These checks come from mistakes in this project: treating missed taps as a button-size problem, leaving alternate UI paths in place, blocking the network with storage work, and describing local changes as though the badge or Cloud already had them.

Before changing code, trace the failing operation and identify which firmware, UI package and server version are actually running. Apply the checks relevant to the change.

1. **Find the cause before changing the appearance.** Trace touch down, capture, movement, release, action dispatch and completion. Distinguish a missing sensor event from a cancelled press or failed operation. A larger-looking button is not evidence that the fault is fixed.

2. **Use the shared UI components.** `badge_scripts/lib/display.lua` owns controls, colors, hit targets and refresh handling. `chrome.lua` adds badge-specific elements, `captions.lua` the shell's text over Home and apps, and Jarvis's widgets lay out with `d.stack` as apps do. There is one way to build a screen: no compatibility layers or old widget paths (the badge, its UI and Jarvis ship together). Keep `display.lua` lean: every app carries it in its 256 KiB of Lua memory, so a helper only some apps use loads on first use (`picker`, `halo`, `stack`, and the layout rules in `layout.lua`, loaded only while Jarvis tries an app on); shell-only helpers (`back`, `footer`, `header`, `ring`) live in `chrome.lua`. Folding `d.stack` into it once left the xiangqi board out of memory on a lift (`on finger: not enough memory`), seen only in the recorded-touch replays. When moving code within a library, a function that names a local declared further down reads a global instead, silently (a moved `C.circle` once skipped every ring check): run the host test under a strict `_G` that reports undefined global reads. Audit every affected screen, including dialogs, keyboards and configuration pages. Include text actions, tabs, arrows and rows; check narrow footer labels on paginated screens. Do not copy a second button or hit-test implementation.

3. **Keep a press attached to what the user saw.** The touch target must cover the visible button. Capture its identity on down; preserve its pixels and hit map through status refreshes and reordered lists. Release may tolerate small drift, but must not activate a neighbour, a disabled control or a newly opened confirmation. A fingertip covers about 60px of the screen: an app's labelled controls are at least `d.zones.tap` px each way and do not overlap, and its text overlaps neither other text nor a control (a mark wholly inside a control is its own). `display.lua` enforces this for every app while Jarvis tries it on (before its first tap, and for 10 s); later it logs `display: ...` once and keeps drawing, because an error in a running app leaves a half-drawn screen on every tap. Keep new controls and helpers inside it. A prompt or library change for generated apps is checked with `scripts/app_lab.py` (billed model calls, no badge or Vercel): compare its sheet before and after, and look at the screens, not only the pass count. Name the app's on-screen language explicitly; left alone the writer picked Spanish for English requests. Ask the writer for complete, polished apps: "Keep it short" and "Choose the simplest screen" gave 1–2 KB sketches (an animation as two faces in a box); a quality bar, full-screen animation guidance and a rich example gave full scenes in fewer tries (2026-12-10). Generated screens are laid out by rows (`d.stack`), not by coordinates: when the writer added up pixels itself, about half its tries failed on arithmetic (lists taller than the space, text on buttons, 38 px controls). Extend `d.stack` when a screen it cannot express keeps coming up, rather than teaching the prompt more arithmetic; keep the rows of a screen the same across its states so it does not jump.

4. **Keep input and networking responsive.** Do not run flash writes or thumbnail generation inline on those paths. Bound queued work, acknowledge storage only after it succeeds, preserve the old data on failure, and discard replies belonging to disconnected sessions. A continuously producing microphone must not monopolize the network loop: bound each upload burst, seal the sample boundary at stop, and test slower-than-real-time uplinks with the mic still running. Verify that stop reaches the server and replies/pings still run. Check protected UI ownership before writing anything.

5. **Update one complete UI package.** Include its dependencies and report hashes of the code actually used. Keep recovery working. Remove obsolete implementations and compatibility branches when replacing them; do not leave a blocking fallback reachable. Never remove the user's apps or Mac originals as cleanup. Lua-only design changes should use the installer; native changes need firmware.

6. **Make retries reflect current conditions.** Automatic Wi-Fi joins require a visible saved network. If none is nearby, back off discovery scans and say so on screen. Keep explicit user retries responsive and separate from automatic recovery. Selecting an unchanged current network must not disconnect it. Diagnose association, DHCP, captive-portal access and TLS separately; a laptop on another Wi-Fi band is not proof of badge coverage. A public-network login redirect plus a wrong-host certificate is evidence to inspect the portal, not a reason to disable TLS checks. Verify Internet and Jarvis connectivity after sign-in.

7. **Keep the prompt honest.** Update `server/jarvis/scripts/prompts.py`, examples and documentation together with public library changes. Advertise APIs supported by the badge's effective library version. Run the actual prompt example. Do not invent graphics calls or revive removed screen gestures.

8. **Test the failure, then the workflow.** Cover delayed rendering, refresh during a press, slow/failed storage, reconnects and interrupted updates where relevant. Measure rendering against the production budget before raising limits. Run suites sharing ports sequentially. Do not edit sources or rebuild shared test binaries during a suite; use a fixed snapshot. After an edit, rerun the affected checks. Do not weaken assertions simply to make a changed test pass.

9. **Report exactly what shipped.** Record the tested source, firmware and UI hashes. Distinguish local edits, a GitHub push, a successful Vercel deployment, and installation on the badge. Check deployment status for the pushed commit. Simulator gestures do not prove physical touch reliability; state when hardware testing remains. Respect a request to defer flashing.

10. **Inspect and operate the actual badge.** Use [USB screen capture and input](USB_DEBUG.md) to inspect the rendered UI, send a single gesture, and verify the resulting screen and state. A transport acknowledgement is not proof that a control acted. Keep injected input distinguishable from physical sensor evidence, and never let a screenshot consume display damage or interfere with an LCD transfer. Local tools must not add approval steps beyond the Mac account's own USB identity: Studio opens with the owner link and survives reloads, restarts and replugs. No tool opens the serial port itself: all go through the one owner process and wait their turn there instead of failing busy while Studio mirrors or an install runs. Test two tools at once, a client that disconnects mid-request, a transfer with a debug request racing it, the owner starting while the badge is still authenticating, flashing while the owner runs, and the bridge taking over from an on-demand owner. The owner relays Cloud by default: check the badge comes online over USB with Wi-Fi off, that unplugging ends the stream, and that `relay_paused` stops its hellos.

Background connection/idle notifications may update status, but must not wake a sleeping screen or motion sensor. Status rings share one painter and its buffers; test color changes under the production memory and frame budgets, over a running app, through recovery, and while asleep.
Preview tests must assert the composed pixels after cached redraws and status-ring frames. A successful cache request does not prove an image survived publication; native UI drawing must share the Lua framebuffer transaction. Text editing must preserve complete UTF-8 characters.
Install the UI while already asleep, then test key, touch and voice wake. Brightness restoration belongs to the native session state, not a Lua variable lost on reload; replayed app/mood state must not wake the screen. A framebuffer image is not proof the backlight is on.
Button checks must cover native debounce and the delayed single-click action as well as Lua wake: a wake press must not put the screen back to sleep after release. Run `tests.test_physical_key` and `tests.test_ui_sleep`; confirm the physical switch separately with key/backlight telemetry and no injected touch.

Before handing off, state: the root cause, the change, the evidence that it works, and anything not yet installed or verified. Documentation-only edits need link and diff checks, not a firmware rebuild.

For motion, test flat and upright gravity vectors, stale samples, sensor restart,
library-only consumers and previews. Compare the live sensor with Lua reads over
USB. Verify both directions and recovery in the saved app. Distinguish injected
tilts from physical motion and check gyro calibration at rest on hardware.

Long-running app generation must acknowledge the user's request before starting, including silent tool calls. Test actual audio ordering, a model-supplied acknowledgement, retries, cancellation and TTS failure. Confirm success only after the tool succeeds; keep fast resets quiet until their result. Preserve the badge's voice-reply preference.
Clarification popups need the same voice check before waiting for input. Test silent question tool calls and later question rounds, not just speech after the user answers. Keep a model-supplied question without adding a duplicate acknowledgement.

Graphics tests must use the production call and frame limits. Exercise a complete board with more than 64 commands, native clipping at extreme coordinates, resource exhaustion through pcall/coroutines, and pixel output after composition. Native drawing needs its own bounded work budget. Long input simulations must yield between samples rather than silently increasing the test VM limit. Bump the kernel interface when lowering limits, and prevent sending new libraries to firmware lacking their native API.

Footer audits must include secondary text actions such as Empty Trash, not just filled buttons. They share `display.footer` touch coverage toward the rim; appearance is independent. Replay missed coordinates from hardware logs through down/up and check that the first tap opens confirmation, a repeat cannot confirm it, and Cancel preserves data. Do not encode a known missed touch as an expected miss.

Performance changes need a workload measurement: frame callbacks, paints, font measurements or transport wakeups, not just a lower requested frame rate. Keep caches bounded by entry count and source size. Compare visible Wi-Fi state rather than raw RSSI jitter. Preserve immediate input, moving-panel cadence and sleep/wake behavior. A local-app ownership rejection is not a code error: check before generation and installation, and never regenerate or roll back over it.

Missing text needs font evidence: compare each code point's lookup, measured advance and painted pixels. Generate coverage from the font cmap rather than application-specific lists; keep the server manifest paired with the firmware. Test fallback sizing, supplementary characters and visible replacements for unsupported glyphs. Verify the same stored Lua app before and after a renderer fix, without replacing its labels.

An interactive app must change state, not merely draw its controls. Test selection and a subsequent action on the actual saved source. Shared drawing primitives must publish incremental changes without requiring an unrelated region/dirty call. Check composed pixels, clearing of old marks, rapid successive taps, and unchanged paints that should remain idle.
For dense touch layouts, replay off-center taps and taps between eligible points. Check the enlarged choice, Cancel, and changed options while it is open. Exercise a deliberate 720 ms press at a chooser cell edge and a drag through it. Use a real finger to assess comfort.
Shell status that lasts (link state, a timer or counter) must never cover a running app: check a full-screen board's edge rows and a square app's corners (they reach under the ring's band) while offline and with a timer running, and look for key-colour fringes on shell text over an app. Run app control checks through the shell as well as the Lua VM: controls drawn in the top/bottom system gesture strips never receive app taps. Keep app targets in the central square. A 360 touch app does receive presses that start in the strips, so a snapping board with `edge` reaches its edge rows; check that a pull from a strip still opens its panel and cancels the app's press. Replay recorded low and high contacts on edge rows, not just centred ones: save each real-finger miss as a fixture in `tests/fixtures/touches/` (`scripts/touch_fixture.py`) so it replays on every run. Screen zones live once in `display.zones`; a number repeated elsewhere (shell, guide, docs, tests) is a bug. Status, link and touch decisions (routing, when a press becomes a pull, commit or retract, tap or double tap, what a release does) are pure functions in `gestures.lua`: extend `tests/shell_policy.lua` (plain Lua, milliseconds) for every new case, and keep simulator runs for drawing and timing. The shell loads its panels on first use: a module it queries every frame needs an idle answer in its proxy, never a load.
Prompt guidance and shared controls must agree on app bounds. Reject unreachable app controls during generation with actionable errors; preserve the shell's own edge controls. Test the unchanged spoken request again through deployed Jarvis, not a hand-edited replacement app.
Online USB tests must share the bridge's reader. A second reader can consume encrypted Cloud frames and lose a pending question even during a short capture. Verify complete debug responses and Cloud traffic together, including a slow or disconnected debugger; do not pause the bridge to test popup answers. To simulate a lost USB link, pause the relay through the owner (`relay_paused`), never by freezing the bridge process.
For clarification before app generation, verify the popup waits, a single answer reaches the next model round, and the generated app uses that choice. Test cancellation and stale popup answers. Inspect the result's visible values as well as its buttons; a running timer with truncated digits is not a readable app. Restarting the USB bridge must close orphaned streams so the badge reconnects.

Run new journeys through the shared input guards. Declare the exact catalog
transition before any confirmation and keep permanent actions in disposable
storage. Stop after uncertain delivery. Separate unattempted cases from misses.
Verify panel continuity with a changing value and one score increment per tap.
Track Wi-Fi association, HTTPS, Jarvis authentication and completed requests
separately. Check USB recovery even when a direct connection fails.

Saved Wi-Fi records must survive a missing scan result or a failed Cloud
connection. Verify the exact names before and after a batch, protect a network
that becomes active during review and wait for each storage result. A second
tap at Review or the first Forget location must never confirm deletion.

Run public row and switch controls in an app VM as well as in the shell.
Check the label, switch and both ends of each row. A repeated tap at any
point on a destructive entry control must miss the confirmation. Compare
actual widget pixels for ten-digit numbers, hours, Chinese text and long
choices. An answer rejected by the send queue must stay editable.

Force a grid repaint while a tile is held. Check that cached thumbnails wait
for the grid to paint and that release restores the running or selected marker.
Change the catalog revision in the middle of a batch, including while a write
is pending. Count acknowledged writes, check the result shown in the original
folder, and verify that the UI never submits another old slot after the change.


For conversational follow-ups, inspect the actual message lists sent to both the chat model and the Lua writer. Carry a specific user request and a clarification through a direct reconnect and a fresh Cloud worker. Return to a worker with older history and verify every choice from a full popup. Check a second badge with different context and permissions. USB diagnostics can report prior turn counts without recording conversation text.

For an app edit, switch to a second app during generation, replace the Cloud worker and check the pixels after applying from the original tile. Exercise a stale revision, duplicate names and a failed candidate. A storage acknowledgement must never change which app Cloud treats as running.
Submit malformed Lua to Kept and verify that the badge rejects it before saving. A corrected edit should wait for Apply. An identical edit must report the permissions actually recorded for that revision.

Check the CPU retention allocation at boot before assessing sleep power. For multi-sentence speech, delay audio delivery and verify that synthesis can advance while playback and popup acknowledgements stay ordered. When investigating a grid miss, compare both touch coordinates with the occupied cells in that folder at that moment.
Exercise a complete spoken turn after USB reauthentication. A driver may emit a log with the AES lock held. The log hook must never perform encryption or wait for USB, and queued logs belong to the authenticated session that produced them.

After a hardware debugger pause, check that microphone blocks advance in standby. Use a quiet USB voice turn to verify wake detection, transcription and reply samples at the muted output. Watch the screen through that turn too (`badge_debug.py screen` every second, over an app and on Home): listening, thinking and speaking must look different at a glance, what was heard and what Jarvis says must be readable with the sound off, and an answer Jarvis shows (a card or list) must be readable over an app, not reduced to a title under the glow. Check that cancellation and USB loss release the test mute before the next ordinary turn.

When testing a generated opponent, play a legal move and verify the reply on the board. For a local neural opponent, inspect the installed Lua for the forward pass and move selection, then repeat with Jarvis unreachable. For a Cloud opponent, confirm its response is validated against the current legal moves. Include move generation and input callbacks when measuring Lua budgets.

Exercise a maximum-size script with PSRAM allocations denied during flash verification. A source read must preserve the file and report failure when PSRAM is exhausted. Verify source retrieval from a cold Cloud worker and launch the saved app after reconnecting. Count the signed header and UTF-8 bytes at the source limit, exercise JSON escaping in both directions, and reject a one-byte overflow on USB and Cloud.

After a factory erase, verify both registration and first app creation. Use the production library sync, save an app to Inbox, then reboot and read back its identity and source. An online session and an empty Inbox can both occur when app storage failed to mount. Exercise blank, populated and unreadable storage separately.

A Kept app gets new versions through one catalog job (`install_version`): a staged network version applied from Kept, or the owner's USB version applied directly. Jarvis stages only an edit of an app that is not on screen (or that the wearer left while it was written); an edit of the app on screen installs in place with `edit@`, tried on and retried like a new app, and identical bytes never grant a newly asked permission. An in-place USB replace changes a content-addressed app's identity in one slot. Write the new identity's folder and name records before the source swap and erase the old ones after it, so an interruption leaves one complete app. Never let two slots hold one identity. Refuse Inbox, Trash and Jarvis-generated apps over USB. A version that will run starts before it is written; one that will not is compiled. Replace a running app and check that it restarts on the new code, and that a version failing at startup leaves the old one stored and running; repeat the same file and check that it answers the same slot. Apply a staged update from Kept, including one that fails at startup. Reboot and read back the folder, title, name and the app's store.

An app's store (`store.get` / `store.set`) belongs to its slot. Check that it survives a reboot, a Jarvis edit, an applied update and a USB replace; that a new app in a reused slot starts empty; that deleting from Trash erases it first (a failed erase keeps the app in Trash); and that the Lua task never waits for its write (the storage worker writes it, at once after a switch and at most once a second while the app keeps saving). A damaged store file is never overwritten. A Jarvis `new@` naming a running local app replaces it: check the local app stays in Kept, its store returns when it runs again, a request naming another hash is refused with "App changed", and a failed new app restores the local app (still local: no Jarvis calls).

For touch changes, include a repeatable off-center landing, a slow release, and a drag that returns to its starting target. Check the visible selection and tap count on both the native simulator and the badge. Record the seed or the timed path of a failure.

For a gameplay complaint, read the active slot, app title and installed display-library hash before choosing a replay. Record which version each result covers. Replay the same seeded landings from a reset board, including adjacent pieces and sparse destinations. Count success only when the intended piece was selected, it reached the intended square, and the opponent replied. A different legal move can also change the board and trigger a reply. Report the numerator and denominator separately from any physical-finger observations.

For dense touch surfaces, replay measured contacts against their original geometry. Check preview while held, correction across a boundary, unavailable-item feedback and cancellation without activation. Check stationary contacts near adjacent rows separately from deliberate corrections. When points sit closer than a fingertip (a full game board), make only legal choices targets and snap to the nearest one (`snap`), rather than making every cell a target or hiding most of the board behind zoom and pan. A touch aimed at a piece must mean that piece (`own`), never a neighbouring destination: replay a selected piece's adjacent dot against a slightly-off touch on its neighbour. No touch on a piece may be silent, and a touch on an empty point must never be blamed on a neighbouring piece (`empty`): replay a touch on an empty square beside an unavailable piece.
