# Badge ↔ Jarvis server protocol (v1; the kernel's interface: version 4)

WebSocket: `ws://<Mac address>:8765/badge`, or `wss://<host>/badge` for a cloud Jarvis (port 443, TLS; `deploy/vercel/`). The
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
  workers check open sessions every five seconds. Each new handshake checks the shared decision. The badge then reports "Jarvis does not know this badge" and keeps retrying slowly; it
  does not pair again by itself (a device on the network could otherwise make it pair with another
  "Jarvis"). The wearer can reset registration in Settings after confirming Erase key.

## Connecting

1. Within 10 s of connecting, the badge sends `hello`. It names its key by id and never sends it:

   ```json
   {"v":1,"type":"hello","node":"badge","fw":"0.1","abi":3,"caps":["face","battery"],"device":"3f9a0c1d2e4b","cnonce":"<32 hex>","codec":"pcm16"}
   ```

   - `device` is the id from pairing, or `shared` for clients using `server.device_key` from
     `config.toml` (tests). `cnonce` is 16 fresh random bytes, in hex.
   - `caps` lists what the badge has right now: `face`, `battery` (and `script`, below). Jarvis only
     sees the matching tools.
   - `node` names the client: `badge` (`abi/kernel.toml`; a script's signature covers it).
   - On Cloud, a new connection replaces the previous link for the same authenticated badge, which gets
     `error {message: "replaced: …"}` and is closed. The badge then waits a minute before
     connecting again, so two devices with one key do not take turns kicking each other out.
     After a reconnect Jarvis still remembers the conversation.
   - An old `hello` carrying `key` is refused.
   - A badge that runs Lua scripts adds `"script": "<sha256 hex of the script it keeps, or \"\">"`
     (see Badge scripts). Without the field Jarvis sends it no scripts. `"script_note": "<text>"`
     explains a startup pause, for example after a crash. Jarvis then does not send one
     by itself. `"files": {"<name>": "<sha256 hex>", ...}` names the files it keeps (the scripts'
     libraries, below); without the field Jarvis sends it no files. `managed_files` lists modules
     owned by the verified UI package, excluded from individual file sync. Their hashes describe
     the actual effective source. A `state` message updates both fields after a USB UI installation.
2. The server proves it knows the key: `challenge {snonce, proof}` with a fresh `snonce` (32 hex) and
   `proof = HMAC-SHA256(key, "jarvis-server:" + cnonce + ":" + snonce)` as lowercase hex. An unknown
   device gets `error {message: "unknown device"}` instead. The client checks `proof` (constant
   time) and sends nothing more to a server that fails it.
3. The client proves it: `auth {mac}`, `mac = HMAC-SHA256(key, "jarvis-client:" + snonce + ":" + cnonce)`.
   A wrong `mac` gets `error {message: "bad key"}`; either error closes the connection.
4. The server answers `welcome`: `{"session": 3, "tools": ["badge_face", …]}`.
5. The badge may send `state` at any time. Its fields are merged into the session state, e.g. `{"battery": 87}`; the `status_get` tool reads it. A `caps` list in `state` replaces the capabilities.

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
| ← server | `status {phase}` | `listening` / `thinking` / `speaking` / `idle`. The badge changes its face accordingly; `idle` comes only after the audio has played |
| ← server | `transcript {text}` | What was heard |
| ← server | `reply {text}` | One sentence Jarvis is about to say |
| ← server | binary `0x02` + pcm | Audio, paced to playback, at most 0.6 s ahead |
| ← server | `audio_end` | All audio for this turn has been sent |
| ← server | `audio_flush` | Drop audio that has not been played yet |
| ← server | `metrics {…}` | Per-stage latency of this turn (ms) |
| ← server | `error {message}` | Something failed (Jarvis also speaks a short apology) |

## Tool calls

The server sends `cmd`; the badge executes it and answers `ack`. With no ack within 6 s the call counts as failed.

```json
{"v":1,"type":"cmd","id":7,"name":"badge_face","args":{"mood":"happy"}}
{"v":1,"type":"ack","id":7,"ok":true,"result":{"mood":"happy"}}
{"v":1,"type":"ack","id":7,"ok":false,"error":"not available on this badge"}
```

| Tool | Needs cap | Arguments |
| --- | --- | --- |
| `badge_face` | `face` | `mood`: neutral, happy, sad, angry, surprised, sleepy, thinking, love |
| `status_get` | — | Handled by the server: reads `state` |
| `time_now` | — | Handled by the server |

- Commands carry a target value, never a toggle, so a retry is harmless.
- The badge checks a command again and may refuse it; one it does not know is answered
  `ok: false, error: "not available on this badge"`.
- Jarvis's other tools (`badge_show`, `badge_ask`, `badge_program`, `badge_face_style`,
  `badge_permissions`, the standing instructions) run on the Mac and reach the badge as scripts,
  files and `script_msg` (below).

## Gestures

The badge's system shell sees them in its IMU (`badge_scripts/lib/gestures.lua`) and the kernel sends

```json
{"v":1,"type":"gesture","name":"shake"}
```

`name`: `shake`, `tilt_left`, `tilt_right` (held a moment), `tip_forward` (the top edge away from the
user), `tip_back`, `face_down` (laid with the screen to the floor). The badge's script gets the same
names (`on("gesture")`); Jarvis runs the standing instructions on them (`server/jarvis/standing.py`).
Legacy `home` preserves the stored program. Current badges stop the app locally
and send `state.activity` with an empty hash and note `parked`. Local launches
report their hash and note `local app`. Both notes suppress reconnect sync.
Resuming the saved app reports its hash and clears the note.

## Badge scripts

A badge that names `script` in its hello runs one Lua script (sandboxed Lua 5.4; the API is in
`firmware/common/badge_script/include/badge_script.h`, the files in `badge_scripts/`). Jarvis
sends it after `welcome` when the hello's hash is not the hash of its file (`badge_scripts/badge.lua`), and
again whenever the file changes through `POST /api/script`:

```json
{"v":1,"type":"script","name":"badge","code":"on('start', function() face('happy') end)","sig":"<64 hex>"}
```

- `sig = HMAC-SHA256(key, "jarvis-script:" + snonce + ":" + cnonce + ":" + name + ":" + sha256hex(code))`,
  with this connection's handshake nonces: only the server that proved the key can send a
  script, and a captured one does not verify on a later connection. `name` is 1-31 characters.
- `code` is Lua source (never bytecode), at most 128 KiB on ABI 8 (32 KiB on earlier badges); `""` removes the script.
- The badge answers `script_status {name, ok, error?, hash}`. `hash` is what it runs and keeps
  now: after a refusal (a syntax error, an error at the top level) it runs the script it had. It
  keeps the script across restarts and runs it at once.
- ABI 9 delivers shell-routed contact events to apps that register a `finger` handler. Down, move, up and cancel use the app canvas coordinates. System edge gestures stay with the shell.
- ABI 8 allocates receive space in PSRAM on demand and accepts a full-size script even with six-byte JSON escapes. Jarvis checks the smaller wire limit before sending to older firmware.
- `script_msg {data}` (Jarvis → badge): any JSON value for the app's `on("message")`.
- `shell_msg {data}` (Jarvis → badge): for the system shell's `on("message")`: the widgets of
  `badge_show` and `badge_ask` (`{"widget": {...}}`). The shell answers with `script_event`s
  (`widget_closed`, `widget_done`, `ask_answer`, `face_ok`, `face_error`, `shell_started`,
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
  UTF-8 go as `b64` (base64) instead. Empty removes the file. At most 32 KB, 16 files.
- `sig = HMAC-SHA256(key, "jarvis-script:" + snonce + ":" + cnonce + ":file:" + name + ":" + sha256hex(bytes))`:
  like a script's, over `"file:" + name` (a node name has no `:`, so neither can stand for the other).
- The badge answers `file_status {name, ok, error?, hash}` (`hash` `""`: removed). It keeps the
  files in flash (appdata) and in PSRAM. A bounded storage worker completes the durable write before
  acknowledging it; failed writes preserve the old file. Network and audio processing continue.
  Only one upload may be pending; wait for its acknowledgement before sending another. A reply
  from an old connection is discarded after reconnect.
- UI-package modules cannot be replaced through file sync. The badge responds with `managed: true`
  and the effective source hash. Install the entire UI through `scripts/update_badge_ui.py`.
- Jarvis sends the files before the script that uses them, and sends the script again when a
  library changed (a running script keeps the library it loaded).


### Conversation and app continuity

A TLS badge can advertise `conversation_resume: true` in hello. An authenticated Cloud server may include a device-bound encrypted `resume_token` in turn metrics. The badge retains one token in volatile memory and returns it in `auth` after verifying the same host and device identity. A worker restores an authenticated checkpoint when its dialogue sequence is newer than the local sequence. The bounded excerpt covers up to four turns, including answers submitted on the badge. Tool calls and grants never come from this token. Metrics include `history_turns`, the count of prior user messages presented to the conversational model.

A badge advertising `kept_apps: true` accepts signed script names `new@<hash>`, `edit@<hash>`, `save@<hash>` and `reset@<hash>`. The suffix is the expected active source hash or empty for Home. The badge checks it while holding the app-switch lock. New and edited Kept sources carry a stable app ID and title in the first Lua comment. A generated app reports script note `generated`. USB imports retain their local-only permissions. From kernel interface 10, `new@`, `edit@` and `save@` naming a running local app (its hash, note `local app`) stop it and run the new source; the local app stays in Kept with its store. Other names, and `reset@`, are still refused while a local app runs.

With `staged_edits: true`, three additional signed script operations use the same session nonces and storage worker. `catalog` with an empty body returns `apps` containing titles and revision hashes for generated apps in Kept. `source@<revision>` with an empty body returns that exact Kept source. `stage@<revision>` with a generated source checks the original revision, folder and embedded app identity, then atomically stores a pending update on the badge. Its acknowledgement includes the candidate SHA-256 in `staged`. These replies use `script_status` and the original operation name. They leave the active app, commands and grants in place. Acknowledgement means the update survived storage. Startup validation runs when the wearer selects **Apply & open**. Duplicate delivery of the same waiting update succeeds. A different candidate for that base requires applying or discarding the waiting one first.
