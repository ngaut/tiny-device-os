# Badge ↔ Jarvis server protocol (v1; the kernel's interface: abi/kernel.toml, version 13)

WebSocket: `ws://<Mac address>:8765/badge`, or `wss://<host>/badge` for a cloud Jarvis (port 443, TLS; `deploy/vercel/`). A paired
badge names its ID in the URL (`/badge?device=<12 hex>`), so a Jarvis that does not know it answers HTTP 403 before
any WebSocket opens (an open connection is what Jarvis Cloud pays for); pending and approved badges, and the
shared key, go on to the handshake. The
message types, the Lua calls and events, the shared names and the limits are listed once, in
`abi/kernel.toml` (the badge kernel's interface): Jarvis reads it (`server/jarvis/protocol.py`), the
firmware's `kernel_abi.h` is made from it (`python3 scripts/gen_abi.py`), and `tests/test_abi.py` fails
when either side drifts. This file explains them. The badge's side is `firmware/ear-voice/main/jarvis/`; its
hello says the interface version (`"abi"`), and Jarvis warns when it is not its own. Over USB the badge's
frames go through `scripts/usb_bridge.py` to the same WebSocket.

## Frames

- **Text frames**: JSON objects with at least `{"v": 1, "type": "..."}`. Anything that is not an object is ignored.
- **Binary frames**: the first byte is the kind, the rest is audio.
  - `0x01` up: microphone.
  - `0x02` down: Jarvis's voice.
- **Audio**: `pcm16`: 16 kHz, mono, 16-bit little-endian, 20 ms per frame (640 bytes). `opus` comes later.

## Finding Jarvis and pairing

- **Discovery**: the badge broadcasts `{"v":1,"type":"discover","node":"badge"}` to UDP port
  8766 (`server.discovery_port`). Jarvis answers the sender with
  `{"v":1,"type":"here","port":8765,"name":"Jarvis"}`. The badge collects every answer (up to 4)
  and tries them in turn: only one that passes the handshake below is used, so a device that
  merely answers discovery gets nothing.
- **Pairing**: a badge without a key sends, as its first WebSocket message,
  `{"v":1,"type":"pair","node":"badge","code":"482913"}`.
  The code is a string of six ASCII digits. The server validates it and immediately makes a key for this
  badge alone, keeps it in the device registry and sends
  `{"type":"paired","device":"<12 hex>","key":"<64 hex>"}`, then closes. The badge stores both and
  connects with `hello`. The admin's auto-approval policy defaults to on. With it off,
  the credential is pending and `hello` returns `error` with message `approval pending`.
  An administrator can approve the stored registration after disconnect. The next
  handshake uses the same ID and key. First pairing trusts the first discovery response.
- **Revoking**: the admin page lists paired badges; Revoke commits a durable denial for the registration ID and closes its local session. Other
  workers check open sessions every five seconds. Each new handshake checks the shared decision. The badge then reports "Jarvis does not know this badge" and keeps retrying slowly (after a minute, then
  doubling to an hour; ten minutes at most while approval is pending; Retry in Settings tries at once); it
  does not pair again by itself (a device on the network could otherwise make it pair with another
  "Jarvis"). The wearer can reset registration in Settings after confirming Erase key.

## Connecting

1. Within 10 s of connecting, the badge sends `hello`. It names its key by id and never sends it:

   ```json
   {"v":1,"type":"hello","node":"badge","fw":"0.1","abi":13,"caps":["battery"],"device":"3f9a0c1d2e4b","cnonce":"<32 hex>"}
   ```

   - `device` is the id from pairing, or `shared` for clients using `server.device_key` from
     `config.toml` (tests). `cnonce` is 16 fresh random bytes, in hex.
   - `caps` lists what the badge has right now: `battery` (and `script`, below). Jarvis only
     sees the matching tools.
   - `node` names the client: `badge` (`abi/kernel.toml`; a script's signature covers it).
   - On Cloud, a new connection replaces the previous link for the same authenticated badge, which gets
     `error {message: "replaced: …"}` and is closed. The badge then waits a minute before
     connecting again, so two devices with one key do not take turns kicking each other out.
     After a reconnect Jarvis still remembers the conversation.
   - `"script": "<sha256 hex of the script it keeps, or \"\">"` (see Badge scripts);
     `"script_note": "<text>"` explains a startup pause, for example after a crash. Jarvis then
     does not send one by itself. `"files": {"<name>": "<sha256 hex>", ...}` names the libraries in
     effect: the system UI release (installed over USB, abi/kernel.toml `system_ui`, never synced)
     and the app libraries Jarvis syncs (below). A `state` message updates `files` after a USB UI
     installation.
2. The server proves it knows the key: `challenge {snonce, proof}` with a fresh `snonce` (32 hex) and
   `proof = HMAC-SHA256(key, "jarvis-server:" + cnonce + ":" + snonce)` as lowercase hex. An unknown
   device gets `error {message: "unknown device"}` instead. The client checks `proof` (constant
   time) and sends nothing more to a server that fails it.
3. The client proves it: `auth {mac}`, `mac = HMAC-SHA256(key, "jarvis-client:" + snonce + ":" + cnonce)`.
   A wrong `mac` gets `error {message: "bad key"}`; either error closes the connection.
4. The server answers `welcome`: `{"session": 3, "tools": ["status_get", …]}`.
5. A Cloud link the badge has not used for 2 minutes (nothing said, sent or received) rests: the badge closes
   it, goes on showing Jarvis online, and connects again the moment it needs Jarvis (a press or wake word,
   an app's request or send, a gesture), keeping the words said while it reconnects, and every 15 minutes
   to look in (what is due, such as a standing instruction, comes then; a look-in rests again after 15 s).
   A local Jarvis link stays open.
6. The badge may send `state` at any time. Its fields are merged into the session state, e.g. `{"battery": 87}`; the `status_get` tool reads it.

The handshake keeps the key off the network and stops impersonation in both directions. It does
not encrypt the connection: audio and text after `welcome` are plain WebSocket, readable by a device
that can intercept the LAN traffic.

## A turn

| Direction | Message | Meaning |
| --- | --- | --- |
| badge → | `turn {action:"start"}` | The user starts talking. Interrupts any reply in progress (the server sends `audio_flush`) |
| badge → | binary `0x01` + pcm | The speech, up to 30 s |
| badge → | `turn {action:"end"}` | Done talking (under 0.25 s counts as an accidental press) |
| badge → | `turn {action:"cancel"}` | Never mind / interrupt |
| badge → | `text {text}` | Typed text (debugging; skips speech recognition) |
| ← server | `status {phase, listen?}` | `listening` / `thinking` / `speaking` / `idle`. The badge changes its face accordingly; `idle` comes only after the audio has played. `listen: true` with `idle`: the model said its spoken reply waits for an answer, so the badge hears the next words without its name (a few seconds) |
| ← server | `transcript {text}` | What was heard |
| ← server | `reply {text}` | One sentence Jarvis is about to say |
| ← server | binary `0x02` + pcm | Audio, paced to playback, at most 0.6 s ahead |
| ← server | `audio_end` | All audio for this turn has been sent |
| ← server | `audio_flush` | Drop audio that has not been played yet |
| ← server | `metrics {…}` | Per-stage latency of this turn (ms) |
| ← server | `error {message}` | Something failed (Jarvis also speaks a short apology) |

## Tool calls

Jarvis carries out its tools on the Mac. `status_get` reads the session's `state`; `time_now` is the
Mac's clock. The tools that change the badge (`badge_show`, `badge_ask`, `badge_program`,
`badge_permissions`, the standing instructions) reach it as scripts, files and
`script_msg` (below). There is no separate command channel.

## Gestures

The badge's system shell sees them in its IMU (`badge_scripts/lib/gestures.lua`) and the kernel sends

```json
{"v":1,"type":"gesture","name":"shake"}
```

`name`: `shake`, `tilt_left`, `tilt_right` (held a moment), `tip_forward` (the top edge away from the
user), `tip_back`, `face_down` (laid with the screen to the floor). The badge's script gets the same
names (`on("gesture")`); Jarvis runs the standing instructions on them (`server/jarvis/standing.py`).
Home stops the app on the badge, which sends `state.activity` with an empty hash and note `parked`.
Local launches report their hash and note `local app`; Jarvis apps report theirs and note `generated`.

## Badge scripts

A badge that names `script` in its hello runs Lua apps (sandboxed Lua 5.4; the API is in
`firmware/common/badge_script/include/badge_script.h`, the libraries in `badge_scripts/lib`). Every
app Jarvis installs is a Kept app: its code starts with `-- jarvis-app <32 hex id> <title>`. Jarvis
sends one when it writes it (the badge_program tool), brings one back (app_restore) or the admin
posts one (`POST /api/script`, which adds the line when the code has none); it never sends one on
connect, since the badge starts the Jarvis app that ran last by itself:

```json
{"v":1,"type":"script","name":"new@<hash of the open app>","code":"-- jarvis-app 0123456789abcdef0123456789abcdef Hello\nlocal ui = use 'ui' ...","sig":"<64 hex>"}
```

- `sig = HMAC-SHA256(key, "jarvis-script:" + snonce + ":" + cnonce + ":" + name + ":" + sha256hex(code))`,
  with this connection's handshake nonces: only the server that proved the key can send a
  script, and a captured one does not verify on a later connection. `name` is 1-31 characters.
- `code` is Lua source (never bytecode), at most 128 KiB; `""` removes the script. The badge
  allocates receive space in PSRAM on demand, so a full-size script fits even with six-byte JSON escapes.
- The badge answers `script_status {name, ok, error?, hash}`. `hash` is what it runs and keeps
  now: after a refusal (a syntax error, an error at the top level) it runs the script it had. It
  keeps the script across restarts and runs it at once.
- Apps that register a `finger` handler get shell-routed contact events. Down, move, up and cancel use the app canvas coordinates. System edge gestures stay with the shell.
- `script_msg {data}` (Jarvis → badge): any JSON value for the app's `on("message")`.
- `shell_msg {data}` (Jarvis → badge): for the system shell's `on("message")`: the widgets of
  `badge_show` and `badge_ask` (`{"widget": {...}}`: `kind` screen, with `rows` or `picture`; ask;
  clear), and what Jarvis is doing while it writes an
  app (`{"caption": "Writing your app…"}`, `""` ends it). The shell answers with `script_event`s
  (`widget_closed`, `widget_done`, `ask_answer`, `shell_started`,
  `shell_error`), and its own `script_call`s have ids from 1048576 up (trusted: no permissions).
- `wifi {ssid, password}` (Jarvis → badge): a network to keep (up to 5, the newest first) and join;
  `ssid` `""` forgets them all. `wifi {forget}` forgets one. From the admin page. The badge's `state`
  carries `wifi`: `{status, ssid, ip, networks, setup}` (status `off`, `searching`, `joining`,
  `connected`, `not here`; `setup` `{name, url}` while its setup hotspot is on). The badge also keeps
  networks picked on its setup hotspot's page (the shell's Wi-Fi setup), without Jarvis.
- `script_event {name, data}` (badge → Jarvis): the script's `send(name, data)` (at most 16 KB of
  JSON). `name` `script_error` carries a run-time error as text; the badge carries on.
- What a script may ask of Jarvis (`script_call`) is decided on the Mac by the permissions its
  script was granted (`server/jarvis/grants.py`); one it lacks is answered
  `script_reply {id, ok: false, error: "not allowed: ..."}`. Nothing changes on the wire.

### Files: the scripts' libraries

A badge whose hello has `files` keeps named files Jarvis sends: the Lua libraries a script loads
with `use("<name>")` (`badge_scripts/lib/<name>.lua`). After `welcome` Jarvis sends each file whose
hash differs from the hello. Missing or empty server files preserve existing badge copies.

```json
{"v":1,"type":"file","name":"motion","data":"-- motion: ...","sig":"<64 hex>"}
```

- `name`: a-z, 0-9 and `_`, starting with a letter, at most 24. `data` is text; bytes that are not
  UTF-8 go as `b64` (base64) instead. Empty removes the file. At most 64 KiB, 32 files (abi/kernel.toml `files`, `file_bytes`).
- `sig = HMAC-SHA256(key, "jarvis-script:" + snonce + ":" + cnonce + ":file:" + name + ":" + sha256hex(bytes))`:
  like a script's, over `"file:" + name` (a node name has no `:`, so neither can stand for the other).
- The badge answers `file_status {name, ok, error?, hash}` (`hash` `""`: removed). It keeps the
  files in flash (appdata) and in PSRAM. A bounded storage worker completes the durable write before
  acknowledging it; failed writes preserve the old file. Network and audio processing continue.
  Only one upload may be pending; wait for its acknowledgement before sending another. A reply
  from an old connection is discarded after reconnect.
- System UI libraries (the names the installed release carries; abi/kernel.toml `system_ui` is
  what the installer sends) are never synced: a file with one of their names is refused. Install the whole UI with `scripts/badge.py ui-install` (`scripts/update_badge_ui.py`).
- Jarvis sends the files before the script that uses them, and sends the script again when a
  library changed (a running script keeps the library it loaded).


### Conversation and app continuity

A TLS badge can advertise `conversation_resume: true` in hello. An authenticated Cloud server may include a device-bound encrypted `resume_token` in turn metrics. The badge retains one token in volatile memory and returns it in `auth` after verifying the same host and device identity. A worker restores an authenticated checkpoint when its dialogue sequence is newer than the local sequence. The bounded excerpt covers up to four turns, including answers submitted on the badge. Tool calls and grants never come from this token. Metrics include `history_turns`, the count of prior user messages presented to the conversational model.

The badge accepts signed script names `new@<hash>` (a new Kept app), `edit@<hash>` (the open Jarvis app, in place: same app ID) and `reset@<hash>` (back Home; the admin's plain `reset` needs no hash). The suffix is the expected active source hash or empty for Home. The badge checks it while holding the app-switch lock, tries the app on (its check) and refuses any other name. A generated app reports script note `generated`. USB imports retain their local-only permissions. `new@` and `edit@` naming a running local app (its hash, note `local app`) stop it and run the new source; the local app stays in Kept with its store. `reset` is refused while a local app runs. After a crash while a Jarvis app ran, the badge does not start it at boot (its tile says Startup paused) until the wearer runs it again.

Three more signed script operations use the same session nonces and storage worker. `catalog` with an empty body returns `apps` containing titles and revision hashes for generated apps in Kept. `source@<revision>` with an empty body returns that exact Kept source. `stage@<revision>` with a generated source checks the original revision, folder and embedded app identity, then atomically stores a pending update on the badge. Its acknowledgement includes the candidate SHA-256 in `staged`. These replies use `script_status` and the original operation name. They leave the active app, commands and grants in place. `tiles` with an empty body returns `apps` for every Kept app, Jarvis's and those from USB or the Inbox: `{title, id, jarvis}`, where `id` is a Jarvis app's revision or another app's content SHA-256 (Inbox and Trash are left out). `open@<id>` with an empty body opens that Kept app as a tap on its tile would (Jarvis's `app_open`: "open my habits"); its `script_status` names the app now running, or the error ("That app is not in Kept."). `catalog` stays Jarvis apps only, since its revisions are the ones `source@` and `stage@` accept. `trash@<id>` with an empty body moves that Kept app to Trash as the Trash button does (refused while it is open: "That app is open: go Home first."); Jarvis sends it only when the wearer asked or agreed (`app_remove`). `data@<id>` with an empty body returns `data`, what that Kept app keeps in its own store, `{key: value}` (a value that is not UTF-8 text reads "(not text)"), for Jarvis to answer from the wearer's own records (`app_data`). `screen` with an empty body returns `screen`, what the running app shows now: `{w, h, rgb565}`, the app's own layer at half size (180 × 180) as base64 of little-endian RGB565, for Jarvis to look at an app it wrote (`server/jarvis/eyes.py`); never the shell's layer, and an error while no app holds the screen ("No app is on the screen.") or the app is a local one (USB, Inbox: the wearer's own). Acknowledgement means the update survived storage. Startup validation runs when the wearer selects **Apply & open**. Duplicate delivery of the same waiting update succeeds. A different candidate for that base requires applying or discarding the waiting one first.
