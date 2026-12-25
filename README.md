# Jarvis on a badge

A small round badge with a touch screen (an ESP32-S3: `firmware/ear-voice/`) is Jarvis's face,
microphone and speaker; Jarvis itself and its speech run on a Mac, its language model in the cloud
(OpenAI). Say “Jarvis” or hold the physical button to talk.
`22-update-from-github.command` updates the checkout from its configured Git remote. Protocol:
`protocol/PROTOCOL.md`.

```
the badge (firmware/ear-voice)
   │  WebSocket :8765 (PCM 16 kHz + JSON, its own key), over Wi-Fi or its USB cable
   ▼
Jarvis server (server/jarvis)
   ├─ ASR ─┐
   ├─ TTS ─┴→ mlx-audio :8001 (Qwen3-ASR-0.6B; Kokoro-82M or Qwen3-TTS)
   └─ LLM  → a cloud service (OpenAI gpt-6-luna; any OpenAI-compatible one)
```

## Running

Double-click in Finder (Terminal opens; output also goes to `logs/`):

| File | What it does |
| --- | --- |
| `0-keep-awake.command` | Keeps the Mac awake and the screen unlocked while its window is open |
| `1-speech-service.command` | ASR + TTS service (the first run downloads the models) |
| `2-self-check.command` | Checks the LLM settings (url, model, key; no request to the paid model) and tests TTS and ASR with latencies → `logs/check.log` |
| `3-jarvis-server.command` | Jarvis server; admin page at http://127.0.0.1:8765/ |
| `27-usb-badge.command` | The badge talks to Jarvis over its USB cable instead of Wi-Fi (no 2.4 GHz network needed); keep it open; the badge's log goes to `logs/badge_usb.log` |
| `7-badge-inspect.command` | Read-only look at the badge on USB: chip, flash, partition table, installed app |
| `8-badge-flash.command` | Writes the badge's firmware (shows the plan, asks, backs up first) |
| `scripts/badge.py` | One command for the badge on USB from a terminal: `status`, `screen`, `tap`, `key`, `logs`, `ui-install`, `app-send`, `inspect`, `flash` (`--help` lists them; see [USB_DEBUG.md](USB_DEBUG.md)) |
| `22-update-from-github.command` | Updates this folder from GitHub (fast-forward only; the first run asks you to sign in to GitHub) |

Or from a terminal:

```bash
scripts/start_audio.sh
scripts/check.sh
scripts/start_jarvis.sh     # -v for debug logging
```

- Needs Python 3.11+ (`uv` preferred). The scripts create their own virtualenvs and reinstall when `requirements.txt` changes.
- The first run creates `config.toml` from `config.defaults.toml` with a random device key (for test clients; the badge gets its own key when it is paired).
- If the TTS service is down, Jarvis falls back to macOS `say` and retries the service after a minute.
- Per-turn latencies go to `logs/turns.jsonl` and the admin page.

## The badge

`firmware/ear-voice/` is a small kernel: it reads the hardware, talks to Jarvis and runs Lua; what the
badge shows and what a press means is the system shell, Lua Jarvis sends (`badge_scripts/lib/shell.lua`),
and what crosses between them is listed once in `abi/kernel.toml`. The badge reaches Jarvis over its
USB cable (`27-usb-badge.command`) or Wi-Fi (up to 5 networks, set on the admin page or, away from the
Mac, on the badge itself: swipe down for Quick Controls, tap Wi-Fi, pick a network, type its password;
discovery by UDP
broadcast, port 8766), or the cloud: Jarvis also runs on Vercel (`deploy/vercel/`, OpenAI's models
for everything). Which one is the badge's choice: Settings → Wi-Fi & Jarvis → Jarvis → **This Mac**
or **Cloud** (it keeps a key for each). Plugged into the Mac, the USB owner (`scripts/usb_broker.py`,
started by Badge Studio, any USB tool or at login) relays both: this Mac's Jarvis, and Cloud through
the Mac's internet with TLS verified on the badge. Unplugged, the badge reaches Cloud on Wi-Fi, or
finds this Mac's Jarvis on the network. The badge registers and then uses the
protocol in `protocol/PROTOCOL.md`: say “Jarvis” or hold the physical key to talk. Details:
`firmware/ear-voice/README.md`.

The flash tool enrolls one Mac account for encrypted USB access. The running
badge rejects other USB clients. Hardware recovery can bypass this protection.
See [USB trust, diagnostics and recovery](USB_DEBUG.md#usb-security-design).

`python tests/test_badge_client.py` builds the badge's firmware for the PC and runs it against this
server.

Jarvis Cloud gives each authenticated badge its own conversation and apps. A reconnect replaces the previous link for that badge. The default Mac configuration serves one badge. What the badge can do comes from its hello (`face`, `battery`; `script` when it
runs Lua), and Jarvis only offers the tools for those.

The badge has a motion sensor. The shell's detectors (`badge_scripts/lib/gestures.lua`) turn a shake,
a tilt to the left or right held a moment, a tip forward or back, and laying it face down into gestures (`shake`, `tilt_left`,
`tilt_right`, `tip_forward`, `tip_back`, `face_down`) for its Lua script and for Jarvis, where
standing instructions can run on them.

### Lua scripts on the badge (no reflashing)

The badge runs one sandboxed Lua 5.4 script that can draw on the screen, play sounds, react to taps,
to the badge being tilted or shaken, to Jarvis's phases and replies, run timers and talk to Jarvis.
Ask Jarvis for a game or a clock to add an app to Kept. A follow-up edit modifies the verified revision of the open app. Each signed app lives in writable storage across restarts, and the one that ran last starts again at boot. `POST /api/script` (local admin) installs code as a Jarvis app the same way. Libraries in `badge_scripts/lib/` are kept on the badge too (sent
when they change; `motion` reads the badge's pose for games), the system shell among them, which runs
beside the script: Jarvis's `badge_show` tool puts a screen it composes for the answer (rows of
`ui` widgets, or a picture of shapes) on the badge at once, with no script. What a script may do through Jarvis (speak, start a
conversation, the internet, new voice commands) is granted by the user (`server/jarvis/grants.py`).
API and limits: `badge_scripts/README.md`.

### Faces are apps

Home shows Jarvis's own face (`facekit`), which reacts while Jarvis listens, thinks and speaks.
Jarvis styles it itself with `badge_face` (`server/jarvis/face.py`): a facekit spec of colours, a
background, eyes, a mouth, motion and how each mood looks, as data checked on the Mac and kept in the
shell's store ("a calmer face", "pink eyes"; reset brings the built-in one back). A face of your own
("a Matrix-style face", "a happy TIDB face") is an app like any other: Jarvis writes it with
`badge_program`, it is kept in Kept, and it can use `facekit` for an animated face with moods,
blinking and the voice.

## Standing instructions: everyday agents without code

Tell Jarvis what to do later or again, and it keeps a standing instruction (`server/jarvis/standing.py`):
"remind me in 20 minutes to stretch", "every morning at 8 tell me the weather", "when I shake the
badge, tell me the time". Each is a trigger (once, daily with weekdays, every N minutes, or an event:
the badge coming online, one of its gestures, or its script sending a named message, `badge:<name>`)
and one sentence. When it is due, the sentence goes to Jarvis as a turn of its own, so it can use
every tool; nothing new runs on the Mac ("Say: ..." is said at once, without the model). Jarvis
manages them with its tools `standing_add` / `standing_list` / `standing_remove` and sees them in its
status note; `GET /api/standing` lists them. They live in `standing.json` (local data). A timed one
waits while the user or Jarvis talks, or while the badge is offline or in `[standing] quiet` hours,
and is skipped if that lasts over 30 minutes; event ones run at most once a minute (the online one
once an hour).

Reminders and alarms do not need Jarvis when they are due. The badge keeps the next 16 times of the
ones with words to show (`badge_scripts/lib/reminders.lua`), up to a week ahead, and rings itself, lighting the
screen, when Jarvis is out of reach or did not take one; it always rings alarms itself, even muted. A
resting badge asks for its link 15 seconds ahead, so Jarvis normally says a reminder in its own voice.
The badge has no clock: after a restart it knows no times until it has reached Jarvis once.

## One event stream, one memory

Each badge workspace has one event stream (`server/jarvis/events.py`): the badge connecting and
disconnecting, its gestures, its apps' `send("<name>")` (`badge:<name>`) and every standing
instruction carried out are published there, with the last 100 kept in memory. Event-triggered
standing instructions are its subscriber, and Jarvis's status note names the last few (never what an
app sent with them).

What Jarvis should hear of unasked and can wait has one inbox (`server/jarvis/inbox.py`): an app it was
writing in the background is ready or did not work, an app it wrote crashed. Each becomes a turn of its
own when the badge is free (online, nobody talking, no question on the screen), so the model decides
what to say and nothing is said over the wearer.

Jarvis looks at what it made (`server/jarvis/eyes.py`; `GET /api/look` shows it without a model): the
turn for a finished background app, and the turn that made or changed an app with a tool, get the
badge's own picture of that app's screen, so Jarvis says what the app shows, not what it meant to
draw, and can fix it. Only the app's layer leaves the badge, the picture goes to the model with that
one turn, and an app that keeps data is looked at only when it is new or the wearer let Jarvis read it.

Jarvis also speaks first (`server/jarvis/initiative.py`): when the wearer picks the badge up after
two hours unused (the shell's `back`) or shakes it with no instruction waiting for a shake, the model
gets the moment as a turn of its own and decides whether anything is worth saying (the habits it
noticed, an interview it heard of); with nothing, it answers `[quiet]` and the badge shows nothing.
Code only gates the cost: never in the quiet hours or while anyone talks, three an hour at most and
15 minutes apart (`[initiative] on = false` turns it off). In a wearer's own turn the model also
judges whether they finished: words that break off mid-thought get `[wait]`, the badge listens on,
and the rest joins them.

It also has one memory, `memory.json` in the workspace (`server/jarvis/memory.py`, `server.memory_file`), in two
namespaces. `user` holds facts about the wearer that Jarvis keeps with `memory_remember` /
`memory_recall` / `memory_forget`, offered only in turns the wearer started, never in one a program or
a standing instruction started; its status note carries a short summary of them (600 characters at
most; not in a program's turn). `apps` is what the badge's apps `remember()` and `recall()`, shared
by them all; Jarvis can read it, the apps never read the user's facts. Writes replace the file
atomically within size limits; an unreadable `memory.json` is never written over.

The conversation itself is kept to a size, and what leaves it is not dropped unread: the model reads
that part once more with its notes so far and writes its notes anew (what the wearer did, decided,
planned, with dates), which then stand at the head of the conversation (`notes` in `memory.json`, 2400
characters at most; one short model call at each cut; `[llm] notes = false` turns it off). "Forget
everything" clears them too. The conversation is also kept on disk (`history.json` beside the memory
file, local data), so restarting Jarvis does not end it.

## Latency

- A live status note (battery, time) goes with each question, so "what is the battery level?" needs
  no tool round.
- The conversation is append-only (the status notes stay in the history), and the history is cut by
  half at once when it reaches `[llm] history_tokens`, not a turn at a time, so each prompt extends
  the last one and the service's prompt cache can reuse it.
- The tools' descriptions go with every turn, so a long format only one tool needs is a guide the
  model reads when it uses that tool (`server/jarvis/guides.py`: the data-app format, the face's parts),
  one extra model step then and about a fifth less to send on every other turn.
- Everything Jarvis says is the model's own words: it gets each tool's result and says what changed or
  what went wrong. When the model already spoke along with a quick action (a card on the screen), no
  second model request is made.

## Security

- The server listens on the LAN (the badge must reach it), so the device key must not be the default: the server refuses to start on the LAN with `change-me`.
- The admin page and `/api` answer localhost only, because they show conversations and can speak for the user. They also refuse unexpected `Host` headers (DNS rebinding) and non-JSON POSTs (cross-site requests). Set `server.admin_from_lan = true` to open them to the LAN.
- Jarvis only gets tools for what the badge reported. The badge re-checks every command.
- The badge gets its own key when it is paired (local `devices.sqlite3`, mode 0600)
  and can be revoked on the admin page. Test clients use `server.device_key` as device `shared`.
- **Jarvis Admin → Device access → Require manual approval for new devices** defaults to off. Turn it on to review new registrations, including while the badge is offline. Revocation blocks that registration. Resetting the badge’s registration creates a new identity subject to the current policy.
- After registration, no key crosses the network. `hello` names the device, the server proves it knows the key
  (`challenge`), then the client proves it (`auth`), both HMAC-SHA256 over fresh nonces
  (`server/jarvis/auth.py`, `protocol/PROTOCOL.md`). A device on the LAN that answers the badge's
  discovery broadcast gets no key and no audio; the badge tries every answer until one proves the
  key. To reset registration, open Settings → Wi-Fi & Jarvis → Advanced → Reset pairing → Erase key.
- Badge scripts (`badge_scripts/`) are signed per connection (only the Jarvis that proved the key,
  no replay), are Lua source only (no bytecode), and run sandboxed: no files, network, keys or
  audio, with memory and instruction limits. What they reach through Jarvis needs a grant.
- Not covered yet: the connection is not encrypted (audio and text after the handshake can be read
  by a device that intercepts LAN traffic); the first pairing trusts the first Jarvis that answers;
  the badge keeps its key in NVS without flash encryption.
- Transcripts and replies are logged in `logs/turns.jsonl` and `logs/jarvis.log`.

## Changing models / voice

In `config.toml`:

- `[llm]`: the language model, any OpenAI-compatible chat service that does tool calls (it is paid
  per request):
  - `url` (`https://api.openai.com/v1`) and `model` (`gpt-6-luna`);
  - the key goes in the environment, never in a file: `export JARVIS_LLM_API_KEY=...` in
    `~/.zprofile`, then a new Terminal window;
  - `max_tokens` (4096; sent as `max_completion_tokens` to api.openai.com, or as `token_field`
    names) and `temperature` (a model that takes only its default gets none, found on the first
    request);
  - `extra`: fields merged into every request; gpt-6-luna needs `reasoning_effort = "none"` to call
    tools in chat completions.

  Speech recognition and synthesis stay local (`1-speech-service.command`).
- `[asr] model`: e.g. `mlx-community/Qwen3-ASR-1.7B-8bit` (more accurate, slower).
- Jarvis speaks English by default and switches to the user's language when spoken to in another
  one (`lang_code = "auto"` lets the TTS follow).
- `[tts] model`, `voice`, `voice_zh`: Kokoro-82M (`bm_george`, and `zm_yunxi` for Chinese), or
  Qwen3-TTS (English: Ryan, Aiden; Mandarin: Vivian, Serena, Uncle_Fu, Dylan, Eric; `instruct` sets
  the speaking style on the 1.7B models).

## Version control

`22-update-from-github.command` updates this checkout from its configured `origin` remote (fast-forward only, so local edits are never overwritten). `.gitignore` keeps private and
generated files out (config.toml, devices.sqlite3, grants.json, standing.json, the badge's
script and its memory, logs, venvs, builds). Keys, passwords and the like never go in the
repository: they live in config.toml or the environment.

## Tests (no models needed)

Use the [review rules](REVIEW.md) when changing badge UI, firmware, synchronization or LLM prompts.

```bash
bash tests/run_all.sh                  # every suite below
bash tests/run_all.sh --changed        # only the jobs covering what changed since HEAD (or --changed main)
.venv/bin/python tests/test_e2e.py     # fake LLM / ASR / TTS + the real server + a fake badge
```

Covers:
- typed and spoken input; English and Mandarin; tool calls; tool calls written into the text; bad arguments (non-object, NaN);
- a face the badge refuses reported honestly; LLM failure (error event + spoken apology);
- barge-in while generating and while the reply is still playing; interrupted exchanges kept in history;
- wrong device key; junk messages; history across reconnects; a newer connection replacing an older one;
- reasoning / Markdown removal; sentence splitting; TTS sample-rate probing; continuous chunked resampling;
- admin guards (cross-site POST, bad JSON, DNS rebinding);
- the badge's firmware built for the PC against the server (`tests/test_badge_client.py`): pairing,
  scripts, libraries, permissions, the IMU and a shake running a standing instruction;
- standing instructions (`tests/test_standing.py`), the event stream and memory
  (`tests/test_memory_events.py`), script permissions (`tests/test_grants.py`),
  the flash tool (`tests/test_badge_tool.py`), and the firmware's host tests (Lua sandbox, stored
  data, motion).

## Layout

```
abi/             kernel.toml: the badge kernel's interface (wire messages, Lua calls and events, names,
                   limits); scripts/gen_abi.py makes the firmware's header from it
firmware/        ear-voice: the badge's kernel (USB or Wi-Fi to Jarvis, two Lua states, safe mode)
                 common/: the hardware (badge_hal, sugarat_imu), the data store (app_data_store), the
                   motion fusion (motion), the Lua sandbox (badge_script, lua: Lua 5.4.7), kernel_abi
badge_scripts/   the badge's Lua: the system shell and libraries (lib/); app versions Jarvis installed (.revisions/, local data)
server/jarvis/   gateway (WebSocket + admin page), turn pipeline, tools, backends (ASR / LLM / TTS), self-check
protocol/        protocol description
tests/           fake services, a fake badge, the test suites
scripts/         start scripts, the flash tool, the USB bridge (*.command are the double-click versions)
```

## Not done yet

- Opus encoding.
- Server-side endpointing (today the badge sends `turn end` when the screen is released).
- Persistent conversation history (it is in memory and lost on restart; lasting facts about the
  user are kept in `memory.json`).
- Echo cancellation / talking over Jarvis.
- Encrypting the badge connection (see Security).
