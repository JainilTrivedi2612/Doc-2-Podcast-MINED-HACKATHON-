# Doc to Podcast

A Python application that converts research PDFs into customizable, source-linked,
multi-speaker podcast transcripts. Developed from the MINeD Hackathon 2025 runner-up project.

The application provides PDF extraction, transcript generation, evidence review and speech
provider configuration through a command-line interface. Original hackathon scripts are
preserved in [legacy/colab](legacy/colab/). The maintained package runs independently of Colab.

## Quick start

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/getting-started/installation/).
The local default is Python 3.12. Extraction/tests need no API key, GPU or FFmpeg.

```bash
uv sync --locked
uv run --no-sync doc2podcast --help
uv run --no-sync doc2podcast extract examples/sample-paper.pdf \
  --output runs/extraction/paper.json
```

The included PDF is original, explicitly fictional test material. Recreate it with
`uv run --no-sync python examples/make_sample.py`. Original hackathon text examples are in
[examples/hackathon](examples/hackathon/), separate from the synthetic testing fixture.

## Live generation

Copy `.env.example` to `.env` and set `GROQ_API_KEY` locally. List account-visible models,
then set `GROQ_MODEL` for generation and a different `GROQ_REVIEW_MODEL` for independent
review. Select accessible text model IDs; no model/provider fallback silently changes them.

```bash
cp .env.example .env
# Edit .env locally to set GROQ_API_KEY before listing models.
uv run --no-sync doc2podcast models
# Set GROQ_MODEL and a different GROQ_REVIEW_MODEL before generation.
uv run --no-sync doc2podcast generate examples/sample-paper.pdf \
  --config examples/episode.json --words 600 --run-dir runs/first-episode
uv run --no-sync doc2podcast inspect runs/first-episode
uv run --no-sync doc2podcast validate runs/first-episode/transcript.json
```

Generation transmits extracted paper text to Groq and uses API quota. Process environment
values override `.env` and are never mutated. To load another dotenv file, put the global
option before the command: `doc2podcast --env-file /path/to/local.env models`.

The model selects IDs from indexed PDF passages; the application copies their exact text
into claims. It cannot manufacture a source quotation or inflate a free-text summary.
A separate model reviews every spoken sentence against original source context. Reviews
must cover every sentence, provide matching source evidence, and preserve numbers and
percentages. Unsupported/uncertain sentences require revision or block export. JSON mode
alone enforces none of these contracts. See [system design](docs/ARCHITECTURE.md) for the review process.

## Configure and resume

```bash
uv run --no-sync doc2podcast init-config --output episode.json
uv run --no-sync doc2podcast generate paper.pdf --config episode.json \
  --host Alex --guest Sam --guest Riley --minutes 8 --run-dir runs/my-episode
# After interruption/outage, repeat the same options with --resume:
uv run --no-sync doc2podcast generate paper.pdf --config episode.json \
  --host Alex --guest Sam --guest Riley --minutes 8 --run-dir runs/my-episode --resume
```

Configure one host, 1-4 guests, ten tones, four audiences, four styles and 200-12,000 target
words. `--words` and `--minutes` are mutually exclusive. Minutes convert to words using
`words_per_minute` (default 145). Estimated duration is not measured audio. Default word
tolerance is ±20%, enforced for every segment and the full transcript. Segment targets
follow quoted evidence volume, sum to the episode target and cap at 450 words. Invalid generation
gets one correction attempt before failure; evidence review allows two revisions per segment.
Modestly short drafts may receive up to three explicitly attributed, not-already-quoted
source passages before independent review. Empty drafts are not padded, and length bounds
remain enforced. This avoids inventing background to satisfy a word target.

Resume reuses validated checkpoints only when the source bytes/filename, episode config,
provider/model, extraction limits and pipeline version match. Changed inputs need a new
run directory. Timeout, retry and request budgets can change on resume. A file lock prevents
simultaneous writers. Completed runs can be inspected/validated without credentials;
the generation command requires provider configuration even when resuming.

## Outputs and layout

```text
src/doc2podcast/
├── models.py            # source, episode, claim and transcript contracts
├── extraction.py        # bounded PDF parsing with page/section provenance
├── providers.py         # provider protocol and Groq transport
├── pipeline.py          # summary, selection, outline and dialogue orchestration
├── storage.py           # atomic artifacts, checkpoints and run locking
├── rendering.py         # readable transcript export
├── config.py            # explicit environment/dotenv loading
├── errors.py            # safe application errors
├── grounding.py         # indexed evidence, sentence coverage, numeric and review checks
├── audio_config.py      # explicit voice mapping and offline configuration planning
├── speech.py            # gTTS and ElevenLabs adapters; no import-time provider calls
└── cli.py               # installed command-line application
tests/                   # real PDFs, controlled generation and mocked HTTP transport
examples/                # sample PDF, config and historical examples
legacy/colab/            # unchanged original scripts, not active application code
docs/                    # system design and original hackathon brief
.github/workflows/ci.yml # lint, tests, coverage and package build
```

Each run contains `manifest.json` (state/usage), `paper.json` (page-linked chunks),
`claims.json` (claims/evidence), `outline.json`, `checkpoints/`, canonical `transcript.json`
and readable `transcript.md`. Consumers should require `manifest.status == completed`.
Run output and `.env` are gitignored; credentials/raw provider errors are not saved.
Generation completion is separate from factual approval: transcripts explicitly carry
`review_status: needs_human_review`, even when automatic evidence review passes.
Review reports bind to the exact dialogue digest. Cached responses also bind to source
context, schema, instructions, model, reasoning options and token cap. Edits cannot silently
reuse an earlier report. Legacy transcripts remain readable but fail the new audio gate.
The CLI's local request cache is `runs/request-cache`; use `--cache-dir` to change it or
`--no-cache` to disable shared reuse. Source selections are revalidated after a hit, and
prepared dialogue cache entries also include the preparation policy version.
Dense table/formula fragments are excluded from narration candidates, without deleting
them from the extracted paper. This is a conservative heuristic, not table interpretation.

## Audio configuration (no live speech required)

Both provider adapters and their configuration are built. The CLI below only writes and
validates configuration: it does not call gTTS/ElevenLabs or generate an MP3.

```bash
uv run --no-sync doc2podcast init-audio-config --provider gtts \
  --transcript runs/my-episode/transcript.json --output speech.json
uv run --no-sync doc2podcast audio-plan runs/my-episode/transcript.json --config speech.json
```

Use `--provider elevenlabs` to write its template, then replace the distinct per-speaker
voice placeholders and set `ELEVENLABS_API_KEY` locally when synthesis is later enabled.
The templates are [gTTS](examples/audio-gtts.json) and
[ElevenLabs](examples/audio-elevenlabs.json). gTTS maps explicit accent domains; those
settings do not guarantee unique voice identities. An audio plan rejects missing/stale
grounding, same-model review, mismatched speakers and excessive character budgets.

`uv sync --extra audio` installs optional gTTS dependencies. Adapter tests use fixtures and
mocked transport only. Live speech quality and MP3 assembly are not verified or provided
by these configuration commands; they remain the next audio implementation step.

Read [system design](docs/ARCHITECTURE.md) for pipeline contracts, storage and application architecture.

## Test and build

```bash
uv sync --locked
uv run --no-sync ruff check src tests scripts examples/make_sample.py
uv run --no-sync ruff format --check src tests scripts examples/make_sample.py
uv run --no-sync pytest --cov=doc2podcast --cov-report=term-missing --cov-fail-under=85
uv build
```

Tests use controlled fixtures and mocked HTTP transport to verify extraction, orchestration,
provider contracts and recovery without external API calls. Generated outputs, evaluation
reports and local development notes belong in the gitignored `runs/` directory.

```bash
docker build -t doc2podcast .
docker run --rm --env-file .env -v "$PWD:/data" doc2podcast \
  generate examples/sample-paper.pdf --config examples/episode.json \
  --words 600 --run-dir runs/container-episode
```

The container is a CLI, not a web server. It runs as UID 10001; Linux bind-mounted output
must be writable by that user.

## Limits

- One English text-based PDF: 20 MiB, 100 pages, 300,000 extracted characters and 80 chunks
  of at most 5,000 characters. Library callers can provide explicit `ExtractionLimits`.
- Scanned/image-only research pages require OCR and are rejected. Blank pages are skipped
  with warnings. Ordinary two-column layouts use a heuristic; tables/equations need review.
- References and all subsequent material are excluded, including appendices after references.
- Evidence quotes must match source text and turns must cite known claims. This proves
  traceability, not factual entailment. Automated evidence review is an additional guard,
  not a proof of accuracy. Human transcript review remains necessary.
- Request/input-byte/output-token/retry caps bound work, not currency spend. Model-specific
  context limits may still reject requests. Live output quality, latency and cost require
  an authenticated test; passing offline tests alone cannot establish them.
- Audio configuration/adapters are implemented; live synthesis and audio assembly remain
  future work alongside OCR, multiple papers, translation, a job API and the frontend.
