# USB screen and input debugging

Connect the badge and use `scripts/badge_debug.py`. It works offline and does not install test Lua, restart the shell, or change the app catalog. Native USB debug support requires the updated firmware once. Later UI updates still use `scripts/update_badge_ui.py`.

From the repository root, with Python and `pyserial` installed:

```sh
.venv-flash/bin/python scripts/badge_debug.py --badge A1:B2 capture /tmp/badge-report
.venv-flash/bin/python scripts/badge_debug.py --badge A1:B2 screen /tmp/badge.png
.venv-flash/bin/python scripts/badge_debug.py --badge A1:B2 status
.venv-flash/bin/python scripts/badge_debug.py --badge A1:B2 network
.venv-flash/bin/python scripts/badge_debug.py --badge A1:B2 tap 180 180 --screen /tmp/after-tap.png
.venv-flash/bin/python scripts/badge_debug.py --badge A1:B2 hold 110 140 --ms 800 --screen /tmp/after-hold.png
.venv-flash/bin/python scripts/badge_debug.py --badge A1:B2 swipe 180 350 180 60 --ms 600 --screen /tmp/kept.png
.venv-flash/bin/python scripts/badge_debug.py --badge A1:B2 swipe 180 10 180 300 --ms 600 --screen /tmp/controls.png
.venv-flash/bin/python scripts/badge_debug.py --badge A1:B2 logs --seconds 10
.venv-flash/bin/python scripts/badge_debug.py --badge A1:B2 wifi join 'Guest WiFi'
```

Coordinates use the full **360×360 screen**, with `(0,0)` at the top left. The PNG makes the area outside the round display transparent. Lua apps using the central 240×240 canvas have an offset of `(60,60)` relative to these coordinates. A tap on a destructive control has the same effect as a physical tap; inspect the image first.

`capture` creates a new directory with a screen image, status JSON and two seconds of USB logs. Status includes badge identity, firmware ELF hash, effective UI library hashes, the running app slot, catalog titles/states, panel position, update blockers, input losses, frame counters, memory, Wi-Fi and Cloud state. It excludes Wi-Fi passwords, pairing keys, app source and transcripts. Ordinary firmware logs may contain user content; review a report before sharing it.

For a secured network, add `--password-stdin` and supply the password on standard input. Passwords are never placed in command arguments or printed by the debug tool. A `queued` Wi-Fi response is not proof of connectivity: inspect status and logs afterward. Airport captive portals can prevent Cloud access even after Wi-Fi association. `network` checks a known HTTP 204 endpoint from the badge, reporting its response and any sign-in redirect without following it or submitting information automatically. Use `network --url URL` to inspect a redirect explicitly; `--data-stdin` explicitly submits a URL-encoded form. HTTPS requests keep certificate verification enabled. Responses are bounded to 16 KiB; cookies and portal tokens in diagnostic output should be treated as private. Selecting an unchanged current network preserves its connection; it does not force a disconnect.

## How to test a UI problem

1. Capture the screen and status. Check the badge ID and effective UI hashes.
2. Choose coordinates from that image. Send one tap, hold or swipe.
3. Capture the result and compare the panel, active app, catalog and input counters. `released` means the kernel completed the gesture; it does **not** assert that the intended control acted.
4. Repeat the failing workflow, including refresh during a press or a moving panel. Preserve apps unless the user asked to modify them.
5. Test physical touch separately when diagnosing the sensor. USB input verifies the kernel-to-Lua path, not the touch controller, wiring or interrupts.

Import `Client` and `connection` from `scripts.badge_debug` to perform several commands inside one context. A running `usb_bridge.py` owns the serial reader and routes debug requests through a private local socket. Cloud frames keep flowing during screen captures, taps and log collection. Debug clients receive only their replies and device logs, never Cloud traffic. A stalled debugger is disconnected without blocking the bridge. Restart an older bridge to enable this channel; debugging refuses to pause it. Without a bridge, the tool opens the serial port directly. Physical power-button injection is not exposed.

To use the Mac's internet for Jarvis Cloud, run `27-usb-badge.command --cloud`
with the USB tunnel firmware installed. This leaves the saved Cloud host and
Wi-Fi networks intact. The badge verifies TLS and authenticates Cloud itself;
the bridge does not decrypt or inspect voice/application traffic. Monitor
`logs/badge_usb.log` while it runs. Use `scripts.badge_debug.connection` for live
debugging: the exclusive connection helper in `send_app_to_inbox` is reserved
for installers and flashing, which still pause the bridge. The ring and Quick
Controls identify `Cloud via USB`.

## Firmware contract

### Motion

Run `badge_debug.py --badge A1:B2 motion` with your badge suffix. Compare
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

### Transport

`Q` requests use the existing SLIP/CRC16 frame: `J Q cid 0 JSON CRC16`. Requests are UTF-8 JSON, at most 1,024 bytes, with a nonzero connection ID. Supported `op` values: `status`, `screen`, `gesture`, `motion.tilt`, `wifi.scan`, `wifi.join`, `network.probe`. Gesture fields are integer `x0,y0,x1,y1` in `0..359` and `duration_ms` in `40..5000`.

A successful `q` header contains `ok`, `protocol:1`, `format`, `bytes` and the body's SHA-256. Numbered `B` frames carry at most 1,024 bytes each, starting at sequence 0; an empty final frame completes the response. The body is bounded to 259,200 bytes. Errors are a single `q` frame with `ok:false,error`. CRC, sequence, total length and SHA-256 must all match. No mutation is retried automatically. A timeout may mean an action happened but its reply was lost: inspect state before trying again.

Screen format is `rgb565be`, 360×360 pixels, or `rgb565be-rle`: repeated four-byte records consisting of a big-endian uint16 run length and two RGB565 pixel bytes. The reconstructed image must be exactly 259,200 bytes. Compression falls back to raw if it would grow the image.

A bounded worker handles one request at a time. These frames do not advertise a Mac network bridge. Snapshots share the LCD compositor under its pixel lock, without consuming damage, taking the LCD's buffer or holding a lock while transmitting. They show a coherent composed frame, not optical confirmation of what the LCD panel emitted. The backlight level is reported separately.

Gestures are scheduled by the kernel, independent of host transfer timing. They use the same coordinate conversion, movement filtering, Lua input queue, capture and release handling as physical touch. A physical touch, held key or unreadable sensor sample interrupts an injected gesture. Every accepted gesture ends within five seconds even if the host disconnects. Cancelled input never becomes a tap.

## Checks

```sh
.venv-flash/bin/python -m unittest tests.test_badge_debug
bash firmware/ear-voice/tests/host/build.sh --screen-test
ASAN_OPTIONS=detect_leaks=0 /tmp/badge_screen_test
bash firmware/ear-voice/tests/host/build.sh
.venv/bin/python tests/test_badge_navigation.py
```

The isolated compositor test covers shell, app, transparency, sliding panels, partial damage and LCD buffer ownership. The host protocol tests cover fragmented transfers, stale replies, CRC failures, missing chunks, invalid sizes, hashes, pixel bounds and lossless image conversion. Hardware checks still need the matching firmware installed.
