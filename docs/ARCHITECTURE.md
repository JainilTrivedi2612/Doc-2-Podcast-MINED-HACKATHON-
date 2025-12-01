# System design

## Implemented: portable paper to transcript

The application is an installable Python package with a thin CLI. `Pipeline` receives a
provider through a protocol; contracts and orchestration have no Colab, browser or speech
dependency. A future worker calls this pipeline instead of duplicating generation logic.

```mermaid
flowchart TD
    CLI[CLI and configuration] --> PDF[Bounded PDF extraction]
    PDF --> CHUNKS[Page-linked chunks]
    CHUNKS --> MAP[Index readable passages and select source IDs]
    MAP --> QUOTES[Check evidence quotes]
    QUOTES --> SELECT[Hierarchical claim selection]
    SELECT --> OUTLINE[Outline and segment word budgets]
    OUTLINE --> DIALOGUE[Generate bounded multi-speaker dialogue]
    DIALOGUE --> VALIDATE[Validate graph and word counts]
    VALIDATE --> REVIEW[Evidence review and bounded revision]
    REVIEW --> JSON[Canonical JSON transcript]
    JSON --> MD[Readable Markdown export]
    MAP --> CACHE[Atomic per-run checkpoints]
    SELECT --> CACHE
    DIALOGUE --> CACHE
```

Chunks retain page numbers, section labels and stable sequential IDs. Extraction preserves
preamble text and duplicate headings, normalizes reference boundaries, falls back to body
text without recognized headings, and bounds pages/characters/chunks. Common two-column
layouts use column ordering with full-width separators. This is a heuristic, not a general
table/equation parser. Scanned pages fail explicitly when OCR is needed.

Each chunk yields zero to three selections of indexed source passages. The application
copies exact passage text into claims, instead of accepting generated factual summaries.
Obvious flattened tables/formula dumps are excluded from narration candidates; original
chunks remain intact. This conservative heuristic does not interpret tables. Hierarchical
selection only chooses existing IDs; it cannot invent or rewrite evidence. Batches contain
at most 24 claims and reduce until at most 24 remain, bounding outline context. All original
claims remain in the output, even if not selected for the episode.

The configured word target is split into budgets of at most 450 words. The outline must
have exactly that many segments and cover every selected claim. Omitted known IDs are assigned to the segment with least
quoted evidence; invented IDs still fail. This repairs coverage without generating facts. Each segment must use all
configured speakers, cover its assigned claims and meet its word bounds. Final segment
word targets follow the amount of quoted evidence, with a 450-word target cap and
100-word floor for multi-segment episodes; targets still sum exactly to the episode target. The final schema
validates source quotes, graph links, speaker participation, segment budgets and total
length. Invalid output gets one correction attempt. Non-`stop` provider finish reasons are
rejected, including parseable JSON returned at a length cutoff.

A different model reviews every sentence against original source context and nearby
qualifications. Review batches contain at most six sentences and a conservative byte
budget. The reviewer returns cited evidence IDs; the application copies their exact source quotes.
Matching evidence is required for supported verdicts; digit/percentage tokens
must appear in the evidence. Only enumerated neutral transitions can be nonfactual.
Spelled-out numbers, units, causal meaning and interpretation rely on semantic review.

Unsupported/uncertain sentences are removed if the remaining contract still holds;
otherwise the generator receives the rejected draft and specific feedback. Small length
or coverage gaps can use up to three explicitly attributed, readable source quotations.
Repairs are logged and reviewed again, with at most two revisions. First-person research
statements are attributed to the authors. The opening discloses synthetic presenters.
Pipeline version 8 invalidates older run manifests. Readability checks reject obvious
flattened table/formula dumps from narration candidates while retaining original chunks.

Instructions label presenters synthetic, prohibit invented statistics/author impersonation,
and treat paper text as untrusted data. Citation checks establish traceability; they cannot
prove every generated sentence is factually entailed or guarantee prompt-injection resistance.
The reviewer uses a different model ID, but model errors can still be correlated and human
review is required.
Canonical output explicitly carries `review_status: needs_human_review`; completing the
generation pipeline is not approval to publish or synthesize unchecked scientific claims.

## State, recovery and artifacts

```mermaid
stateDiagram-v2
    [*] --> extracting
    extracting --> summarizing
    summarizing --> selecting
    selecting --> outlining
    outlining --> scripting
    scripting --> completed
    scripting --> failed
    scripting --> interrupted
    failed --> extracting: resume
    interrupted --> extracting: resume
    completed --> [*]
```

Failure/interruption may occur at any running stage; representative transitions are shown.
Invalid preflight extraction does not create a manifest. After execution starts, state,
timestamps, configuration, identity, usage and sanitized errors are saved atomically. Files
are flushed and replaced from temporary siblings. An OS-backed lock permits one writer
per run. `manifest.status == completed` is the completion marker for artifact consumers.

Resume fingerprints include source SHA-256/filename, episode configuration, provider/model,
pipeline version, reasoning options and extraction limits. Keys are excluded and never persisted. Transport
budgets can change for recovery. Cached responses are revalidated. Corrupt or mismatched
artifacts fail clearly. Source bytes must remain available for resume. Completed runs can
regenerate Markdown without additional provider requests after validating canonical JSON.

Usage is checkpointed after generation attempts and stage transitions. A hard process/host
crash between a request and its local write can under-record that request or repeat it;
exactly-once remote billing is not claimed. The filesystem store is a local CLI implementation,
not a multi-user job database.

## Provider boundary

Checkpoints bind to the logical request's source/context, schema, instructions, provider,
model, reasoning options and token cap. The CLI can reuse matching validated requests from a local cache at
`runs/request-cache`. Use `--cache-dir` to choose a directory or `--no-cache` to disable it.
Hits are not counted as new API usage. The cache contains derived research text and should
be cleared along with run data when no longer needed. This is a local trusted store, not
a multi-tenant service. Digests detect stale edits, not reviewer authenticity; a future API
must own its review records instead of accepting client-supplied approval metadata.

`Provider` supplies model preflight, structured generation and usage counters. The Groq
adapter uses its OpenAI-compatible API and JSON object mode. Keys go only to the fixed
Groq origin; redirects are not followed. Timeouts, transient retries and cumulative request
caps are explicit. Raw provider error bodies are not printed or persisted. No fallback
silently changes provider/model.

Generation requires `GROQ_MODEL`; `models` discovers account-specific access. LLaMA works
through a configured Groq ID if the account permits it; live availability remains unverified
without credentials. Input-byte caps are conservative guards, not tokenizer-based context
calculations. The provider may still reject model-specific limits.

## Configured audio boundary and planned web application

```mermaid
flowchart LR
    WEB[Future React client] --> API[Future FastAPI job API]
    API --> DB[(Future PostgreSQL)]
    API --> Q[(Future Redis queue)]
    Q --> W[Future worker calling Pipeline]
    W --> FILES[Durable artifacts]
    W --> REVIEW[Transcript review]
    REVIEW --> VOICES[Explicit speaker to voice mapping]
    VOICES --> TTS[Future ElevenLabs or explicit gTTS]
    TTS --> MP3[Future resumable audio assembly]
```

Voice configuration, offline planning and two speech adapters are implemented.
Audio assembly, playback and the HTTP/frontend components are planned extensions.
Integration steps:

1. Evaluate representative research papers for evidence fidelity, repetition, speaker balance,
   length and usage. Store evaluation outputs in the ignored local run directory.
2. Integrate the configured adapters with structured speaker IDs/text. Use explicit
   ElevenLabs voice IDs or gTTS accents. Add audio checkpoints,
   safe temporary files, cancellation and measured output validation. Never parse Markdown
   back into speech turns.
3. Add the persistent job API/queue and storage adapter. Version transcript edits so they
   invalidate downstream audio. Add authorization, retention/deletion and request/spending
   limits before public hosting.
4. Build upload/customization, progress, transcript review, voice previews, playback,
   history and downloads against the real job API.

Proposed endpoints: `POST /v1/jobs`, `GET /v1/jobs/{id}`, `PUT /v1/jobs/{id}/transcript`,
`POST /v1/jobs/{id}/audio`, cancellation/retry and artifact download routes. They are not
working endpoints yet. Local transcript generation does not need Redis/PostgreSQL.

## References

- [Groq structured outputs](https://console.groq.com/docs/structured-outputs)
- [Groq OpenAI compatibility](https://console.groq.com/docs/openai)
- [PyMuPDF reading order](https://pymupdf.readthedocs.io/en/latest/recipes-text.html)
- [uv project locking](https://docs.astral.sh/uv/guides/projects/)
