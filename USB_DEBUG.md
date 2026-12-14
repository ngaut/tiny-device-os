# USB screen and input debugging

For automated workflows, see [Badge journey tests](JOURNEYS.md). Run
`.venv-flash/bin/python -m scripts.badge_journeys --list` to see the cases.

Connect the badge to the enrolled Mac account and use `scripts/badge.py`, one command for the badge on USB: `status`, `screen`, `tap`, `swipe`, `key`, `logs` and the other debug commands, `ui-install` (the system UI), `app-send` (apps; `--replace` overwrites a Kept app in its slot), and `inspect` / `flash` (firmware). `python3 scripts/badge.py --help` lists them and `badge.py COMMAND --help` shows each one's options. Commands that return data print JSON on stdout; progress goes to stderr. Run it with any Python: the debug, UI and app commands need `pyserial` and re-run themselves under `.venv-usb` (made by `27-usb-badge.command`) or `.venv-flash`; `inspect` and `flash` need esptool, in `.venv-flash` (made by `7-badge-inspect.command`). With one badge on USB, no `--badge` is needed; with several, add `--badge A1:B2` (its last hex digits). The older tools, `scripts/badge_debug.py` (the same debug commands, printing as before), `update_badge_ui.py` and `send_app_to_inbox.py`, still work. Status lists each app's slot, folder, title, badge name and source SHA-256. It works offline and does not install test Lua, restart the shell, or change the app catalog. Enroll the Mac during the firmware flash. See [USB trust and recovery](#usb-security-design). Later UI updates use `scripts/badge.py ui-install`.

From the repository root:

```sh
python3 scripts/badge.py capture /tmp/badge-report
python3 scripts/badge.py screen /tmp/badge.png
python3 scripts/badge.py source /tmp/app.lua     # the Lua of the app on screen
python3 scripts/badge.py status
python3 scripts/badge.py network
python3 scripts/badge.py tap 180 180 --screen /tmp/after-tap.png
python3 scripts/badge.py hold 110 140 --ms 800 --screen /tmp/after-hold.png
python3 scripts/badge.py swipe 180 350 180 60 --ms 600 --screen /tmp/kept.png
python3 scripts/badge.py swipe 180 10 180 300 --ms 600 --screen /tmp/controls.png
python3 scripts/badge.py key double --screen /tmp/home.png    # Home, as a double click on the key
python3 scripts/badge.py logs --seconds 10
python3 scripts/badge.py wifi join 'Guest WiFi'
python3 scripts/badge.py jarvis-host ''                          # this Mac's Jarvis (as Settings → Jarvis → This Mac)
python3 scripts/badge.py jarvis-host tiny-device-os.vercel.app   # Cloud (as Settings → Jarvis → Cloud)
```

Coordinates use the full **360×360 screen**, with `(0,0)` at the top left. The PNG makes the area outside the round display transparent. Lua apps using the central 240×240 canvas have an offset of `(60,60)` relative to these coordinates. A tap on a destructive control has the same effect as a physical tap; inspect the image first. `key click|double|hold` presses the power key through the same rules as a finger on it (double: Home, stopping the app on screen; click: screen off; hold: talk to Jarvis); a real press cancels it.

`capture` creates a new directory with a screen image, status JSON and two seconds of USB logs. Status includes badge identity, firmware ELF hash, effective UI library hashes, the running app slot, catalog titles/states, panel position, update blockers, input losses, frame counters, memory, Wi-Fi and Cloud state. It excludes Wi-Fi passwords, pairing keys, app source and transcripts. Ordinary firmware logs may contain user content; review a report before sharing it.

For a secured network, add `--password-stdin` and supply the password on standard input. Passwords are never placed in command arguments or printed by the debug tool. A `queued` Wi-Fi response is not proof of connectivity: inspect status and logs afterward. Airport captive portals can prevent Cloud access even after Wi-Fi association. `network` checks a known HTTP 204 endpoint from the badge, reporting its response and any sign-in redirect without following it or submitting information automatically. Use `network --url URL` to inspect a redirect explicitly; `--data-stdin` explicitly submits a URL-encoded form. HTTPS requests keep certificate verification enabled. Responses are bounded to 16 KiB; cookies and portal tokens in diagnostic output should be treated as private. Selecting an unchanged current network preserves its connection; it does not force a disconnect.

## How to test a UI problem

1. Capture the screen and status. Check the badge ID and effective UI hashes.
2. Choose coordinates from that image. Send one tap, hold or swipe.
3. Capture the result and compare the panel, active app, catalog and input counters. `released` means the kernel completed the gesture; it does **not** assert that the intended control acted.
4. Repeat the failing workflow, including refresh during a press or a moving panel. Preserve apps unless the user asked to modify them.
5. Test physical touch separately when diagnosing the sensor. USB input verifies the kernel-to-Lua path, not the touch controller, wiring or interrupts.

Import `Client` and `connection` from `scripts.badge_usb` to perform several commands inside one context. One process owns the badge's serial reader and every tool goes through it over a private local socket: the running `usb_bridge.py`, or else `scripts/usb_broker.py`, which the first tool (and Badge Studio, while it runs) starts on demand. It stays while the badge is plugged in and exits a minute after it is unplugged. Requests take turns in arrival order: a debug command, or one whole app or UI transfer, gets the badge to itself while the others wait, instead of failing busy. A badge `debug busy` reply (refused before queueing) is sent again by the owner. Cloud frames keep flowing during screen captures, taps, installs and log collection. Clients receive only their replies and device logs, never Cloud traffic. A stalled client is disconnected without blocking the others. Starting the bridge asks an on-demand owner to hand over the port. Flashing (`badge.py flash`) asks it to release the port until esptool finishes; the bridge never releases it, so close the bridge before flashing. Physical power-button injection is not exposed.

The USB owner relays Jarvis both ways and the badge chooses: its hello offers
`local` (this Mac's Jarvis, `127.0.0.1` and `config.toml`'s port) and
`tls:tiny-device-os.vercel.app` (Cloud through the Mac's internet), and each
connection the badge opens names the one set in Settings → Jarvis. A
plugged-in badge is online whenever Studio or another tool has started the
owner, even with Wi-Fi off. The badge verifies TLS and authenticates Cloud
itself; the Mac does not decrypt or inspect voice/application traffic.
`27-usb-badge.command` runs the same relay in a terminal (it takes the port
over from the owner; `--jarvis` and `--cloud` change its addresses).
`usb_broker.py --no-relay` serves tools only. To start it at login, so a plugged-in badge is online without Studio open, run `.venv-usb/bin/python scripts/usb_login.py install` (a LaunchAgent for your user; `uninstall` removes it, `status` shows it). Monitor
`logs/badge_usb.log` (the badge) and `logs/usb_broker.log` (the owner). Installers and debugging share the bridge
without pausing it. To test a lost USB link, `scripts.badge_debug.relay_paused`
cuts the Jarvis relay (no hellos, nothing relayed) while debugging continues,
until that connection closes. The ring and Quick Controls identify `Cloud via USB`.

The relay sleeps while the badge rests, so an unused badge does not keep Jarvis
Cloud (and its Vercel instance) running. The shell logs `standby: screen off`
when it rests and `standby: screen on` when touch, the key or the wake phrase
wakes it. Two minutes after the first, the owner stops its hellos and closes the
Cloud stream, as an unplugged cable would; the second brings it back at the next
hello, and the badge reconnects in a few seconds. A badge already resting when
the owner connects is asked its backlight first. While the relay sleeps, Jarvis
cannot reach the badge, and a wake phrase heard then shows `Ask again` once the
link is back. A badge with working Wi-Fi reaches Cloud directly instead, so this
saves Cloud time only for a badge without Wi-Fi.

## Replaying finger input

```sh
python3 scripts/badge.py finger 252 108 --profile careful --seed 5
python3 scripts/badge.py finger 170 275 --profile swipe --end 190 80 --seed 11
python3 scripts/badge.py trace contact.json
```

The finger profiles vary the landing point, roll, dwell and release. The command prints the seed and exact path for replay. A trace file contains 2–32 `[elapsed_ms,x,y]` samples. The first time is zero. Times increase through release at 40–5000 ms. Coordinates use the 360 × 360 display. For example, `[[0,255,146],[180,190,120],[360,185,125],[650,257,147]]` drags away and returns close to the original target.

The trusted Studio USB mirror captures the pointer’s path and sends it on release. The firmware and native journey simulator interpolate the same timed points. Test both the selected item and gestures that should select nothing. Injection exercises the software after the touch sensor. A physical finger is still needed to measure sensor misses, contact area and how much of the label the finger hides.

## Record touches and inspect hit areas

If the board moves between mirror samples, Studio keeps the newest screen live and shows the touch coverage on a separate preceding frame. Contacts received together can share that frame. The target label describes the sampled layout, and disabled controls are included in the coverage summary.

In **USB mirror**, enable **Show live device taps** to see the union of all screen pixels swept by one contact. The badge reports touch position and press state. Studio models a 44 px diameter disk moving between samples, clips it to the round display, and counts each covered pixel once. The live readout lists the enabled target cores the footprint overlaps on the touchdown map. Live preview requires a control-authorized browser and works with gesture control off.

For a scripted recording, run `python3 scripts/badge.py record-touches /tmp/my-new-touch-session --seconds 30 --badge A1:B2`. Each completed contact saves the full preceding and following 360 × 360 screens as PNGs and the traced path as an overlay on the preceding screen. The JSON log pairs both filenames with their sampled hit maps, timestamped contact coordinates and covered pixel runs as [y, left, right-exclusive].

Keep what a real finger found. Start the app at its starting position, record, then turn the recording into a regression fixture: `.venv-usb/bin/python -m scripts.touch_fixture /tmp/my-new-touch-session --app tests/fixtures/xiangqi_full.lua --expect "1=Chariot A1" -o tests/fixtures/touches/low-chariot.json`. Choose each `--expect` from that contact's `-after.png`. `tests/test_recorded_touches.py` boots the app fresh in the native simulator and replays every fixture with its timing. Fixtures keep only touch paths, never screens.

Choose **Record physical taps**, touch the badge, then stop. Select a contact to compare the preceding mirror frame and following frame with the measured path. Pink marks all estimated covered pixels. The saved HTML includes a full-resolution transparent mask for each contact. Fast consecutive taps can share frames. **Save report** downloads the last 32 contacts, timings, hit maps and sampled images to a local HTML file. The recording includes screen content. A control-authorized tab is required to record physical input. Injected gestures are excluded and an abandoned recorder expires after 12 seconds.

The **Simulator** tab can record its own pointer events and inspect the same hit rectangles. Build its native adapter with `bash firmware/ear-voice/tests/host/build.sh --studio`. Native scripted journeys can read `r.c.hit_map()`, and USB scripts can call `Client.hit_map()` or use `badge.py areas --badge A1:B2`. Each rectangle is `[left, top, right, bottom, target_number]` in 360 × 360 screen pixels, with exclusive right and bottom edges. Target numbers are local to a sampled map. Zero means disabled. A sampled map reports its surface, availability and completeness.

To turn a recorded tap into a simulator regression, open the same app in the same state in a disposable journey. Read the recording's `contacts.json`, pass the chosen contact's `samples` to `r.c.replay_contact(samples)`, then assert the expected screen or app state. The simulator reuses the recorded coordinates, event order and timing, including cancellation.

## Firmware contract

### Quiet voice turns

Run `python3 scripts/badge.py quiet-voice --say "What is two plus three?"` on macOS. The Mac synthesizes to a temporary file. Alternatively, pass `--wav recording.wav` with a wake phrase and request in mono 16 kHz, 16-bit PCM. The badge needs its usual Cloud connection and spoken replies enabled.

The authenticated debugger stages a bounded clip in volatile RAM. The badge substitutes it at the microphone sample clock, runs WakeNet and end-of-speech detection, and sends the normal voice turn to Jarvis. Reply audio runs through the playback queue with the physical amplifier disabled. The command reports the test transcript, reply, observed voice phases and nonzero reply audio. The amplifier gate releases after playback drains. The test also expires after a stalled upload or turn. Volume and spoken-reply preferences stay on their ordinary settings. Use an explicit acoustic journey when testing the physical microphone, speaker or room acoustics.

### Silent wake checks

`python3 scripts/badge.py wake-check` measures how often the badge hears "Jarvis" without a sound or a
turn: macOS writes each phrase to a file, scaled to the levels this badge's microphone delivers (speech
a metre off peaks near 2000, soft speech near 700, over steady room noise), and the badge feeds each
set to the wake detector as microphone input (`voice.test` action `listen`). A detection is counted and
starts no turn, so no model is called and Jarvis may stay online. Each set is uploaded once and heard
under each setting (`wake.tune`: the input gain, `gain_q8` 0 for automatic; the threshold; the gate).
It reports detections per set and setting, the look-alike sentences ("Travis", "harvest") as false wakes.

To diagnose a stalled turn, compare two USB `status` snapshots a second apart. `mic_blocks` counts microphone blocks delivered since boot and advances while the badge listens, including in screen standby with wake listening enabled. `audio_restarts` counts audio stream recoveries after a timeout. `audio_test_muted` shows whether a debug test currently holds the amplifier off.

### Motion

Run `badge.py motion --badge A1:B2` with your badge suffix. Compare
`sensor` with `last_app`, including sample age, angles in degrees, acceleration
in g and angular velocity in degrees per second. `samples` and `read_errors`
belong to the current sensor session. `reads`, `missing` and `injected`
belong to the running app. No sensor pose means data is unavailable or stale.
An old app sample with fresh sensor data means the app hasn't polled recently.

During gameplay, use `tilt 90 25 --ms 800` to simulate face-up with the
right edge down. Match the pitch and vary the roll around the app's neutral
position. Capture the screen and verify the resulting movement. The USB
`motion.tilt` request takes integer `pitch` (−180 to 180), `roll` (−90 to 90)
and `ms` (0 to 5000). Zero cancels it. It supplies a stationary pose to the
current app only. It can change gameplay. The override expires automatically
and clears on app replacement. `override_active` describes the current override,
while `last_simulated` describes the last successful read. The shell and
sensor telemetry remain physical. Replay cannot verify physical axis alignment.

`move NAME` (`shake`, `tilt_left`, `tilt_right`, `tip_forward`, `tip_back`, `face_down`) feeds a
made-up motion for 1.6 s where the fused pose comes in: the grip it starts from (the live pose when
the badge is held within 45° of upright, else upright) for 400 ms, the move for 800 ms, the grip
again. The shell's gesture detector sees it as a wearer's, so the app gets the gesture event; the
screen must be awake (the shell reads motion only then). `mic LEVEL --ms 150` makes `mic_level()`
read LEVEL for that long: a clap close by is about 85. Status shows `motion.injected_move` and
`injected_mic_level` while either runs; neither proves the real sensors (proc-7).

### Transport

`Q` requests use this inner frame inside the authenticated channel, `J Q cid 0 JSON CRC16`. Requests are UTF-8 JSON, at most 1,024 bytes, with a nonzero connection ID. Supported `op` values: `status`, `screen`, `gesture`, `touch.trace`, `motion.tilt`, `motion.move` (`name`: `shake`, `tilt_left`, `tilt_right`, `tip_forward`, `tip_back` or `face_down`: a made-up 1.6 s motion where the fused pose comes in, so the shell's gesture detector and the app both see it), `mic.level` (`level` 0..100 for `ms` 0..5000: what `mic_level()` reads), `voice.test`, `wifi.scan`, `wifi.join`, `network.probe`, `jarvis.host` (`host`: a Cloud host name, or `""` for a local Jarvis; used from the next connection). Gesture fields are integer `x0,y0,x1,y1` in `0..359` and `duration_ms` in `40..5000`.

A successful `q` header contains `ok`, `protocol:1`, `format`, `bytes` and the body's SHA-256. Numbered `B` frames carry at most 1,024 bytes each, starting at sequence 0; an empty final frame completes the response. The body is bounded to 259,200 bytes. Errors are a single `q` frame with `ok:false,error`. CRC, sequence, total length and SHA-256 must all match. No mutation is retried automatically. A timeout may mean an action happened but its reply was lost: inspect state before trying again.

Screen format is `rgb565be`, 360×360 pixels, or `rgb565be-rle`: repeated four-byte records consisting of a big-endian uint16 run length and two RGB565 pixel bytes. The reconstructed image must be exactly 259,200 bytes. Compression falls back to raw if it would grow the image.

A bounded worker handles one request at a time. These frames do not advertise a Mac network bridge. Snapshots share the LCD compositor under its pixel lock, without consuming damage, taking the LCD's buffer or holding a lock while transmitting. They show a coherent composed frame, not optical confirmation of what the LCD panel emitted. The backlight level is reported separately.

Gestures are scheduled by the kernel, independent of host transfer timing. They use the same coordinate conversion, movement filtering, Lua input queue, capture and release handling as physical touch. A physical touch, held key or unreadable sensor sample interrupts an injected gesture. Every accepted gesture ends within five seconds even if the host disconnects. Cancelled input never becomes a tap.

## Checks

Host builds and test files go to this checkout's own directory (`scripts/checkout_tmp.sh`: `HELMET_TMP`, else
`/tmp/helmet-<hash of the checkout path>`), so suites in several worktrees can run at once.

```sh
.venv-flash/bin/python -m unittest tests.test_badge_debug
bash firmware/ear-voice/tests/host/build.sh --screen-test
ASAN_OPTIONS=detect_leaks=0 "$(bash -c 'source scripts/checkout_tmp.sh; echo "$CHECKOUT_TMP"')/badge_screen_test"
bash firmware/ear-voice/tests/host/build.sh
.venv/bin/python tests/test_badge_navigation.py
```

The isolated compositor test covers shell, app, transparency, sliding panels, partial damage and LCD buffer ownership. The host protocol tests cover fragmented transfers, stale replies, CRC failures, missing chunks, invalid sizes, hashes, pixel bounds and lossless image conversion. Hardware checks still need the matching firmware installed.

## Badge Studio on the Mac

Double-click **Badge Studio.command**, or run `.venv-flash/bin/python -m scripts.badge_studio`
from the project root. Studio finds the connected badge and opens
<http://127.0.0.1:8766/> in your browser with this Mac's **owner link**. Nothing
else to approve: the page can view the badge, send gestures and record taps
(switch **Enable badge control** on below the mirror first; gestures have the
same consequences as touching the badge). Running it again while Studio is up
just reopens the link. Use `--badge A1:B2` to pick one of several badges,
`--link` to print the link, and `--no-open` to skip opening a browser.

The page keeps the key in the storage of this exact origin, so reloads, Studio
restarts, replugs and badge restarts need nothing. To revoke every browser,
choose **Lock Studio** in the header's access menu or run
`.venv-flash/bin/python -m scripts.badge_studio --lock` (also while Studio is
stopped). The next start makes a new link. The offline simulator uses the same
link and the local StudioSimulator build in `output/simulator`.

### Why one owner key is enough

The key lives in `~/.badge-studio/owner.key`, readable only by this Mac
account. That account already holds the badge's USB identity: any program it
runs can use `badge_debug`, install UI or send apps without Studio. So the key
draws the same boundary rather than a new, weaker one, and per-tab approval
added friction without protection. What the design still keeps out:

- **Other websites.** Studio listens on loopback only, checks Host and Origin,
  and requires the key in a header, which a cross-origin page cannot send.
  The link carries the key in the URL fragment, which never reaches a server,
  a log or a Referer; the page removes it from the address bar and history.
- **Other accounts on the Mac.** They cannot read the key file or this
  account's browser storage.
- **Other badges and computers.** Every frame checks the badge's mutual-TLS
  identity (and `--badge` if given). A badge not enrolled to this Mac never
  answers; a restart or another badge discards pending gestures.
- **Stale gestures.** A gesture acts once, on the frame its own tab last saw,
  within 15 seconds. The browser never resends one.

Anyone using the unlocked Mac account, or a browser profile that opened the
link, can reach Studio. Lock the Mac before leaving it unattended, and use
Lock Studio before handing the browser to someone else.

Studio pauses polling and clears the display and gesture switch while hidden.
After a detected interruption, the page retries viewing with gestures off.
A gesture requires a fresh frame. The browser never resends a failed gesture. A disconnect between polls can go undetected. Revocation
cannot recall delivered pixels or cancel gestures already sent.

Telemetry uses the physical motion sample, even during a simulated tilt.
Hz describes the sensor. The dashboard polls several times per second at most
and slows down when both screen and IMU are off. Stale or sleeping sensors
show no angles. Wi-Fi and Jarvis transport are independent. Only the selected
status fields reach the page. The screen itself can contain private information.

## USB security design

### What is protected

The running firmware trusts one Mac identity per badge. USB screen capture,
status, network operations, touch and tilt injection, Lua imports, system UI
updates, application logs and the Cloud relay all require mutual TLS.
Unenrolled computers can still supply power. Normal Wi-Fi and Cloud
authentication remain independent. An enrolled Mac can relay Cloud through
its own internet connection. The badge checks the configured host and verifies
Cloud's certificate and identity inside the tunnel.

Trust applies to the **Mac account and its credential**, including programs
that can read that Keychain item or use the account's bridge socket. The
enrolled identity has full USB maintenance access, and so does Studio's owner
key, which is private to the same account. Keep the login and Keychain secure.

### Enroll, replace or recover a Mac

1. Use a trusted cable and computer. Close the bridge and verify the target
   device before running `8-badge-flash.command`. The flash tool checks the
   image and partition layout. It adds a per-badge item to the login Keychain
   under `tiny-device-os.usb.v1`. Subsequent flashes reuse it. Private
   credentials, backups and personalized images must never be published.
2. The tool personalizes a temporary app image with the Mac certificate and
   the badge's separate certificate and private key. The owner's private key
   stays on the Mac. The generic build has an empty identity and leaves USB
   locked. Neither a serial number nor a USB command can enroll another key.
3. Reconnect: open Badge Studio (its USB owner relays Jarvis), or run `27-usb-badge.command --badge A1:B2`. No recurring
   badge approval is needed. For a Keychain error, check the account and
   unlock the login Keychain. For a Cloud timeout, check Wi-Fi association
   separately from reachability of the Cloud endpoint.
4. To replace a lost Mac, flash from a new trusted Mac with a fresh Keychain
   identity. For rotation on the same Mac, remove only this badge's matching
   Keychain item, then reflash. Deleting the item alone does not revoke copies.
   A new personalization supersedes the old identity. Restoring an older
   personalized image restores its previous trust.

### Recovery exception

**Physical access can bypass this protection.** ROM download and hardware
debugging remain available for recovery. Someone with the badge and a data
cable may be able to read raw flash, recover credentials or replace firmware.
USB enumeration and early ROM/boot messages may also reveal device metadata.
Use a charge-only cable or data blocker on untrusted ports.

This build does not enable Secure Boot, flash encryption or NVS encryption.
Changing these protections or disabling hardware recovery needs a separate
provisioning and signed-update plan. Test recovery on a spare device before
any irreversible eFuse change. See Espressif's
[security overview](https://docs.espressif.com/projects/esp-idf/en/v5.5/esp32s3/security/security.html).

### Wire format and verification

The only outer SLIP/CRC frames accepted are K (initial TLS fragment) and E
(continuation), with a two-byte transport ID to discard stale FIFO contents.
This ID alone authorizes nothing. TLS 1.2 uses ECDHE-ECDSA and AES-128-GCM,
with independent, pinned certificates and fresh handshakes. No plaintext
fallback or session resumption is offered. An authenticated application record
contains one J frame with its CRC. G carries encrypted logs, P/p checks
liveness and X ends the session. Disconnect detection, a new handshake, TLS
failure or 30 seconds without input invalidates the session. Partial uploads
are dropped and debug replies are bound to their originating session. A
command already accepted may finish. The USB console and panic dump are
disabled. Host-readable logs may contain private content.

With the bridge stopped, run
`.venv-flash/bin/python -m tests.check_usb_owner --badge A1:B2`.
This tests plaintext requests, missing and unrelated client certificates,
replay, reconnection and a trusted capture on the real hardware. It does
not exercise bootloader attacks or emulate a physical unplug. Restart the
bridge and verify authenticated Cloud access, gestures and catalog integrity.
