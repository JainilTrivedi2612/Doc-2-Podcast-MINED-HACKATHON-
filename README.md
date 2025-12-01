# Doc to Podcast

Doc to Podcast turns a research paper (PDF) into a podcast episode with several speakers.
Every line of the transcript cites the passage of the paper it is based on. The project
started at the MINeD Hackathon 2025, where it placed second.

It has a web app, a command-line tool, transcript generation through Groq, and audio through
Google TTS (gTTS) or ElevenLabs.

![New episode page](docs/ui/studio.png)

## Features

- Upload a PDF and choose the host, up to four guests, the style, tone, audience and length.
- Watch each generation step in the episode list. You can cancel a job and resume it later
  without redoing finished steps.
- Read the transcript next to its sources. Each source shows the quoted text, its page and
  section, and the paragraph around it.
- A second model checks each spoken sentence against the paper. The Review notes tab shows
  the result. You confirm that you read the transcript before any audio is made.
- Choose a voice for each speaker: a gTTS English accent or an ElevenLabs voice ID.
- Play the episode with chapters, 15-second skips and speed control. The transcript highlights
  the line being spoken.
- Download the MP3, WebVTT captions, the speaker timeline, the transcript (Markdown or JSON)
  or the original PDF.

![Episode page](docs/ui/episode.png)

The Python server also serves the built frontend, so production needs no separate frontend
server. The original hackathon scripts are kept in [legacy/colab](legacy/colab/).

## Run locally

You need Python 3.11+, [uv](https://docs.astral.sh/uv/getting-started/installation/),
Node.js 22.12+ and FFmpeg with ffprobe on your `PATH` (with the `libmp3lame` encoder).

```bash
uv sync --locked --all-extras
npm --prefix frontend ci
npm --prefix frontend run build
cp -n .env.example .env   # skip if you already have a .env
```

In `.env`, set `GROQ_API_KEY`, `GROQ_MODEL` and `GROQ_REVIEW_MODEL`. The review model must be
different from `GROQ_MODEL`. Run `uv run --no-sync doc2podcast models` to see which models your
account can use. ElevenLabs also needs `ELEVENLABS_API_KEY`. gTTS needs no key.

```bash
uv run --no-sync doc2podcast doctor   # checks your setup
uv run --no-sync doc2podcast serve
```

Open [localhost:8000](http://localhost:8000). When the server listens only on localhost, no
sign-in is needed. To allow access from other machines, set `DOC2PODCAST_WEB_TOKEN` to a
random string of at least 24 characters and put the server behind HTTPS.
[Deployment](docs/DEPLOYMENT.md) covers Docker, storage, sign-in and backups.

Generating a transcript sends the extracted paper text to Groq. Generating audio sends the
transcript lines to the speech provider you choose. Both use your quota with that service.
API keys stay on the server and are never saved in job records. Environment variables take
precedence over values in `.env`.

## Command line

The CLI and the web app use the same pipelines.

```bash
uv run --no-sync doc2podcast extract paper.pdf --output runs/extraction/paper.json
uv run --no-sync doc2podcast init-config --output episode.json
uv run --no-sync doc2podcast generate paper.pdf --config episode.json \
  --host Alex --guest Sam --guest Riley --minutes 8 --run-dir runs/my-episode
uv run --no-sync doc2podcast inspect runs/my-episode
uv run --no-sync doc2podcast validate runs/my-episode/transcript.json

# After reading the transcript, set up voices and create the audio.
uv run --no-sync doc2podcast init-audio-config --provider gtts \
  --transcript runs/my-episode/transcript.json --output speech.json
uv run --no-sync doc2podcast audio-plan runs/my-episode/transcript.json --config speech.json
uv run --no-sync doc2podcast audio runs/my-episode/transcript.json \
  --config speech.json --run-dir runs/my-audio
uv run --no-sync doc2podcast validate-audio runs/my-audio
```

For ElevenLabs, use `--provider elevenlabs` and replace the placeholder in the generated file
with a different voice ID for each speaker. gTTS tells speakers apart by English accent, which
does not guarantee they sound different. Example files: [gTTS](examples/audio-gtts.json),
[ElevenLabs](examples/audio-elevenlabs.json), [episode](examples/episode.json).

If a run stops, repeat the same `generate` or `audio` command with `--resume`. Finished steps
are checked and reused. If you change the input or settings, use a new run directory.
`generate --audio-config speech.json` runs transcript and audio generation in one command.
To use a different env file, put `--env-file /path/to/.env` before the command name.
Extraction and validation do not need any API keys.

[examples/sample-paper.pdf](examples/sample-paper.pdf) is a short fictional paper for testing.
The original hackathon outputs are in [examples/hackathon](examples/hackathon/).

## How it works

1. The PDF is split into passages, each with a page number and section.
2. A model picks the passages worth discussing. The app copies their exact text, so quotes
   cannot be invented.
3. A model writes an outline and then the dialogue. The app checks speakers, citations,
   coverage of the chosen passages and word counts.
4. A second model checks every spoken sentence against the paper. Numbers and percentages
   must appear in the cited text. Unsupported sentences are removed or rewritten, within a
   fixed number of attempts. Both models see the passages around each quote, and the reviewer
   sees the preceding lines so it can tell what a pronoun refers to. A date or release
   qualifier in the source (for example "as of 2021") must be kept, so an old measurement is
   not presented as current.
5. The transcript is marked `needs_human_review`. The automated check can miss errors, so a
   person should read it.
6. For audio, each line is synthesized separately and saved. FFmpeg joins the clips with
   pauses into one MP3. Caption timestamps come from the decoded audio, so they match it.

The web app records which transcript and voice settings you approved. If the transcript
changes afterwards, it asks you to review it again.

## Project layout

```text
frontend/                   React, TypeScript and Vite app, with unit and browser tests
src/doc2podcast/
  web.py, web_settings.py   HTTP API, uploads, sign-in, serving the frontend
  jobs.py                   job queue in SQLite and the background worker
  extraction.py             PDF parsing with page numbers
  models.py, grounding.py   transcript data types and the evidence check
  pipeline.py, providers.py transcript generation and the Groq client
  audio_config.py           speech provider, voices and limits
  audio.py, audio_models.py per-line synthesis, joining and exports
  speech.py, media.py       gTTS and ElevenLabs clients, FFmpeg calls
  storage.py, rendering.py  saving files and Markdown export
  cli.py                    command-line entry point
  static/                   built frontend (generated)
tests/                      Python tests
examples/                   sample paper and config files
legacy/colab/               original hackathon scripts
docs/                       architecture and deployment notes
```

A transcript run folder holds the extracted paper, the chosen passages, the outline,
checkpoints, and the transcript as JSON and Markdown. An audio run folder holds the voice
settings, one clip per line, `episode.mp3`, `episode.vtt` and `episode.json`. A run is
finished when `manifest.status` is `completed`. The web app keeps its database and files in
`DOC2PODCAST_DATA_DIR` (default `runs/web`). Generated files and `.env` are gitignored.

See [architecture](docs/ARCHITECTURE.md) for job states and security details.

## Development

```bash
uv sync --locked --all-extras
uv run --no-sync ruff check src tests scripts examples/make_sample.py
uv run --no-sync ruff format --check src tests scripts examples/make_sample.py
uv run --no-sync pytest --cov=doc2podcast --cov-fail-under=85
npm --prefix frontend ci
npm --prefix frontend run format:check
npm --prefix frontend test
npm --prefix frontend run build
cd frontend
npx playwright install chromium   # first time only
npm run test:e2e
cd ..
uv build
```

For frontend work, run the Python server on port 8000 and `npm --prefix frontend run dev`.
The dev server forwards `/api` requests to Python. Build the frontend before `uv build` so the
package includes it.

The tests use fake model responses and locally generated audio, so they make no requests to
Groq, Google or ElevenLabs. CI runs them on Python 3.11, 3.12 and 3.13, plus the browser tests
and a Docker build.

## Limits

- One workspace, one background worker, one server process per data folder. It is meant for
  personal use. Multiple users or servers would need a different design.
- Input: one English, text-based PDF of up to 20 MiB, 100 pages and 300,000 characters.
  Scanned pages need OCR and are rejected. Reading order in multi-column layouts is a best
  guess, and tables and formulas need checking by hand. Everything from the references
  section onward is skipped.
- Episode length: 200 to 12,000 words, within ±20% by default. The length shown before
  generation is an estimate; the audio length is measured after it is made.
- The request, retry, size and queue limits cap how much work a job can do. They are not
  spending limits, so set budgets with your providers too.
