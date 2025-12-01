# Deployment

## Local application

Install Python 3.11+, uv, Node.js 22.12+ and FFmpeg/ffprobe with `libmp3lame` support.

```bash
uv sync --locked --all-extras
npm --prefix frontend ci
npm --prefix frontend run build
cp -n .env.example .env
# Configure the provider/model values in .env.
uv run --no-sync doc2podcast doctor
uv run --no-sync doc2podcast serve --host 127.0.0.1 --port 8000
```

The build is served from the Python package. Node is only needed to develop/build the client.
`doctor` checks local prerequisites and configuration presence without contacting providers.
For a built wheel, install its `web,audio` extras and install FFmpeg at the operating-system
level; then run `doc2podcast serve`.

## Configuration

Environment variables override the selected dotenv file. Use
`doc2podcast --env-file /private/path/studio.env serve` for a dedicated configuration file.
Keep that file readable only by the deployment user. Never put provider keys in Vite variables.

| Variable | Purpose |
| --- | --- |
| `GROQ_API_KEY` | Server-side generation/review credential |
| `GROQ_MODEL` | Explicit generation model ID |
| `GROQ_REVIEW_MODEL` | Different independent-review model ID |
| `GROQ_REASONING_EFFORT` | Optional generation model reasoning setting |
| `GROQ_REVIEW_REASONING_EFFORT` | Optional reviewer reasoning setting |
| `ELEVENLABS_API_KEY` | Credential when ElevenLabs is selected |
| `DOC2PODCAST_WEB_TOKEN` | Random workspace access key, at least 24 characters for network serving |
| `DOC2PODCAST_DATA_DIR` | Database and artifact root; default `runs/web` |
| `DOC2PODCAST_SECURE_COOKIES` | `true` for HTTPS; `false` only for a local HTTP deployment |
| `DOC2PODCAST_MAX_QUEUE` | Maximum queued/active jobs; default 8 |
| `DOC2PODCAST_MAX_JOBS` | Workspace job-count limit; default 500 |

The remaining transport budget settings are documented in [.env.example](../.env.example).
Generate an access key with `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
Do not reuse a provider key as the workspace key. Changing the workspace key invalidates
existing sessions. All authorized clients share the same library and deletion privileges.

## Docker Compose

Create/configure `.env`, including `DOC2PODCAST_WEB_TOKEN`, before starting:

```bash
docker compose up --build -d
docker compose logs -f studio
```

Open [localhost:8000](http://localhost:8000) and enter the workspace access key. Compose binds
the published port to loopback and uses a named volume for `/data`. It disables secure cookies
for this local HTTP configuration. The container itself listens on `0.0.0.0`, so the access key
is required even when the host port is loopback-only.

The image includes the built frontend, Python web/audio dependencies, FFmpeg and an HTTP health
check. It runs as UID 10001. A custom bind mount must be writable by that UID; the supplied
named volume initializes permissions from the image. Keep the deployment volume private.
`docker compose down` preserves it; removing the volume deletes all papers and episodes.

For a direct build/run, use the equivalent configuration:

```bash
docker build -t doc2podcast .
docker run --rm --name doc2podcast --env-file .env \
  -e DOC2PODCAST_SECURE_COOKIES=false \
  -p 127.0.0.1:8000:8000 -v doc2podcast-data:/data doc2podcast
```

## HTTPS hosting

Place one application process behind an HTTPS reverse proxy. Keep the application port private,
set `DOC2PODCAST_SECURE_COOKIES=true`, preserve the original `Host` header and forward the
original HTTPS scheme. Configure trusted proxy addresses in Uvicorn's `FORWARDED_ALLOW_IPS`
for the actual proxy network; do not trust forwarded headers from arbitrary direct clients.
Use the same origin for the frontend and API. Cross-origin credential access is not enabled.

Set a proxy upload limit just above 20 MiB for multipart overhead (for example 21 MiB). Allow
byte-range requests for MP3 playback. Provider generation runs in the worker, so submission
requests do not need to remain open for the full episode. TLS certificate provisioning,
firewall access and host updates belong to the deployment environment.

The application is one workspace, not a public anonymous upload service. Use one Uvicorn worker
per data directory. A second process is rejected by a server lock. Place data on local persistent
storage with SQLite locking support, and ensure free disk space for source clips, temporary PCM
and final audio. Queue/job counts bound concurrency and retention count, not total disk use or
provider spending; set provider-side budgets and monitor disk usage for the installation.

## Recovery and retention

Job state is stored in `jobs.sqlite3` with WAL journaling; individual job directories contain
source documents, transcript checkpoints, request caches and audio artifacts. The server resumes
interrupted queued work on restart. Cancellation is cooperative at provider/stage boundaries;
an in-flight provider operation can take up to its configured timeout. Retry preserves matching
validated checkpoints. Changed transcript/voice configuration needs a new audio run, preventing
stale audio from being silently attached to a revised episode.

Delete terminal episodes from the studio to remove their artifacts and cached research text.
Back up the entire data directory with the server stopped, or take a consistent filesystem
snapshot that includes SQLite/WAL and job artifacts. Restore it to a private writable directory
and start one process against that path. Do not publish the data directory or serve it with a
generic static-file server: downloads must go through the authenticated artifact routes.

`GET /api/health` is a process health endpoint, not a provider availability or account-credit
check. Provider failures appear as sanitized job errors. `doc2podcast validate` and
`doc2podcast validate-audio` verify canonical outputs without requesting another generation.
