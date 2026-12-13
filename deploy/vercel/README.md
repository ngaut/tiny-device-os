# Jarvis on Vercel

The same server as on the Mac (`server/jarvis`), in a container on Vercel.
The default badge endpoint is `wss://tiny-device-os.vercel.app/badge`.
Set the badge's Cloud host when using a different deployment.

| | On the Mac | On Vercel |
| --- | --- | --- |
| Chat model | OpenAI (`config.toml` [llm]) | the same settings |
| Speech recognition | MLX, local | OpenAI `gpt-transcribe` |
| Speech | MLX (Kokoro), local | OpenAI `gpt-4o-mini-tts`, voice `fable` |
| Admin page | `http://127.0.0.1:8765/`, this Mac only | `https://tiny-device-os.vercel.app/` with admin sign-in |
| Files Jarvis writes | the repo | `/tmp/jarvis` in the container: gone on a restart or deploy |
| Logs | `logs/`, the newest 40 MB | Vercel's runtime logs (and `/tmp/jarvis/logs`) |

Each authenticated badge has its own workspace for apps, grants, face styles and standing instructions. The admin API accepts `?device=<registered-id>` for badge-specific actions. With several badges online, choose one before sending a command.

A fresh container loses its server-side files. The badge retains installed apps and libraries. Firmware supporting conversation resumption also keeps an encrypted excerpt of the last four spoken exchanges in RAM. The excerpt includes on-badge answers. Workers on the same Cloud host accept a newer checkpoint after authentication, including when the badge returns to a worker with older history. Power cycling the badge clears its excerpt. Rotating the admin secret invalidates issued excerpts. Automatic approval is on by default. Approved badges can use paid services.

## Durable badge registration

Connect a private libSQL database to the Vercel Production project. The Turso integration provides `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` (write access). All workers must use the same database. Authorization reads use a writer transaction so the next handshake sees a committed revocation. A running session on another worker is checked every five seconds. Local Jarvis uses an owner-only `devices.sqlite3`. Keep these files, their journals and credentials off Git. [Vercel SQLite integration](https://vercel.com/marketplace/tursocloud/database)

SQLite is the sole source of badge credentials. A fresh database starts empty. Old JSON registrations and environment fingerprints cannot grant access. Previously paired badges need an explicit pairing reset to enroll again. Keep the SQLite database across redeployments.

In Jarvis Admin, **Device access → Require manual approval for new devices** starts off. A new badge can connect immediately. Turn it on to review subsequent registrations under **Pending approval**. A badge needs one connection to receive and save its unique credential. You can then approve it while offline. It can authenticate on its next connection. Switching the setting affects future registrations only. Revoke removes access for that registration, including on reconnect. A badge whose registration is erased can request a new identity.

## Deploying

Connect the project to your Git repository and select `main` as the production branch.
With that integration enabled, **every push to `main` deploys**. Vercel builds
the repository's `Dockerfile` (framework: container; `.dockerignore` leaves out the firmware and tests) and
runs `deploy/vercel/start.sh`, which starts Jarvis with `deploy/vercel/cloud.toml`. A push that changes nothing
the container takes in (the paths `.dockerignore` lets in) is not built: `vercel.json`'s Ignored Build Step
(`deploy/vercel/ignore_build.sh`) compares it with the last deployment, and builds when it cannot tell.

### Staying in the free tier

On Hobby a function instance has 2 GB, and Vercel counts its memory for every hour a request is open:
the free 360 GB-hours a month are about 6 hours of open connection a day. A badge connected around the
clock spends 48 a day. So the badge's Cloud link rests after 2 minutes unused and looks in every 15 minutes
(`protocol/PROTOCOL.md`, Connecting), a refused badge retries after a minute, doubling to an hour, and a
badge Jarvis does not know is refused with HTTP 403 before a WebSocket opens. Firmware older than this keeps
its link open and retries a refusal every minute: update it, or keep that badge on This Mac.

`cloud.toml` is `config.toml`'s [llm], [jarvis], [standing] and [scripts] with the cloud's [server], [asr]
and [tts], and no keys. After changing those sections in `config.toml`:
`python3 deploy/vercel/deploy.py --config`, then commit.

Its secrets are the project's environment variables (Settings, Environment Variables, Production):

| Variable | What |
| --- | --- |
| `JARVIS_LLM_API_KEY` | the OpenAI key: chat, speech recognition and speech |
| `JARVIS_ADMIN_TOKEN` | any long random string; enter it on the sign-in page at `https://tiny-device-os.vercel.app/` |
| `TURSO_DATABASE_URL` | private libSQL database endpoint |
| `TURSO_AUTH_TOKEN` | database write token |

`python3 deploy/vercel/deploy.py --secrets` sets the model key and a new admin token (with `VERCEL_TOKEN` in the
environment, along with `VERCEL_TEAM_ID` and `VERCEL_PROJECT_ID`), without printing the model key; or set them in the dashboard and redeploy. Without
`JARVIS_ADMIN_TOKEN` the admin page answers no one. `deploy.py` alone also deploys this checkout without
Git (uncommitted changes too).

Vercel ends a connection after the function's longest duration; the badge reconnects by itself within
a second or so. With a second instance briefly running then, an admin-page action may answer "the badge is
not online": try again.

The direct deployment CLI reads `VERCEL_TOKEN`, `VERCEL_TEAM_ID` and `VERCEL_PROJECT_ID`
from your shell. `--list` and `--config` work without deployment credentials.
Keep per-machine settings in ignored local files or environment variables.
