# Application architecture

Doc to Podcast serves one private research workspace. A React client calls a FastAPI API;
a persistent SQLite queue feeds one background worker. The worker reuses the same transcript
and audio services as the CLI. The package bundles the production frontend assets.

```mermaid
flowchart TD
    UI[React studio] --> API[Authenticated FastAPI API]
    API --> DB[(SQLite job state)]
    API --> FILES[Private PDF and artifact directories]
    DB --> WORKER[Single background worker]
    WORKER --> PDF[Bounded PDF extraction]
    PDF --> EVIDENCE[Indexed source passages and exact evidence]
    EVIDENCE --> DRAFT[Outline and multi-speaker dialogue]
    DRAFT --> REVIEW[Independent sentence review and bounded revision]
    REVIEW --> TRANSCRIPT[Canonical transcript and Markdown]
    TRANSCRIPT --> APPROVE[Source review and voice approval]
    APPROVE --> SPEECH[gTTS or ElevenLabs per-turn synthesis]
    SPEECH --> CLIPS[Request-bound clip checkpoints]
    CLIPS --> PCM[FFmpeg decode and streamed PCM assembly]
    PCM --> EXPORT[MP3, WebVTT and measured timeline]
    EXPORT --> FILES
    FILES --> API
    API --> PLAYER[Seekable browser playback and downloads]
```

## Client and API

The client contains upload/customization, job progress, episode history, transcript/source
review, speaker voice mapping and playback views. Persistent server state survives refreshes;
the selected episode is addressable by its job ID in the URL. The browser polls while work is
active and does not contain model or speech-provider keys.

| Route | Purpose |
| --- | --- |
| `GET /api/health` | Process health |
| `GET/POST/DELETE /api/session` | Session status, sign-in and sign-out |
| `GET /api/capabilities` | Available configuration and safe readiness flags |
| `GET/POST /api/jobs` | Paginated history and bounded PDF submission |
| `GET/DELETE /api/jobs/{id}` | Job state and terminal-job deletion |
| `GET /api/jobs/{id}/transcript` | Canonical transcript, evidence and review records |
| `POST /api/jobs/{id}/audio` | Approve a transcript/voice assignment and queue audio |
| `POST /api/jobs/{id}/retry` | Resume failed or cancelled work |
| `POST /api/jobs/{id}/cancel` | Request cancellation |
| `GET /api/jobs/{id}/artifacts/{artifact}` | Fixed, authenticated artifact downloads |

Audio files support HTTP range requests for native browser seeking. Artifact routes use
allowlisted names rather than user-provided paths. The API validates completed audio before
serving it. The static client and health/session endpoints are public; workspace operations
require a signed session or bearer token when network access is enabled.

The web app is deliberately a single workspace. Its access key grants access to all research
and episodes. Loopback-only CLI serving permits local access without a key and restricts host
headers. Network binding requires a random access key of at least 24 characters. Session
cookies are HttpOnly, SameSite Strict and secure by default. Same-origin mutation checks,
bounded request bodies before multipart spooling, rate-limited login and a restrictive content
security policy protect the browser boundary. TLS belongs at the reverse proxy.

## Transcript and evidence contracts

PDF chunks retain page numbers, section labels and stable IDs. Extraction bounds input bytes,
pages, characters and chunks; normalizes reference boundaries; and handles common two-column
layouts heuristically. Scanned pages fail explicitly. Table/formula fragments remain in the
paper but obvious flattened fragments are excluded from narration candidates.

Each chunk produces zero to three selections from indexed readable source passages. The
application copies exact passage text into claims; generated free-text evidence is not accepted.
Hierarchical selection chooses existing claim IDs in batches of at most 24 until the outline
context fits. All original claims remain available in the canonical transcript.

Episode targets are split into segment budgets of at most 450 words. The outline must cover
selected claims. Coverage repair assigns omitted existing IDs to a segment with less evidence;
invented IDs fail. Every segment must use the configured speakers, cite assigned claims and
satisfy its word bounds. Invalid generation receives one correction attempt, and non-`stop`
provider finish reasons are rejected.

A different configured model reviews every spoken sentence against original source context
and nearby qualifications. Review batches contain at most six sentences and a byte budget.
Supported verdicts require matching evidence IDs; digit and percentage tokens must appear in
their evidence. Only enumerated neutral transitions can be marked nonfactual. Interpretation,
units, spelled-out numbers and causal meaning also depend on semantic review.
Both writer and reviewer receive surrounding source excerpts to resolve source antecedents.
Review batches include preceding spoken sentences so a pronoun cannot silently change the
subject of an algorithm-specific benchmark. Pronoun subjects require an explicit source noun;
object pronouns remain valid when their referent is named. Inline PDF subsection labels also scope numeric
claims: a benchmark must name the associated component rather than imply a library-wide result.
Explicit numeric release/date qualifications are
checked locally: an otherwise supported verdict that drops them becomes revision feedback.
The same check rejects stale accepted reports during artifact validation. Grounding policy 3
is required for audio; older reports must be regenerated.

Unsupported/uncertain sentences are removed when contracts still hold; otherwise feedback
triggers bounded revisions. Small gaps can use up to three explicitly attributed source quotes,
which are reviewed again. First-person statements are attributed to the authors, and the opening
identifies synthetic presenters. Model reviews bind to a digest of the exact dialogue. Paper
text is treated as untrusted data in prompts, but model checks cannot guarantee factual
entailment or prompt-injection resistance. Human source review remains part of the workflow.

## Jobs, recovery and storage

```mermaid
stateDiagram-v2
    [*] --> uploading
    uploading --> queued
    queued --> generating_transcript
    generating_transcript --> ready
    ready --> queued: approve audio
    queued --> generating_audio
    generating_audio --> completed
    generating_transcript --> failed
    generating_audio --> failed
    queued --> cancelled
    generating_transcript --> cancelled
    generating_audio --> cancelled
    failed --> queued: retry
    cancelled --> queued: retry
    completed --> deleting
    ready --> deleting
    deleting --> [*]
```

SQLite transactions reserve queue capacity and claim work. A bounded thread executor runs one
job at a time; the database records queue/task status, progress, cancellation and sanitized
errors. Interrupted worker tasks return to the queue on restart and use existing validated
checkpoints. Interrupted uploads fail instead of submitting partial files. A data-directory
lock prevents two API processes from owning one workspace. CLI runs have separate OS-backed
per-run locks.

Each generated job ID is an opaque UUID under a private data root. The database contains
configuration and job metadata, never provider keys. PDFs and canonical artifacts stay on disk;
atomic sibling-file replacement and checksums protect completed writes. Job deletion removes
its source, transcript, audio and request cache after the job has stopped. Stop the server or
use a consistent filesystem snapshot before backing up the SQLite database and its artifacts.

Transcript resume fingerprints include source bytes/name, episode configuration, models,
reasoning settings, extraction limits and pipeline version. Transport budgets can change on
resume. Cached requests additionally bind to source context, schema, instructions and token cap.
A modified source/configuration requires a new run. A crash between an external provider request
and its checkpoint can repeat the request; remote billing is not exactly once.

## Audio contracts and assembly

Audio consumes validated structured transcript turns. `audio_plan` rejects missing/stale
independent review, mismatched speakers, placeholder voices and excessive character budgets.
The API separately saves a digest of the current transcript plus voice configuration when the
user acknowledges review. A queued audio task must match that digest. This acknowledgment does
not rewrite the transcript's scientific-review status.

Every turn is keyed by the complete transcript/configuration fingerprint plus its index. A
pending record is persisted before synthesis; speech adapters stream into temporary files and
atomically replace the clip. If interrupted between that write and checkpoint completion, the
worker probes the existing clip before reuse. Completed checkpoints bind byte count, duration
and SHA-256. Corrupt data fails rather than silently triggering another paid request.

Adapters enforce response sizes, retries, per-request timeouts and a total synthesis deadline.
ElevenLabs uses explicit voice IDs and a configured model; gTTS uses explicit English accent
domains. Imports/configuration never issue provider requests. Credentials are sent only to the
chosen provider endpoint and are not persisted in artifacts.

FFprobe validates each MP3's codec, channels and duration. FFmpeg processes allow local
file/pipe protocols, run without a shell and have cancellation/deadline checks. Clips decode
one at a time to mono PCM at the configured sample rate. Assembly streams frames and pauses
into a temporary WAV, rejects silent/constant output, and enforces aggregate byte/duration caps.
A final MP3 encode strips source metadata and validates output codec, size and duration.

Cue positions derive from actual PCM frame counts, including pauses. The final `episode.json`
binds cues, speaker names, voices, sample rate, bitrate, duration and artifact hashes. WebVTT
escapes text. A completed marker is written after MP3/captions/timeline exports. Resume of a
completed episode validates its artifacts without instantiating a speech provider.

## Deployment boundary

A source checkout builds the Vite client into `src/doc2podcast/static` before wheel creation.
The multi-stage Docker build performs that step, installs Python web/audio extras and FFmpeg,
and runs as an unprivileged user. SQLite and media live in a persistent `/data` volume.
No Redis or PostgreSQL service is needed for this single-worker model.

Use one Uvicorn worker and a writable private data directory. Scaling to separate users or
multiple hosts requires account-scoped authorization, shared artifact storage, a distributed
queue and transactional shared state. Those are different deployment contracts, not implied
by binding this personal application to a public interface. See [deployment](DEPLOYMENT.md).
