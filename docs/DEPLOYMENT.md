# Deployment

## Run on your machine

Install Python 3.11+, uv, Node.js 22.12+ and FFmpeg with ffprobe and `libmp3lame`.

```bash
uv sync --locked --all-extras
npm --prefix frontend ci
npm --prefix frontend run build
cp -n .env.example .env
# Fill in the Groq settings in .env.
uv run --no-sync doc2podcast doctor
uv run --no-sync doc2podcast serve --host 127.0.0.1 --port 8000
```

The Python package serves the built frontend. Node is only needed to build or develop the
frontend. `doctor` checks that the tools and settings are present; it does not call any
provider. If you install from a built wheel, install it with the `web,audio` extras, install
FFmpeg separately, then run `doc2podcast serve`.

## Settings

Environment variables override the env file. To use a specific file, run
`doc2podcast --env-file /path/to/studio.env serve`. Only the user running the server should be
able to read it. Never put API keys in Vite (`VITE_`) variables, because those end up in the
browser.

| Variable | Purpose |
| --- | --- |
| `GROQ_API_KEY` | Groq key for generation and review |
| `GROQ_MODEL` | Model ID used to write the transcript |
| `GROQ_REVIEW_MODEL` | A different model ID used to check it |
| `GROQ_REASONING_EFFORT` | Optional reasoning setting for the writing model |
| `GROQ_REVIEW_REASONING_EFFORT` | Optional reasoning setting for the review model |
| `ELEVENLABS_API_KEY` | Needed only for ElevenLabs voices |
| `DOC2PODCAST_WEB_TOKEN` | Access key, at least 24 random characters, needed for network access |
| `DOC2PODCAST_DATA_DIR` | Where the database and files are stored; default `runs/web` |
| `DOC2PODCAST_SECURE_COOKIES` | `true` for HTTPS; set `false` only for local HTTP |
| `DOC2PODCAST_MAX_QUEUE` | Maximum queued or running jobs; default 8 |
| `DOC2PODCAST_MAX_JOBS` | Maximum stored jobs; default 500 |

Timeout and retry settings are listed in [.env.example](../.env.example). Generate an access
key with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Don't reuse a provider
key as the access key. Changing the access key signs everyone out. Anyone with the key can see
and delete every episode.

## Docker Compose

Create `.env`, including `DOC2PODCAST_WEB_TOKEN`, then run:

```bash
docker compose up --build -d
docker compose logs -f studio
```

Open [localhost:8000](http://localhost:8000) and enter the access key. Compose publishes the
port on localhost only, stores data in a named volume mounted at `/data`, and turns off secure
cookies because it serves plain HTTP. The container listens on `0.0.0.0` internally, so the
access key is still required.

The image contains the built frontend, the Python web and audio dependencies, FFmpeg and a
health check. It runs as UID 10001, so a bind mount must be writable by that user; the named
volume sets this up for you. `docker compose down` keeps the volume. Deleting the volume
deletes all papers and episodes.

Without Compose:

```bash
docker build -t doc2podcast .
docker run --rm --name doc2podcast --env-file .env \
  -e DOC2PODCAST_SECURE_COOKIES=false \
  -p 127.0.0.1:8000:8000 -v doc2podcast-data:/data doc2podcast
```

## HTTPS

Put one server process behind an HTTPS reverse proxy and keep the app's port private. Set
`DOC2PODCAST_SECURE_COOKIES=true`, pass through the original `Host` header and the original
scheme, and set Uvicorn's `FORWARDED_ALLOW_IPS` to your proxy's address only. Serve the
frontend and API from the same origin; cross-origin requests with credentials are not
supported.

Set the proxy's upload limit a little above 20 MiB (for example 21 MiB) and allow range
requests so MP3 seeking works. Generation runs in the background, so upload requests return
quickly. Certificates, firewall rules and OS updates are up to you.

This is a single private workspace, not a public upload service. Run one Uvicorn worker per
data folder; a second process is refused by a lock. Keep the data on local disk that supports
SQLite locking, with enough space for audio clips and temporary files. The queue and job limits
do not cap disk use or provider spending, so set budgets with your providers and watch disk
space.

## Recovery and backups

Jobs are stored in `jobs.sqlite3` (WAL mode). Each job folder holds the PDF, transcript
checkpoints, cached requests and audio files. Queued work resumes when the server restarts.
Cancelling takes effect between steps, so a request already in progress can run until its
timeout. Retrying reuses finished steps that still match. If you change the transcript or
voices, a new audio run is needed, so old audio is never attached to a changed episode.

Deleting a finished episode in the app removes its files and cached text. To back up, stop the
server or take a filesystem snapshot that includes the SQLite and WAL files and the job
folders. To restore, copy them to a private, writable folder and start one server on it. Never
serve the data folder directly; files should only be downloaded through the app.

`GET /api/health` only reports that the server is running. It does not check providers or
account credit. Provider errors appear as job errors. `doc2podcast validate` and
`doc2podcast validate-audio` check saved outputs without generating anything.
