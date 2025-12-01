import { useEffect, useMemo, useRef, useState } from "react";
import {
  activeStates,
  api,
  artifactURL,
  type Capabilities,
  type Job,
  type Timeline,
  type Transcript,
} from "../api";
import {
  audioProgress,
  clock,
  coverIndex,
  minutesLabel,
  relativeTime,
  stateLabel,
  titleCase,
  transcriptStep,
  transcriptSteps,
} from "../lib/format";
import { Avatar, Icon } from "./Icon";
import { Player, type FlatTurn } from "./Player";
import { VoiceSettings } from "./VoiceSettings";

type Tab = "transcript" | "sources" | "review";

const normalize = (text: string) => text.replace(/\s+/g, " ").trim();

export function Episode({
  job,
  caps,
  onChange,
  onDelete,
}: {
  job: Job;
  caps: Capabilities;
  onChange: (job: Job) => Promise<void>;
  onDelete: () => Promise<void>;
}) {
  const [transcript, setTranscript] = useState<Transcript | null>(null),
    [error, setError] = useState("");
  const [tab, setTab] = useState<Tab>("transcript");
  const [claimId, setClaimId] = useState<string | null>(null),
    [timeline, setTimeline] = useState<Timeline | null>(null);
  const [playingCue, setPlayingCue] = useState(-1),
    [busy, setBusy] = useState(false);
  const [follow, setFollow] = useState(true);
  const [confirming, setConfirming] = useState(false);
  const [sourceQuery, setSourceQuery] = useState("");
  const audio = useRef<HTMLAudioElement>(null);

  useEffect(() => {
    if (!job.transcript_stats) return;
    const controller = new AbortController();
    api<Transcript>(`/jobs/${job.id}/transcript`, { signal: controller.signal })
      .then(setTranscript)
      .catch((e) => {
        if (e.name !== "AbortError") setError(e.message);
      });
    return () => controller.abort();
  }, [job.id, !!job.transcript_stats]);

  useEffect(() => {
    if (!job.audio_stats) return;
    const controller = new AbortController();
    api<Timeline>(`/jobs/${job.id}/artifacts/timeline`, {
      signal: controller.signal,
    })
      .then(setTimeline)
      .catch((e) => {
        if (e.name !== "AbortError") setError(e.message);
      });
    return () => controller.abort();
  }, [job.id, !!job.audio_stats]);

  // Keep the spoken line in view while following along.
  useEffect(() => {
    if (!follow || playingCue < 0 || tab !== "transcript") return;
    document
      .getElementById(`turn-${playingCue}`)
      ?.scrollIntoView?.({ block: "center", behavior: "smooth" });
  }, [playingCue, follow, tab]);

  const perform = async (action: string) => {
    setBusy(true);
    setError("");
    try {
      await onChange(
        await api<Job>(`/jobs/${job.id}/${action}`, { method: "POST" }),
      );
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const isActive = activeStates.has(job.state);
  const speakers = useMemo(
    () =>
      new Map(
        transcript?.speakers.map((speaker, i) => [
          speaker.id,
          { ...speaker, index: i },
        ]),
      ),
    [transcript],
  );
  const claimNumber = useMemo(
    () => new Map(transcript?.claims.map((c, i) => [c.id, i + 1])),
    [transcript],
  );
  const chunks = useMemo(
    () => new Map(transcript?.paper.chunks.map((c) => [c.id, c])),
    [transcript],
  );
  const flat: FlatTurn[] = useMemo(() => {
    const out: FlatTurn[] = [];
    transcript?.segments.forEach((segment, s) =>
      segment.turns.forEach((turn) => {
        const speaker = speakers.get(turn.speaker_id);
        out.push({
          number: out.length,
          segment: s,
          speakerName: speaker?.name ?? turn.speaker_id,
          speakerIndex: speaker?.index ?? 0,
          text: turn.text,
          claimIds: turn.claim_ids,
        });
      }),
    );
    return out;
  }, [transcript, speakers]);
  const cited = useMemo(
    () =>
      new Set(
        transcript?.segments.flatMap((segment) =>
          segment.turns.flatMap((turn) => turn.claim_ids),
        ),
      ),
    [transcript],
  );
  const review = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const check of transcript?.grounding_checks ?? [])
      for (const v of check.verdicts)
        counts[v.verdict] = (counts[v.verdict] ?? 0) + 1;
    return counts;
  }, [transcript]);
  const reviewer = transcript?.grounding_checks?.[0];

  const claim = transcript?.claims.find((c) => c.id === claimId);
  const source = claim ? chunks.get(claim.source_id) : undefined;
  const citingTurns = claim
    ? flat.filter((t) => t.claimIds.includes(claim.id))
    : [];

  const seekTo = (number: number) => {
    const cue = timeline?.cues[number];
    if (!cue || !audio.current) return;
    audio.current.currentTime = cue.start_seconds;
    audio.current.play().catch((error: unknown) => {
      // A newer seek or pause interrupted this play request; nothing to report.
      if (error instanceof DOMException && error.name === "AbortError") return;
      setError("Press play on the audio player to start listening.");
    });
  };

  const stats = [
    job.audio_stats && {
      icon: "clock" as const,
      value: clock(job.audio_stats.duration_seconds),
      label: "listening time",
    },
    !job.audio_stats &&
      job.transcript_stats && {
        icon: "clock" as const,
        value: minutesLabel(job.transcript_stats.estimated_minutes),
        label: "estimated",
      },
    job.transcript_stats && {
      icon: "file" as const,
      value: job.transcript_stats.words.toLocaleString(),
      label: "spoken words",
    },
    job.transcript_stats && {
      icon: "users" as const,
      value: String(job.transcript_stats.speakers),
      label: "speakers",
    },
    transcript && {
      icon: "book" as const,
      value: String(cited.size),
      label: `sources · ${transcript.paper.page_count} pages`,
    },
  ].filter(Boolean) as { icon: "clock"; value: string; label: string }[];

  let turnIndex = -1;
  const query = sourceQuery.trim().toLowerCase();

  return (
    <article className="episode-page">
      <header className="episode-header">
        <div className={`large-cover cover-${coverIndex(job.id)}`}>
          <Icon name="headphones" />
          <span>Research in conversation</span>
        </div>
        <div className="episode-heading">
          <span className="eyebrow">
            {job.filename} · {relativeTime(job.created_at)}
          </span>
          <h1>{job.title}</h1>
          <div className="episode-badges">
            <span className={`state-pill ${job.state}`}>
              <i className={`status-dot ${job.state}`} />
              {stateLabel(job.state)}
            </span>
            {transcript && (
              <span className="state-pill neutral">
                {titleCase(transcript.config.style)} ·{" "}
                {titleCase(transcript.config.tone)} · for{" "}
                {transcript.config.audience}
              </span>
            )}
            {transcript && (
              <span
                className="state-pill caution"
                title="Automated checks do not approve factual accuracy."
              >
                <Icon name="shield" />
                Needs human review
              </span>
            )}
          </div>
          {stats.length > 0 && (
            <dl className="stat-row">
              {stats.map((s) => (
                <div key={s.label}>
                  <dt>
                    <Icon name={s.icon} />
                    {s.label}
                  </dt>
                  <dd>{s.value}</dd>
                </div>
              ))}
            </dl>
          )}
        </div>
        <div className="episode-actions">
          {transcript && (
            <details className="menu">
              <summary className="secondary-button small">
                <Icon name="download" />
                Export
              </summary>
              <div className="menu-panel" role="menu">
                <a
                  role="menuitem"
                  href={artifactURL(job.id, "transcript")}
                  download
                >
                  Transcript (Markdown)
                </a>
                <a
                  role="menuitem"
                  href={artifactURL(job.id, "transcript_json")}
                  download
                >
                  Transcript (JSON)
                </a>
                <a
                  role="menuitem"
                  href={artifactURL(job.id, "source")}
                  download
                >
                  Original paper (PDF)
                </a>
                {job.audio_stats && (
                  <>
                    <a
                      role="menuitem"
                      href={artifactURL(job.id, "audio")}
                      download
                    >
                      Episode audio (MP3)
                    </a>
                    <a
                      role="menuitem"
                      href={artifactURL(job.id, "captions")}
                      download
                    >
                      Captions (WebVTT)
                    </a>
                  </>
                )}
              </div>
            </details>
          )}
          {!isActive && (
            <button
              className="icon-button danger"
              aria-label="Delete episode"
              title="Delete episode"
              onClick={() => setConfirming(true)}
            >
              <Icon name="trash" />
            </button>
          )}
        </div>
      </header>

      {error && (
        <p className="form-error banner" role="alert">
          <Icon name="alert" />
          {error}
        </p>
      )}

      {isActive && (
        <ProgressCard
          job={job}
          busy={busy}
          onCancel={() => perform("cancel")}
        />
      )}

      {["failed", "cancelled"].includes(job.state) && (
        <section className={`stopped-card ${job.state}`} role="alert">
          <span className="stopped-icon">
            <Icon name={job.state === "cancelled" ? "pause" : "alert"} />
          </span>
          <div>
            <h3>
              {job.state === "cancelled"
                ? "Paused on your terms."
                : job.task === "audio"
                  ? "The recording stopped partway."
                  : "This transcript needs another try."}
            </h3>
            <p>
              {job.error ||
                "Completed steps are saved. Resume whenever you are ready."}
            </p>
            <small>
              Resuming reuses every saved checkpoint, so finished work isn’t
              repeated.
            </small>
          </div>
          <button
            className="primary-button"
            disabled={busy}
            onClick={() => perform("retry")}
          >
            <Icon name="refresh" />
            Resume {job.task === "audio" ? "recording" : "generation"}
          </button>
        </section>
      )}

      {job.audio_stats && transcript && (
        <Player
          job={job}
          audio={audio}
          timeline={timeline}
          turns={flat}
          segments={transcript.segments.map((s) => s.title)}
          playingCue={playingCue}
          onCue={setPlayingCue}
          onPlay={() => setError("")}
        />
      )}

      {job.transcript_stats && !transcript && !error && (
        <div className="skeleton" role="status" aria-label="Loading transcript">
          <span className="skeleton-block" />
          <span className="skeleton-block short" />
        </div>
      )}

      {transcript && (
        <>
          <div className="transcript-toolbar">
            <div className="tabs" role="tablist" aria-label="Episode content">
              <button
                role="tab"
                aria-selected={tab === "transcript"}
                onClick={() => setTab("transcript")}
              >
                Transcript
                <span>{transcript.word_count.toLocaleString()} words</span>
              </button>
              <button
                role="tab"
                aria-selected={tab === "sources"}
                onClick={() => setTab("sources")}
              >
                Source evidence<span>{cited.size}</span>
              </button>
              <button
                role="tab"
                aria-selected={tab === "review"}
                onClick={() => setTab("review")}
              >
                Review notes
                <span>{(transcript.warnings ?? []).length}</span>
              </button>
            </div>
            {tab === "transcript" && timeline && (
              <label className="toggle">
                <input
                  type="checkbox"
                  checked={follow}
                  onChange={(e) => setFollow(e.target.checked)}
                />
                <span aria-hidden="true" />
                Follow along
              </label>
            )}
          </div>

          <div className={`review-layout ${claim ? "with-evidence" : ""}`}>
            {tab === "transcript" && transcript.segments.length > 1 && (
              <nav className="chapter-rail" aria-label="Segments">
                <span className="eyebrow">Segments</span>
                {transcript.segments.map((segment, s) => {
                  const first = flat.find((t) => t.segment === s);
                  const cue = first && timeline?.cues[first.number];
                  const current = flat[playingCue]?.segment === s;
                  return (
                    <a
                      key={s}
                      href={`#segment-${s}`}
                      className={current ? "current" : ""}
                    >
                      <span>{String(s + 1).padStart(2, "0")}</span>
                      <strong>{segment.title}</strong>
                      {cue && <small>{clock(cue.start_seconds)}</small>}
                    </a>
                  );
                })}
              </nav>
            )}

            <section
              className="transcript-card"
              role="tabpanel"
              aria-label={
                tab === "transcript"
                  ? "Podcast transcript"
                  : tab === "sources"
                    ? "Source evidence"
                    : "Review notes"
              }
            >
              {tab === "transcript" && (
                <>
                  <p className="transcript-intro">
                    <Icon name="sparkle" />
                    Synthetic presenters discussing the paper. Select a source
                    chip to see the exact passage it came from
                    {timeline ? ", or a timestamp to jump there" : ""}.
                  </p>
                  {transcript.segments.map((segment, segmentIndex) => (
                    <section
                      className="segment"
                      key={segmentIndex}
                      id={`segment-${segmentIndex}`}
                    >
                      <h3>
                        <span>{String(segmentIndex + 1).padStart(2, "0")}</span>
                        {segment.title}
                      </h3>
                      {segment.turns.map((turn, index) => {
                        const number = ++turnIndex;
                        const speaker = speakers.get(turn.speaker_id);
                        const cue = timeline?.cues[number];
                        const live = playingCue === number;
                        return (
                          <div
                            id={`turn-${number}`}
                            className={`transcript-turn ${live ? "currently-playing" : ""} ${
                              claimId && turn.claim_ids.includes(claimId)
                                ? "cites-selected"
                                : ""
                            }`}
                            key={index}
                          >
                            <Avatar
                              name={speaker?.name ?? "?"}
                              index={speaker?.index ?? 0}
                              speaking={live}
                            />
                            <div className="turn-body">
                              <div className="turn-heading">
                                <strong>{speaker?.name}</strong>
                                <small>{speaker?.role}</small>
                                {cue && (
                                  <button
                                    className="timestamp-button"
                                    aria-label={`Play from ${clock(cue.start_seconds)}`}
                                    onClick={() => seekTo(number)}
                                  >
                                    <Icon name="play" />
                                    {clock(cue.start_seconds)}
                                  </button>
                                )}
                              </div>
                              <p>{turn.text}</p>
                              <div className="citation-row">
                                {turn.claim_ids.map((id) => {
                                  const n = claimNumber.get(id) ?? 0;
                                  const c = transcript.claims[n - 1];
                                  const page =
                                    c && chunks.get(c.source_id)?.page;
                                  return (
                                    <button
                                      className={
                                        claimId === id
                                          ? "citation selected"
                                          : "citation"
                                      }
                                      key={id}
                                      aria-pressed={claimId === id}
                                      onClick={() =>
                                        setClaimId(claimId === id ? null : id)
                                      }
                                      aria-label={`View source ${n}`}
                                    >
                                      <Icon name="book" />
                                      Source {n}
                                      {page ? <small>p. {page}</small> : null}
                                    </button>
                                  );
                                })}
                              </div>
                            </div>
                          </div>
                        );
                      })}
                    </section>
                  ))}
                </>
              )}

              {tab === "sources" && (
                <>
                  <div className="sources-head">
                    <p className="transcript-intro">
                      <Icon name="book" />
                      Exact quotations from {transcript.paper.filename} for
                      every claim cited in this conversation.
                    </p>
                    <label className="library-search inline">
                      <Icon name="search" />
                      <input
                        aria-label="Filter sources"
                        placeholder="Filter sources"
                        value={sourceQuery}
                        onChange={(e) => setSourceQuery(e.target.value)}
                      />
                    </label>
                  </div>
                  <div className="source-list">
                    {transcript.claims
                      .filter((c) => cited.has(c.id))
                      .filter(
                        (c) =>
                          !query ||
                          c.quote.toLowerCase().includes(query) ||
                          chunks
                            .get(c.source_id)
                            ?.section.toLowerCase()
                            .includes(query),
                      )
                      .map((c) => {
                        const chunk = chunks.get(c.source_id);
                        return (
                          <button
                            className={`source-card ${claimId === c.id ? "selected" : ""}`}
                            key={c.id}
                            onClick={() => setClaimId(c.id)}
                          >
                            <span className="source-page">
                              <b>Source {claimNumber.get(c.id)}</b>
                              Page {chunk?.page} · {chunk?.section}
                            </span>
                            <blockquote>{c.quote}</blockquote>
                          </button>
                        );
                      })}
                  </div>
                  <a
                    className="text-button"
                    href={artifactURL(job.id, "source")}
                    download
                  >
                    <Icon name="download" />
                    Download source PDF
                  </a>
                </>
              )}

              {tab === "review" && (
                <div className="review-notes">
                  <div className="review-hero">
                    <span className="review-icon">
                      <Icon name="shield" />
                    </span>
                    <div>
                      <h3>Automated evidence review</h3>
                      <p>
                        {reviewer
                          ? `An independent model (${reviewer.model}) checked every spoken sentence against the source.`
                          : "This transcript predates sentence-level review."}{" "}
                        It flags problems but can’t approve accuracy, so please
                        read the transcript before publishing.
                      </p>
                    </div>
                  </div>
                  {reviewer && (
                    <dl className="review-stats">
                      <div className="ok">
                        <dt>Supported by a source</dt>
                        <dd>{review.supported ?? 0}</dd>
                      </div>
                      <div>
                        <dt>Connecting lines (no claim)</dt>
                        <dd>{review.nonfactual ?? 0}</dd>
                      </div>
                      <div
                        className={
                          (review.uncertain ?? 0) + (review.unsupported ?? 0)
                            ? "warn"
                            : ""
                        }
                      >
                        <dt>Uncertain or unsupported</dt>
                        <dd>
                          {(review.uncertain ?? 0) + (review.unsupported ?? 0)}
                        </dd>
                      </div>
                    </dl>
                  )}
                  {(transcript.warnings ?? []).length > 0 && (
                    <>
                      <h4>Notes from generation</h4>
                      <ul className="warning-list">
                        {transcript.warnings!.map((w, i) => (
                          <li key={i}>{w}</li>
                        ))}
                      </ul>
                    </>
                  )}
                  <p className="fine-print">
                    Written by {transcript.provider} / {transcript.model}.
                  </p>
                </div>
              )}
            </section>

            {claim && (
              <aside
                className="evidence-panel"
                aria-label="Source evidence panel"
              >
                <div className="evidence-head">
                  <span className="eyebrow">
                    Source {claimNumber.get(claim.id)}
                  </span>
                  <button
                    className="icon-button"
                    aria-label="Close source evidence"
                    onClick={() => setClaimId(null)}
                  >
                    <Icon name="close" />
                  </button>
                </div>
                <span className="source-page">
                  Page {source?.page} · {source?.section}
                </span>
                <blockquote>{claim.quote}</blockquote>
                {source &&
                  normalize(source.text).length >
                    normalize(claim.quote).length + 20 && (
                    <Context text={source.text} quote={claim.quote} />
                  )}
                <p className="evidence-note">
                  Exact quotation from {job.filename}
                  {citingTurns.length > 0 &&
                    `, cited in ${citingTurns.length} ${citingTurns.length === 1 ? "line" : "lines"}`}
                  .
                </p>
                {timeline && citingTurns.length > 0 && (
                  <div className="cited-in">
                    {citingTurns.slice(0, 6).map((t) => (
                      <button
                        key={t.number}
                        className="chip"
                        onClick={() => seekTo(t.number)}
                      >
                        <Icon name="play" />
                        {t.speakerName}{" "}
                        <small>
                          {clock(timeline.cues[t.number]?.start_seconds ?? 0)}
                        </small>
                      </button>
                    ))}
                  </div>
                )}
                <a
                  className="text-button"
                  href={artifactURL(job.id, "source")}
                  download
                >
                  <Icon name="download" />
                  Download the paper
                </a>
              </aside>
            )}
          </div>

          {!isActive && !job.audio_config && !job.audio_stats && (
            <VoiceSettings
              transcript={transcript}
              caps={caps}
              onCreate={async (values) => {
                await onChange(
                  await api<Job>(`/jobs/${job.id}/audio`, {
                    method: "POST",
                    body: JSON.stringify(values),
                  }),
                );
              }}
            />
          )}
        </>
      )}

      {confirming && (
        <div className="dialog-scrim" role="presentation">
          <div
            className="dialog"
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="delete-title"
          >
            <h2 id="delete-title">Delete “{job.title}”?</h2>
            <p>
              This removes the uploaded paper, transcript, checkpoints and any
              audio. It can’t be undone.
            </p>
            <div className="dialog-actions">
              <button
                className="secondary-button"
                autoFocus
                onClick={() => setConfirming(false)}
              >
                Keep episode
              </button>
              <button
                className="primary-button danger"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  try {
                    await api(`/jobs/${job.id}`, { method: "DELETE" });
                    await onDelete();
                  } catch (e) {
                    setError((e as Error).message);
                    setConfirming(false);
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                <Icon name="trash" />
                Delete episode
              </button>
            </div>
          </div>
        </div>
      )}
    </article>
  );
}

function Context({ text, quote }: { text: string; quote: string }) {
  const body = normalize(text);
  const target = normalize(quote);
  const at = body.indexOf(target);
  if (at < 0) return null;
  const start = Math.max(0, at - 280);
  const end = Math.min(body.length, at + target.length + 280);
  return (
    <div className="context">
      <span className="eyebrow">In context</span>
      <p>
        {start > 0 && "… "}
        {body.slice(start, at)}
        <mark>{body.slice(at, at + target.length)}</mark>
        {body.slice(at + target.length, end)}
        {end < body.length && " …"}
      </p>
    </div>
  );
}

function ProgressCard({
  job,
  busy,
  onCancel,
}: {
  job: Job;
  busy: boolean;
  onCancel: () => void;
}) {
  const audio = job.task === "audio";
  const step = transcriptStep(job.stage);
  const fraction = audioProgress(job);
  return (
    <section className="progress-card" role="status">
      <div className="progress-head">
        <span className="loading-ring" aria-hidden="true" />
        <div>
          <h3>
            {job.cancel_requested
              ? "Stopping at a safe checkpoint…"
              : job.state === "queued"
                ? "Waiting for a free worker…"
                : audio
                  ? "Giving your conversation a voice…"
                  : "Turning the paper into a conversation…"}
          </h3>
          <p>
            {audio
              ? job.stage
              : step >= 0
                ? `${transcriptSteps[step].label} · step ${step + 1} of ${transcriptSteps.length}`
                : job.stage}
          </p>
        </div>
        <button
          className="secondary-button small"
          disabled={busy || job.cancel_requested}
          onClick={onCancel}
        >
          Cancel
        </button>
      </div>
      {audio ? (
        <div className="progress-bar" aria-hidden="true">
          <span style={{ width: `${Math.max(4, fraction * 100)}%` }} />
        </div>
      ) : (
        <ol className="stepper">
          {transcriptSteps.map((s, i) => (
            <li
              key={s.key}
              className={i < step ? "done" : i === step ? "current" : ""}
            >
              <span>{i < step ? <Icon name="check" /> : i + 1}</span>
              {s.label}
            </li>
          ))}
        </ol>
      )}
      <small>
        Progress is saved as it goes. You can close this tab and come back.
      </small>
    </section>
  );
}
