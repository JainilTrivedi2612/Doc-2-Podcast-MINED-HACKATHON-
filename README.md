# Doc to Podcast

Turn research PDFs into source-linked, multi-speaker podcast episodes. Built from the
MINeD Hackathon 2025 runner-up project, the application includes a React studio, a persistent
job API, evidence-reviewed transcript generation and resumable gTTS/ElevenLabs audio.

## The studio

![Studio](docs/ui/studio.png)

- Upload a paper and shape the episode: host and up to four guests, conversation style, tone,
  audience and a length slider, with a live summary of what will be generated.
- Follow generation step by step (reading, evidence, claims, outline, script, sentence review)
  in a persistent episode library. Cancel work or resume an interrupted job without losing
  validated checkpoints.
- Read the transcript alongside its cited source passages. Each source opens with its page,
  section and the surrounding paragraph, and a review tab summarises the independent
  sentence-level evidence check. The studio asks you to review the transcript before audio.
- Assign an explicit voice to each speaker using gTTS accents or ElevenLabs voice IDs.
- Listen in a custom player with chapters, ±15 s skips, playback speed, a follow-along
  transcript and a mini player that stays on screen; download audio, WebVTT captions, the
  measured timeline, Markdown, JSON or the original PDF.

![Episode](docs/ui/episode.png)

The responsive interface is served by the Python application, with no separate production
frontend server. Original notebook-era scripts are preserved in [legacy/colab](legacy/colab/).

## Run locally

Requirements: Python 3.11+, [uv](https://docs.astral.sh/uv/getting-started/installation/),
Node.js 22.12+ and FFmpeg/ffprobe on `PATH` (including the `libmp3lame` encoder).

```bash
uv sync --locked --all-extras
npm --prefix frontend ci
npm --prefix frontend run build
# For a new checkout; keep an existing .env file if already configured.
cp -n .env.example .env
```

Set `GROQ_API_KEY`, `GROQ_MODEL` and a different `GROQ_REVIEW_MODEL` in your local `.env`.
Use `uv run --no-sync doc2podcast models` to list models available to your account. A Groq
LLaMA model can be selected by its model ID. ElevenLabs additionally requires
`ELEVENLABS_API_KEY`; gTTS needs no API key. Provider/model selection is explicit.

```bash
uv run --no-sync doc2podcast doctor
uv run --no-sync doc2podcast serve
```

Open [localhost:8000](http://localhost:8000). The loopback-only server opens your local
workspace directly. For network access, set a random `DOC2PODCAST_WEB_TOKEN` of at least
24 characters and serve through HTTPS; the browser uses a signed, HttpOnly session cookie.
See [deployment](docs/DEPLOYMENT.md) for Docker, storage, authentication and recovery.

Generation sends extracted research text to Groq; synthesis sends spoken turns to the chosen
speech provider. These operations use the relevant service's quota. Keys remain on the server
and are excluded from job records. Process environment values override `.env`.

## Command-line workflow

The CLI and web worker use the same generation and audio pipelines.

```bash
uv run --no-sync doc2podcast extract paper.pdf --output runs/extraction/paper.json
uv run --no-sync doc2podcast init-config --output episode.json
uv run --no-sync doc2podcast generate paper.pdf --config episode.json \
  --host Alex --guest Sam --guest Riley --minutes 8 --run-dir runs/my-episode
uv run --no-sync doc2podcast inspect runs/my-episode
uv run --no-sync doc2podcast validate runs/my-episode/transcript.json

# Review the transcript, then configure and synthesize its speakers.
uv run --no-sync doc2podcast init-audio-config --provider gtts \
  --transcript runs/my-episode/transcript.json --output speech.json
uv run --no-sync doc2podcast audio-plan runs/my-episode/transcript.json --config speech.json
uv run --no-sync doc2podcast audio runs/my-episode/transcript.json \
  --config speech.json --run-dir runs/my-audio
uv run --no-sync doc2podcast validate-audio runs/my-audio
```

Use `--provider elevenlabs` for its voice template, then replace the per-speaker placeholders
with distinct voice IDs. gTTS assigns English accent domains; accents do not guarantee distinct
voice identities. Example configurations: [gTTS](examples/audio-gtts.json),
[ElevenLabs](examples/audio-elevenlabs.json), [episode](examples/episode.json).

Append `--resume` to the same `generate` or `audio` command after an outage. Resume validates
source/configuration digests and completed artifacts before reuse. Changed inputs require a
new run directory. `generate --audio-config speech.json` also chains transcript generation and
synthesis in one invocation. To use another environment file, place `--env-file /path/to/.env`
before the command. Extraction and completed artifact validation need no provider credentials.

The original, explicitly fictional fixture [sample-paper.pdf](examples/sample-paper.pdf) is
included for local extraction; historical hackathon examples are in [examples/hackathon](examples/hackathon/).

## How grounding and audio work

The pipeline indexes readable PDF passages with page references. Models select existing
source IDs, and the application copies the exact source text into claims. Outlines and dialogue
must satisfy speaker, citation, coverage and word-budget contracts. A different model reviews
every spoken sentence against the paper, with bounded corrections for unsupported claims.
Numbers and percentages must match cited evidence. Cached review records bind to the exact
transcript and source context; edits cannot reuse a stale review.
The writer receives surrounding source passages, and review batches retain preceding dialogue
to check which subject a pronoun refers to. Explicit release/date qualifications must survive
paraphrasing; historically scoped measurements cannot silently become current statistics.

Automatic review establishes additional checks, not a proof of scientific accuracy. Transcripts
retain `review_status: needs_human_review`. The web API binds the user's audio approval to the
current transcript and voice configuration rather than trusting approval metadata in an upload.

Audio uses structured turns, not parsed Markdown. Every speech clip has a request-bound
checkpoint, checksum and byte/duration budget. FFmpeg decodes clips to a consistent mono PCM
format, adds configured pauses, and encodes a single MP3. Caption and transcript timestamps
come from decoded sample counts. Completed audio is validated against its transcript,
configuration, captions, hashes, measured duration and codec before export or reuse.

## Structure

```text
frontend/                  React, TypeScript, Vite; component and browser checks
src/doc2podcast/
  web.py, web_settings.py   authenticated API, bounded uploads, bundled client
  jobs.py                  SQLite job state and background execution
  extraction.py            bounded, page-linked PDF parsing
  models.py, grounding.py   transcript contracts and evidence review
  pipeline.py, providers.py transcript generation and Groq transport
  audio_config.py           provider, voices and synthesis/resource budgets
  audio.py, audio_models.py resumable clips, assembly and timed exports
  speech.py, media.py       gTTS/ElevenLabs transport and bounded FFmpeg processes
  storage.py, rendering.py  atomic checkpoints and Markdown
  cli.py                   installed command-line entry point
  static/                  generated frontend assets, bundled during packaging
tests/                     parser, provider, job API and real codec checks
examples/                  configurations and sample material
legacy/colab/              original scripts, outside the maintained application
docs/                      architecture and deployment
```

Transcript runs contain the extracted paper, evidence claims, outline, checkpoints, JSON and
Markdown. Audio runs contain voice configuration, per-turn checkpoints/clips, `episode.mp3`,
`episode.vtt` and `episode.json`. `manifest.status == completed` marks a finished pipeline run.
The web workspace stores its SQLite database and these artifacts under `DOC2PODCAST_DATA_DIR`
(default `runs/web`). Generated data, credentials and local evaluation reports are gitignored.

Read the [architecture](docs/ARCHITECTURE.md) for state transitions and trust boundaries.

## Development and checks

```bash
uv sync --locked --all-extras
uv run --no-sync ruff check src tests scripts examples/make_sample.py
uv run --no-sync ruff format --check src tests scripts examples/make_sample.py
uv run --no-sync pytest --cov=doc2podcast --cov-fail-under=85
npm --prefix frontend ci
npm --prefix frontend run format:check
npm --prefix frontend test
npm --prefix frontend run build
# Install the browser once, then run the desktop and mobile scenarios.
cd frontend
npx playwright install chromium
npm run test:e2e
cd ..
uv build
```

For frontend development, run the Python server on port 8000 and `npm --prefix frontend run dev`.
The development proxy forwards API requests to the backend; production serves the built client
from the installed package. Build the frontend before `uv build` so wheels contain its assets.

Tests use controlled generation/HTTP fixtures and locally generated media to check contracts,
recovery, MP3 assembly and playback delivery without making provider requests. CI checks
Python 3.11–3.13, the browser interface and release packaging.

## Scope

This is a single authenticated workspace with one background worker and a local SQLite/artifact
store. One server process owns each data directory. It is suitable for a personal installation;
separate accounts, tenant isolation and distributed workers require a different deployment model.

Input is one English, text-based research PDF: at most 20 MiB, 100 pages, 300,000 extracted
characters and 80 chunks. Scanned pages require OCR and fail explicitly. Reading order is
heuristic; dense tables/formulas need careful source review. References and material after the
references boundary are excluded. Episode word targets range from 200 to 12,000, with default
±20% tolerance. Estimated length in the creation form differs from the measured audio duration.

Request, retry, character, byte, duration and queue limits bound work. They are not currency
spending limits or guarantees about a provider's availability, content quality or context window.
