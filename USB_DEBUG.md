# USB screen and input debugging

For automated workflows, see [Badge journey tests](JOURNEYS.md). Run
`.venv-flash/bin/python -m scripts.badge_journeys --list` to see the cases.

Connect the badge to the enrolled Mac account and use `scripts/badge_debug.py`. It works offline and does not install test Lua, restart the shell, or change the app catalog. Enroll the Mac during the firmware flash. See [USB trust and recovery](#usb-security-design). Later UI updates still use `scripts/update_badge_ui.py`.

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

`Q` requests use this inner frame inside the authenticated channel, `J Q cid 0 JSON CRC16`. Requests are UTF-8 JSON, at most 1,024 bytes, with a nonzero connection ID. Supported `op` values: `status`, `screen`, `gesture`, `motion.tilt`, `wifi.scan`, `wifi.join`, `network.probe`. Gesture fields are integer `x0,y0,x1,y1` in `0..359` and `duration_ms` in `40..5000`.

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

## Badge Studio on the Mac

Run `.venv-flash/bin/python -m scripts.badge_studio --badge A1:B2` from the
project root with your badge suffix. Open <http://127.0.0.1:8766/>. Open
**Approve Studio.command** from this checkout and enter the ID visible in
your own tab. Choose how long to allow access, then choose the permissions.

- **Trust** remembers this browser profile for the connected badge until revoked.
  Type `trust` to replace any previous trusted profile. The badge must be on
  a trusted USB connection for enrollment.
- **Temporary** grants this tab 30 minutes. Press Return at the duration prompt.
  A detected badge disconnect, change or restart ends temporary access.
- **View only** is the default at the permission prompt. To send gestures,
  type `control` and click **Enable badge control** below the mirror. Gestures have
  the same consequences as touching the badge.

Open the access menu in the header. Choose **Forget browser** to revoke trust or **Lock tab** to end temporary access.
To revoke both, enter `lock` in **Approve Studio.command** or run
`.venv-flash/bin/python -m scripts.badge_studio --lock`. This also works when
Studio is stopped. The CLI equivalents for enrollment are `--approve TAB_ID`
with optional `--trust` and `--control`. The optional offline simulator uses
the local BrowserSimulator build in `output/simulator`.

The service listens on loopback and checks Host and Origin. Each tab has a
random in-memory session secret. The public approval ID is single-use and
lasts three minutes. Only the Mac account running Studio can approve it via
the local Unix socket. One tab is active at a time. A new approval or signed
reconnection replaces the active tab.

For remembered access, the browser stores a non-extractable P-256 signing key
in IndexedDB. The Mac stores the public key, permissions and full badge ID in
`~/.badge-studio/browser.json` with owner-only permissions. After five idle
minutes, a reload or a service restart, the profile can sign a new single-use
challenge automatically. Clearing site data or losing a private browsing
session requires approval again. Anyone using the unlocked profile can regain
access. Trust assumes the Mac account and software serving this local origin
are secure. Lock the Mac before leaving it unattended.

Studio pauses polling and clears the display and gesture switch while hidden.
After a detected interruption, trusted tabs retry viewing the same badge with
gestures off. A gesture requires a fresh frame. The browser never resends a
failed gesture. A disconnect between polls can go undetected. Revocation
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
enrolled identity has full USB maintenance access. Studio separately scopes
browser sessions to viewing or gestures. Keep the login and Keychain secure.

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
3. Reconnect using `27-usb-badge.command --cloud --badge A1:B2`. No recurring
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
