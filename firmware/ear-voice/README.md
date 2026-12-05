# Badge firmware: a small kernel

Makes the Sugarat badge Jarvis's face, microphone and speaker. The firmware is a **microkernel**: it
only reads the hardware, talks to Jarvis, runs Lua and draws what it is given. Everything the wearer
sees, and every decision about a press, is Lua that Jarvis sends (`../../badge_scripts/lib/shell.lua`),
so it changes without reflashing. What crosses between the C, the Lua and Jarvis is listed once in
`../../abi/kernel.toml` (`tests/test_abi.py` checks every side against it).

```
  Jarvis (the Mac)     LLM, speech, writing programs, standing instructions
        |  WebSocket over USB (scripts/usb_bridge.py) or Wi-Fi; PROTOCOL.md
  ------+---------------------------------------------------------------------
  shell.lua  (trusted Lua: sys())   the face, captions, hold-to-talk, the key, home, widgets, gestures
  the app    (sandboxed Lua)        the program Jarvis writes (badge_scripts/badge.lua)
  ------+---------------------------------------------------------------------
  kernel (C)  main/                 the loop, two Lua states and their screen layers, the link,
                                    pairing and signatures, text, Wi-Fi, safe mode
  hardware    ../common/badge_hal   panel, touch, power key, power, flash window, storage, battery
```

## Using it

1. **Plug it into the Mac** that runs Jarvis and run `27-usb-badge.command` (`scripts/usb_bridge.py`).
   The badge connects through the cable. **Or Wi-Fi** (2.4 GHz), without the cable: the badge keeps up
   to 5 networks and joins the strongest it hears, then finds Jarvis on that network (the Mac must be
   on it too). **On the badge itself**: tap the colored bar at the bottom of the screen (offline a minute
   without Wi-Fi, it opens by itself). It lists the networks it hears; tap one, type its password on
   the keypad (a key holds a few characters: tap it, then the one you want; the bottom-left key
   switches to capitals, digits and symbols) and Join. Open networks and kept ones join at once.
   Or **Phone** on that screen: the badge opens its own hotspot and shows its name and password; join
   it on a phone, its page opens by itself (or `http://192.168.4.1`), and pick a network there; it also
   forgets networks. Or the admin page ("The badge's Wi-Fi") while the badge is connected.

   **Which Jarvis** — A configured cloud address uses Wi-Fi exclusively, even with USB
   connected. The default is `tiny-device-os.vercel.app` over certificate-verified WSS.
   Clear the address in setup to use the USB bridge or LAN discovery.
2. **Registration** uses enrolled cloud fingerprints or automatic pairing, without an approval step. Each connection is a
   challenge-response in which Jarvis proves the key first (`protocol/PROTOCOL.md`).
3. **Talking**: say “Jarvis” for hands-free listening, or hold the physical key, speak, and let go. Holding also interrupts Jarvis.
   The 0.3 s before the press is sent too.

Until Jarvis has sent the shell (a new badge), or if the shell fails, the kernel's **safe mode**
stands in: a status line, hold the physical key to talk, the key twice for
home. With the shell:

| | |
| --- | --- |
| hold the physical key | talk (screen holds never start voice input) |
| swipe up from the bottom edge | Kept. Swipe down to return to the running app. |
| swipe down from the top edge | Quick controls. Swipe up to return. |
| the power key twice | Go Home and preserve the saved app. |
| three quick clicks | power off on release, even without the shell. USB power keeps the badge in deep sleep with touch disabled. Press the key to wake. |
| say “Jarvis” | Hands-free voice, including screen-off standby. |
| the key once | Screen off, or wake the screen if it is already off. |

Settings → Sound & voice → Voice replies controls spoken answers independently
of app sounds. The saved preference defaults to on. A soft activity ring leaves
the current app visible and touchable while listening, thinking or speaking.

## The kernel (`main/`)

| Part | File |
| --- | --- |
| Start-up: the hardware, the links, the two Lua states | `main.c` |
| The main task handles touch and button interrupts, independent frame deadlines, power actions and safe mode. A separate task waits for display refresh and transfer completion. | `kernel.c`, `frame_clock.h` |
| Two Lua states share a script task. Their 360 × 360 layers use a separate lock from input events. Full redraws of an unobstructed app go directly to the LCD. Partial updates preserve unchanged pixels. | `lua_runtime.c` |
| Inbox, Kept, Trash, and the queue for storage and launch requests | `app_catalog.c` |
| Verified reads, imports and deletion of writable Lua app records | `app_source_store.c` |
| Background preview generation and per-app thumbnail cache | `app_preview.c` |
| Text from three fonts (no LVGL: `fonts/lvgl.h` is just their structures) | `text.c`, `fonts/` |
| Microphone and speaker glue; the client's callbacks and saved voice-reply preference | `voice.c` |
| Local Jarvis recognition and bounded hands-free recording | `wake_word.c`, `wake_session.h` |
| Wi-Fi: up to 5 kept networks (the strongest heard is joined), from Jarvis or the setup hotspot (WPA2, a fresh password on the screen, a DNS that sends every name to its one page, only while the shell has it on) | `wifi.c` |
| The USB link to Jarvis: SLIP frames on USB-Serial-JTAG, its own reader | `usb_link.c` |
| Local screen capture, timed touch gestures, Wi-Fi commands and state inspection | `usb_debug.c`, [USB debugging](../../USB_DEBUG.md) |
| TLS for a cloud Jarvis (wss://): esp_tls with the certificate bundle, mbedTLS in PSRAM | `jarvis/jv_port_esp.c` (`jv_tls_*`) |
| The IMU's fusion (gestures are the shell's: `gestures.lua`) | `imu.c`, `pose.c`, `../common/motion` |
| The Jarvis client: discovery, pairing, hello, hold-to-talk with pre-roll, signed scripts and files | `jarvis/` |

`tests/host/build.sh` builds the Jarvis client, runtime, catalog, previews, text and pose code on a PC
(the test badge, `badge_sim.c`), and `../../tests/test_badge_client.py` runs it against the real
Jarvis server with fake speech and LLM services.

- **Lua**: the sandbox (`../common/badge_script`) has no files, network or keys, loads source only,
  and limits memory (256 KB for the app, 512 KB for the shell, in PSRAM), VM instructions (200 000 a
  call, 60 000 a frame) and nested C calls (40). A refused new app leaves the kept one running; one
  that was running when the badge crashed stays in Kept with automatic launch paused. The shell uses one verified twelve-module UI package. App-library sync leaves it running; custom
  face changes wait until voice, playback, panels and input are idle.
- **Storage**: incoming scripts and libraries commit on a bounded worker with an internal-RAM stack.
  Network polling and audio continue during writes. Acknowledgements follow completion and belong
  to the connection that requested them. The app and libraries are files in the appdata partition
  (`/appdata/helmet_ear_voice/`, `../common/app_data_store`): written to `<name>.new` with a CRC and
  renamed over the old one. Every flash write is inside the HAL's flash window: no I2C meanwhile
  (touch and the IMU share the bus, and a stalled transaction's reset trips the interrupt watchdog).
- **Memory**: large blocks (layers, cJSON, script events) go to PSRAM; internal RAM is the panel's
  SPI bounce buffers' and Wi-Fi's.

## Build and flash

ESP-IDF 5.5.4, target esp32s3. `../common/badge_hal` is the vendor's board code (SDGOODS BSP,
Apache-2.0: the panel driver, touch, power) without its graphics library, launcher and control
center. `sdkconfig.defaults` moves Wi-Fi/LWIP buffers and task stacks to PSRAM.

```sh
idf.py build
```

Copy the build into `dist/` (and its `SHA256SUMS`), then `8-badge-flash.command` (close the USB
bridge first: both need the port). After changing `../../abi/kernel.toml`, run
`python3 scripts/gen_abi.py` (the C header) before building.

The ESP-SR dependency is pinned in `main/idf_component.yml`. Its Jarvis model is
packed by `scripts/pack_wake_model.py` into the app image; flashing it does not
change the partition table or Lua app storage. The detector uses its own worker
and a bounded PCM queue. Screen-off standby keeps the microphone and recognition
powered; explicit power-off disables both. No wake-detection audio is uploaded
until a voice turn starts.

Wake diagnostics report readiness, detections, lost PCM samples, inference cost
and microphone peak level. Voice phase and speaker playback logs trace the
whole request without logging recorded audio. Build the host simulator first,
then run `python3 -m unittest tests.test_wake_word -q` for endpointing, packaging,
screen-off restoration and nonblocking ring checks.
