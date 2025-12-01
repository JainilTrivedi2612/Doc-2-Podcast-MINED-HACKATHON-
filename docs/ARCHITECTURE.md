# Architecture

Doc to Podcast runs as a single workspace. A React app calls a FastAPI server. Jobs are
stored in SQLite and run one at a time by a background worker, which uses the same
transcript and audio code as the CLI. The built frontend ships inside the Python package.

```mermaid
flowchart TD
    UI[React app] --> API[FastAPI server]
    API --> DB[(SQLite jobs)]
    API --> FILES[PDFs and generated files]
    DB --> WORKER[Background worker]
    WORKER --> PDF[PDF extraction]
    PDF --> EVIDENCE[Passages with page numbers]
    EVIDENCE --> DRAFT[Outline and dialogue]
    DRAFT --> REVIEW[Sentence check by a second model]
    REVIEW --> TRANSCRIPT[Transcript JSON and Markdown]
    TRANSCRIPT --> APPROVE[User review and voice choice]
    APPROVE --> SPEECH[gTTS or ElevenLabs, one line at a time]
    SPEECH --> CLIPS[Saved clips]
    CLIPS --> PCM[FFmpeg decode and join]
    PCM --> EXPORT[MP3, WebVTT and timeline]
    EXPORT --> FILES
    FILES --> API
    API --> PLAYER[Playback and downloads]
```

## Frontend and API

The frontend has pages to create an episode, follow its progress, read the transcript and
sources, choose voices and play the audio. All state lives on the server, so a refresh loses
nothing, and the open episode's ID is in the URL. The browser polls while a job is running.
It never sees model or speech API keys.

| Route | Purpose |
| --- | --- |
| `GET /api/health` | Server health |
| `GET/POST/DELETE /api/session` | Session status, sign in, sign out |
| `GET /api/capabilities` | Options and which providers are configured |
| `GET/POST /api/jobs` | List jobs, upload a PDF |
| `GET/DELETE /api/jobs/{id}` | Job status, delete a finished job |
| `GET /api/jobs/{id}/transcript` | Transcript with sources and review results |
| `POST /api/jobs/{id}/audio` | Approve the transcript and voices, queue audio |
| `POST /api/jobs/{id}/retry` | Resume a failed or cancelled job |
| `POST /api/jobs/{id}/cancel` | Cancel a job |
| `GET /api/jobs/{id}/artifacts/{artifact}` | Download a generated file |

Audio downloads support HTTP range requests, so the browser can seek. Downloads are looked
up from a fixed list of names, never from a path in the request. Finished audio is checked
before it is served. The frontend files and the health and session routes are public;
everything else needs a session or a bearer token when the server is reachable from the
network.

There is one workspace and one access key, which gives access to every paper and episode.
When the server listens only on localhost, no key is needed and the `Host` header is
restricted. Listening on a network interface requires a random key of at least 24
characters. Session cookies are HttpOnly, SameSite=Strict and Secure by default. The server
also rejects cross-origin writes, limits request body size before parsing uploads,
rate-limits sign-in and sends a strict Content Security Policy. TLS is handled by a reverse
proxy.

## Transcript generation

Each PDF passage keeps its page number, section name and a stable ID. Extraction limits
file size, pages, characters and passage count, stops at the references section, and makes
a best guess at two-column reading order. Scanned pages are rejected. Table and formula
fragments stay in the extracted text but are not offered for narration.

For each passage, a model picks up to three sentences worth discussing. The app copies the
exact text into a claim, so the model cannot supply its own quote. If there are too many
claims, they are narrowed down in batches of up to 24. All claims stay in the final
transcript file.

The episode is split into segments of at most 450 words. The outline must cover every chosen
claim; a claim it leaves out is added to the segment with the least material, and an unknown
claim ID is an error. Each segment must use the configured speakers, cite its claims and
stay within its word range. A failed attempt gets one retry with the error message, and a
response that was cut off is rejected.

A second model checks every spoken sentence against the passage it cites and the text
around it, in batches of up to six sentences. A sentence counts as supported only if it
points at matching evidence, and any digits or percentages in it must appear in that
evidence. Only a fixed list of transition phrases can be marked as making no claim. The
model is still needed for meaning, units, numbers written as words and cause and effect.

The writer and the reviewer both get the passages around each quote, and each review batch
includes the sentences spoken just before it. A pronoun used as a subject must be backed by a
noun in the source, so "it" cannot quietly switch from one algorithm to another; a pronoun used
as an object is fine when the thing it refers to is named. Subsection labels inside the PDF
also limit numeric claims: a benchmark has to name the component it measured instead of
sounding like a result for the whole library. If the source ties a number to a date or
release, a sentence that drops that qualifier is sent back for revision even if the reviewer
marked it supported. The same check runs when saved reports are validated. Audio requires
grounding policy 3, so older reports have to be regenerated.

Unsupported or uncertain sentences are removed if the segment still meets its rules;
otherwise the segment is rewritten, a limited number of times. A segment that is slightly
too short can be filled with up to three quoted passages, which are checked again. First-
person statements from the paper are attributed to the authors, and the opening line says
the speakers are synthetic. Each review is tied to a hash of the exact dialogue it checked.
Paper text is passed to the models as data, but that does not guarantee they ignore
instructions hidden in it, and it does not prove the transcript is correct. A person still
needs to read it.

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

SQLite transactions reserve queue slots and hand jobs to the worker, which runs one job at a
time. The database stores each job's status, progress, cancel flag and a cleaned-up error
message. If the server stops mid-job, the job goes back into the queue on restart and reuses
its saved checkpoints. An upload that was interrupted fails instead of queuing a partial file.
A lock file stops two servers from using the same data folder. CLI runs have their own
per-run lock.

Job IDs are random UUIDs. The database holds settings and job details, never API keys. PDFs
and generated files are stored on disk and written atomically, with checksums for finished
files. Deleting a finished job removes its PDF, transcript, audio and cached requests. To back
up, stop the server or take a filesystem snapshot that includes the database and the files.

A transcript run can be resumed only if the PDF, file name, episode settings, models,
reasoning settings, extraction limits and pipeline version are unchanged. Timeouts and
retry limits may change between attempts. Cached model responses are also tied to the source
text, schema, prompt and token limit. If the process crashes after a provider request but
before its result is saved, the request may be sent again and billed again.

## Audio

Audio is made from the structured transcript, not from Markdown. Before starting, the app
rejects transcripts with a missing or out-of-date review, speaker mismatches, placeholder
voice IDs or too many characters. When you confirm you have read the transcript, the API
saves a hash of the transcript and voice settings, and the audio job only runs if they still
match. This confirmation does not change the transcript's `needs_human_review` status.

Each line's checkpoint is keyed by the transcript and settings hash plus the line number. The
app records the line as pending, streams the speech response to a temporary file and then
renames it into place. If the process stops in between, the clip is checked before it is
reused. A finished checkpoint records the clip's size, length and SHA-256, and a corrupt clip
causes an error rather than a second paid request.

The speech clients limit response size, retries, time per request and total time. ElevenLabs
uses the voice IDs and model you set; gTTS uses the English accent you pick. Nothing contacts
a provider until synthesis starts, and keys are sent only to the chosen provider and never
written to disk.

ffprobe checks each MP3's codec, channels and length. FFmpeg runs without a shell, can only
read local files and pipes, and can be cancelled. Clips are decoded one at a time to mono PCM
and written with the pauses into a temporary WAV file. Silent output and files over the size
or length limits are rejected. The final MP3 is encoded without the source metadata and
checked again.

Caption times are calculated from the decoded sample counts, including pauses, so they match
the audio. `episode.json` records the cues, speaker names, voices, sample rate, bitrate,
length and file hashes. A completion marker is written after all three exports. Resuming a
finished episode only re-checks these files and does not call the speech provider.

## Deployment

Building from source puts the Vite output in `src/doc2podcast/static` before the wheel is
built. The Docker image does this in a separate stage, installs the web and audio extras and
FFmpeg, and runs as a non-root user. The database and media live in a `/data` volume. Redis or
PostgreSQL are not needed.

Run a single Uvicorn worker with a private, writable data folder. Supporting several users or
servers would need per-user permissions, shared file storage, a shared queue and a shared
database. See [deployment](DEPLOYMENT.md).
