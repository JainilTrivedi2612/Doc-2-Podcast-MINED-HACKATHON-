import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import {
  api,
  artifactURL,
  activeStates,
  type Capabilities,
  type EpisodeConfig,
  type Job,
  type Timeline,
  type Transcript,
} from "./api";

type IconName =
  | "plus"
  | "headphones"
  | "file"
  | "arrow"
  | "upload"
  | "close"
  | "check"
  | "download"
  | "book"
  | "wave"
  | "logout"
  | "trash";
function Icon({
  name,
  className = "",
}: {
  name: IconName;
  className?: string;
}) {
  const paths: Record<IconName, ReactNode> = {
    plus: <path d="M12 5v14M5 12h14" />,
    headphones: (
      <>
        <path d="M4 14v-3a8 8 0 0 1 16 0v3" />
        <rect x="3" y="12" width="4" height="8" rx="2" />
        <rect x="17" y="12" width="4" height="8" rx="2" />
      </>
    ),
    file: (
      <>
        <path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9zM14 3v6h6M8 13h8M8 17h5" />
      </>
    ),
    arrow: <path d="M5 12h14m-6-6 6 6-6 6" />,
    upload: (
      <>
        <path d="M12 16V3m-5 5 5-5 5 5M4 16v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4" />
      </>
    ),
    close: <path d="m6 6 12 12M18 6 6 18" />,
    check: <path d="m5 12 4 4L19 6" />,
    download: <path d="M12 3v12m-5-5 5 5 5-5M4 17v4h16v-4" />,
    book: (
      <>
        <path d="M12 5v15M3 4c4-1 6 0 9 2 3-2 5-3 9-2v15c-4-1-6 0-9 2-3-2-5-3-9-2z" />
      </>
    ),
    wave: <path d="M3 10v4m4-7v10m5-14v18m5-14v10m4-7v4" />,
    logout: <path d="M9 4H4v16h5m4-4 4-4-4-4m-5 4h13" />,
    trash: <path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7" />,
  };
  return (
    <svg
      className={`icon ${className}`}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {paths[name]}
    </svg>
  );
}
const titleCase = (text: string) =>
  text.replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());
const duration = (seconds: number) =>
  `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
const stateLabels: Record<string, string> = {
  ready: "Ready for review",
  completed: "Ready to listen",
  failed: "Needs attention",
  cancelled: "Cancelled",
  queued: "In queue",
  generating_audio: "Creating audio",
  generating_transcript: "Writing transcript",
  uploading: "Reading paper",
};
const label = (state: string) => stateLabels[state] ?? titleCase(state);
const initialId = () =>
  new URLSearchParams(window.location.search).get("episode");

export default function App() {
  const [session, setSession] = useState<{
    authenticated: boolean;
    authentication_required: boolean;
  } | null>(null);
  const [error, setError] = useState("");
  const [caps, setCaps] = useState<Capabilities | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [total, setTotal] = useState(0);
  const [selected, setSelected] = useState<string | null>(initialId);
  const [detail, setDetail] = useState<Job | null>(null);
  const [search, setSearch] = useState("");
  const [loadingMore, setLoadingMore] = useState(false);
  const select = useCallback((id: string | null) => {
    setSelected(id);
    setDetail(null);
    setError("");
    window.history.replaceState(
      null,
      "",
      window.location.pathname + (id ? `?episode=${id}` : ""),
    );
  }, []);
  const refresh = useCallback(async () => {
    const data = await api<{ items: Job[]; total: number }>("/jobs");
    setJobs((previous) =>
      data.total <= 50
        ? data.items
        : [
            ...data.items,
            ...previous.filter(
              (j) =>
                j.created_at < (data.items.at(-1)?.created_at ?? "") &&
                !data.items.some((x) => x.id === j.id),
            ),
          ],
    );
    setTotal(data.total);
  }, []);
  useEffect(() => {
    api<typeof session>("/session")
      .then(setSession)
      .catch((e) => setError(e.message));
    const expired = () =>
      setSession({ authenticated: false, authentication_required: true });
    window.addEventListener("workspace-unauthorized", expired);
    return () => window.removeEventListener("workspace-unauthorized", expired);
  }, []);
  useEffect(() => {
    if (!session?.authenticated) return;
    api<Capabilities>("/capabilities")
      .then(setCaps)
      .catch((e) => setError(e.message));
    refresh().catch((e) => setError(e.message));
    const timer = window.setInterval(
      () => refresh().catch((e) => setError(e.message)),
      3500,
    );
    return () => window.clearInterval(timer);
  }, [session?.authenticated, refresh]);
  useEffect(() => {
    if (!selected || !session?.authenticated) return;
    const controller = new AbortController();
    const load = () =>
      api<Job>(`/jobs/${selected}`, { signal: controller.signal })
        .then(setDetail)
        .catch((e) => {
          if (e.name !== "AbortError") setError(e.message);
        });
    load();
    const timer = window.setInterval(load, 1800);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [selected, session?.authenticated]);

  if (!session)
    return (
      <main className="gate">
        <Brand />
        <p role="status">{error || "Opening your workspace…"}</p>
        {error && (
          <button onClick={() => window.location.reload()}>Try again</button>
        )}
      </main>
    );
  if (!session.authenticated)
    return (
      <Login
        onSuccess={() => setSession({ ...session, authenticated: true })}
      />
    );
  const job =
    detail?.id === selected
      ? detail
      : jobs.find((item) => item.id === selected);
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <Brand />
        <button
          className={`new-button ${!selected ? "selected" : ""}`}
          onClick={() => select(null)}
        >
          <Icon name="plus" />
          New episode<span>↗</span>
        </button>
        <div className="library-heading">
          <span>YOUR LIBRARY</span>
          <span>{total}</span>
        </div>
        <input
          className="library-search"
          aria-label="Search episodes"
          placeholder="Search episodes…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <nav className="episode-list" aria-label="Episode library">
          {jobs
            .filter((item) =>
              item.title.toLowerCase().includes(search.toLowerCase()),
            )
            .map((item) => (
              <button
                key={item.id}
                className={`library-item ${selected === item.id ? "active" : ""}`}
                onClick={() => select(item.id)}
              >
                <span
                  className={`mini-cover cover-${parseInt(item.id.slice(0, 2), 16) % 4}`}
                >
                  <Icon name={item.audio_stats ? "headphones" : "file"} />
                </span>
                <span className="library-item-text">
                  <strong>{item.title}</strong>
                  <small>
                    <i className={`status-dot ${item.state}`} />
                    {label(item.state)}
                  </small>
                </span>
              </button>
            ))}
          {!jobs.length && (
            <p className="library-empty">
              A little room for big ideas.
              <br />
              Your episodes will live here.
            </p>
          )}
          {jobs.length < total && (
            <button
              className="text-button"
              disabled={loadingMore}
              onClick={async () => {
                setLoadingMore(true);
                try {
                  const next = await api<{ items: Job[]; total: number }>(
                    `/jobs?offset=${jobs.length}`,
                  );
                  setJobs((old) => [
                    ...old,
                    ...next.items.filter(
                      (x) => !old.some((y) => y.id === x.id),
                    ),
                  ]);
                } catch (e) {
                  setError((e as Error).message);
                } finally {
                  setLoadingMore(false);
                }
              }}
            >
              {loadingMore ? "Loading…" : "Load more episodes"}
            </button>
          )}
        </nav>
        <div className="sidebar-footer">
          <span className="workspace-avatar">P</span>
          <div>
            <strong>Personal workspace</strong>
            <small>Your papers, your perspective</small>
          </div>
          {session.authentication_required && (
            <button
              className="icon-button"
              aria-label="Sign out"
              onClick={async () => {
                await api("/session", { method: "DELETE" });
                setSession({ ...session, authenticated: false });
              }}
            >
              <Icon name="logout" />
            </button>
          )}
        </div>
      </aside>
      <main className="workspace">
        <header className="topbar">
          <span>
            <Icon name="book" />
            Research, in good company.
          </span>
          <span className="privacy-pill">
            <span />
            Your podcast studio
          </span>
        </header>
        <div className="page-body">
          {error && (
            <div className="error-banner" role="alert">
              <span>{error}</span>
              <button
                className="icon-button"
                aria-label="Dismiss error"
                onClick={() => setError("")}
              >
                <Icon name="close" />
              </button>
            </div>
          )}
          {!selected && caps && (
            <NewEpisode
              caps={caps}
              onCreated={async (result) => {
                setJobs((old) => [result, ...old]);
                setTotal((old) => old + 1);
                select(result.id);
                await refresh();
              }}
            />
          )}
          {!selected && !caps && <p role="status">Loading your studio…</p>}
          {selected && !job && !error && <p role="status">Opening episode…</p>}
          {job && caps && (
            <Episode
              key={job.id}
              job={job}
              caps={caps}
              onChange={async (result) => {
                setDetail(result);
                await refresh();
              }}
              onDelete={async () => {
                setJobs((old) => old.filter((x) => x.id !== job.id));
                select(null);
                await refresh();
              }}
            />
          )}
        </div>
        <footer className="page-footer">
          <span>From a good paper to a great conversation.</span>
          <span>DOC TO PODCAST</span>
        </footer>
      </main>
    </div>
  );
}

function Brand() {
  return (
    <div className="brand">
      <span className="brand-mark">
        <Icon name="wave" />
      </span>
      <span>
        doc<span className="brand-to">to</span>podcast
        <small>A NEW WAY TO HEAR RESEARCH</small>
      </span>
    </div>
  );
}
function Login({ onSuccess }: { onSuccess: () => void }) {
  const [token, setToken] = useState(""),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  return (
    <main className="gate">
      <Brand />
      <form
        className="login-card"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError("");
          try {
            await api("/session", {
              method: "POST",
              body: JSON.stringify({ token }),
            });
            setToken("");
            onSuccess();
          } catch (e) {
            setError((e as Error).message);
          } finally {
            setBusy(false);
          }
        }}
      >
        <span className="eyebrow">YOUR PRIVATE STUDIO</span>
        <h1>Welcome back.</h1>
        <p>Enter your workspace access key to open your library.</p>
        <label>
          Access key
          <input
            type="password"
            autoComplete="current-password"
            required
            value={token}
            onChange={(e) => setToken(e.target.value)}
          />
        </label>
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
        <button className="primary-button" disabled={busy}>
          {busy ? "Opening…" : "Open workspace"}
          <Icon name="arrow" />
        </button>
      </form>
    </main>
  );
}

function NewEpisode({
  caps,
  onCreated,
}: {
  caps: Capabilities;
  onCreated: (job: Job) => Promise<void>;
}) {
  const [config, setConfig] = useState<EpisodeConfig>({
    ...caps.defaults,
    target_words: 1200,
  });
  const [file, setFile] = useState<File | null>(null),
    [error, setError] = useState("");
  const [busy, setBusy] = useState(false),
    [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const chooseFile = (candidate?: File) => {
    if (!candidate) return;
    if (!candidate.name.toLowerCase().endsWith(".pdf")) {
      setError("Choose a PDF research paper.");
      return;
    }
    if (candidate.size > caps.max_upload_bytes) {
      setError("Choose a PDF smaller than 20 MiB.");
      return;
    }
    setFile(candidate);
    setError("");
    setConfig((old) => ({
      ...old,
      title:
        candidate.name
          .replace(/\.pdf$/i, "")
          .replaceAll("_", " ")
          .slice(0, 60) || "Research in Conversation",
    }));
  };
  const update = (key: keyof EpisodeConfig, value: string | number) =>
    setConfig((old) => ({ ...old, [key]: value }));
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!file) return;
    setBusy(true);
    setError("");
    try {
      const data = new FormData();
      data.append("file", file);
      data.append("config", JSON.stringify(config));
      await onCreated(await api<Job>("/jobs", { method: "POST", body: data }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <section className="hero">
        <div className="hero-copy">
          <span className="eyebrow">
            <span className="tiny-star">✳</span> BIG IDEAS. A DIFFERENT MEDIUM.
          </span>
          <h1 aria-label="A paper worth listening to.">
            A paper worth
            <br />
            <em>listening to.</em>
          </h1>
          <p>
            Turn your research into a thoughtful conversation.
            <br className="desktop-break" /> More voices, fresh perspectives,
            every source in reach.
          </p>
          <div className="hero-tags">
            <span>
              <Icon name="file" />
              Source-linked
            </span>
            <span>
              <Icon name="headphones" />
              Multiple voices
            </span>
            <span>
              <Icon name="wave" />
              Made for listening
            </span>
          </div>
        </div>
        <div className="hero-art" aria-hidden="true">
          <div className="orbit orbit-one" />
          <div className="orbit orbit-two" />
          <div className="paper-art">
            <i />
            <i />
            <i />
            <i />
            <i />
            <span>the next big idea.</span>
          </div>
          <div className="record-art">
            <div className="record-groove">
              <Icon name="headphones" />
            </div>
          </div>
          <div className="art-label">
            FROM PAPER
            <br />
            <strong>TO POSSIBILITY.</strong>
          </div>
          <div className="art-spark">✳</div>
          <div className="art-wave">
            {Array.from({ length: 22 }, (_, i) => (
              <i key={i} />
            ))}
          </div>
        </div>
      </section>
      <div className="section-heading">
        <div>
          <span className="eyebrow muted">LET’S MAKE SOMETHING</span>
          <h2>Create your next episode</h2>
        </div>
        <span className="step-caption">
          A paper. A few choices. A new conversation.
        </span>
      </div>
      <form className="create-layout" onSubmit={submit}>
        <section className="form-card">
          <div className="card-heading">
            <span className="number-badge">01</span>
            <div>
              <h3>Start with a paper</h3>
              <p>Bring the research. We’ll help it find its voice.</p>
            </div>
          </div>
          <div
            className={`dropzone ${dragging ? "dragging" : ""} ${file ? "has-file" : ""}`}
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              chooseFile(e.dataTransfer.files[0]);
            }}
          >
            <span className="upload-icon">
              <Icon name={file ? "file" : "upload"} />
            </span>
            <strong>
              {file ? file.name : "Drop your research paper here"}
            </strong>
            <span>
              {file
                ? `${(file.size / 1024 / 1024).toFixed(2)} MiB · Ready to upload`
                : "Text-based PDF · up to 20 MiB"}
            </span>
            <button
              className="browse-button"
              type="button"
              onClick={() => input.current?.click()}
            >
              {file ? "Choose a different paper" : "or browse files"}
              <Icon name="arrow" />
            </button>
            <input
              ref={input}
              className="visually-hidden"
              type="file"
              accept=".pdf,application/pdf"
              aria-label="Research paper PDF"
              onChange={(e) => chooseFile(e.target.files?.[0])}
            />
          </div>
          <label className="title-field">
            Episode title
            <input
              required
              maxLength={60}
              value={config.title}
              onChange={(e) => update("title", e.target.value)}
              placeholder="Give this conversation a name"
            />
          </label>
          <div className="card-heading settings-heading">
            <span className="number-badge">02</span>
            <div>
              <h3>Set the conversation</h3>
              <p>A little more you. A little less one-size-fits-all.</p>
            </div>
          </div>
          <div className="form-grid">
            <label>
              Episode length
              <select
                value={config.target_words}
                onChange={(e) => update("target_words", Number(e.target.value))}
              >
                <option value={300}>A quick listen · ~2 minutes</option>
                <option value={600}>The essentials · ~4 minutes</option>
                <option value={1200}>A deeper dive · ~8 minutes</option>
                <option value={2400}>
                  The full conversation · ~16 minutes
                </option>
                <option value={4800}>
                  Long-form exploration · ~33 minutes
                </option>
              </select>
            </label>
            <label>
              Conversation style
              <select
                value={config.style}
                onChange={(e) => update("style", e.target.value)}
              >
                {caps.styles.map((x) => (
                  <option key={x} value={x}>
                    {titleCase(x)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Tone
              <select
                value={config.tone}
                onChange={(e) => update("tone", e.target.value)}
              >
                {caps.tones.map((x) => (
                  <option key={x} value={x}>
                    {titleCase(x)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Audience
              <select
                value={config.audience}
                onChange={(e) => update("audience", e.target.value)}
              >
                {caps.audiences.map((x) => (
                  <option key={x} value={x}>
                    {titleCase(x)}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="speaker-heading">
            <label htmlFor="host-name">Meet your speakers</label>
            <span>{config.guests.length + 1} voices</span>
          </div>
          <div className="speaker-fields">
            <label className="speaker-field">
              <span className="avatar avatar-0">H</span>
              <span>
                <small>HOST</small>
                <input
                  id="host-name"
                  aria-label="Host name"
                  required
                  maxLength={60}
                  value={config.host}
                  onChange={(e) => update("host", e.target.value)}
                />
              </span>
            </label>
            {config.guests.map((guest, i) => (
              <label className="speaker-field" key={i}>
                <span className={`avatar avatar-${i + 1}`}>G</span>
                <span>
                  <small>GUEST {i + 1}</small>
                  <input
                    aria-label={`Guest ${i + 1} name`}
                    required
                    maxLength={60}
                    value={guest}
                    onChange={(e) =>
                      setConfig((old) => ({
                        ...old,
                        guests: old.guests.map((value, j) =>
                          j === i ? e.target.value : value,
                        ),
                      }))
                    }
                  />
                </span>
                {config.guests.length > 1 && (
                  <button
                    type="button"
                    className="icon-button"
                    aria-label={`Remove guest ${i + 1}`}
                    onClick={() =>
                      setConfig((old) => ({
                        ...old,
                        guests: old.guests.filter((_, j) => j !== i),
                      }))
                    }
                  >
                    <Icon name="close" />
                  </button>
                )}
              </label>
            ))}
          </div>
          {config.guests.length < 4 && (
            <button
              type="button"
              className="text-button add-speaker"
              onClick={() =>
                setConfig((old) => ({
                  ...old,
                  guests: [...old.guests, `Guest ${old.guests.length + 1}`],
                }))
              }
            >
              <Icon name="plus" />
              Add a guest
            </button>
          )}
          {error && (
            <p className="form-error" role="alert">
              {error}
            </p>
          )}
          {!caps.generation_ready && (
            <p className="setup-notice">
              Connect Groq and choose a generation model and a different
              reviewer model in the server configuration to start creating.
            </p>
          )}
          <div className="submit-row">
            <p>
              Your paper becomes a transcript first.
              <br />
              Review it, choose voices, then create your audio.
            </p>
            <button
              className="primary-button"
              disabled={!file || busy || !caps.generation_ready}
            >
              {busy ? "Reading your paper…" : "Create transcript"}
              <Icon name="arrow" />
            </button>
          </div>
        </section>
        <aside className="guide-column">
          <section className="guide-card">
            <span className="eyebrow">GOOD TO KNOW</span>
            <h3>
              Research stays
              <br />
              <em>at the center.</em>
            </h3>
            <div className="guide-step">
              <span>1</span>
              <div>
                <strong>Read the evidence</strong>
                <p>
                  Your PDF is broken into source passages with page references.
                </p>
              </div>
            </div>
            <div className="guide-step">
              <span>2</span>
              <div>
                <strong>Find the conversation</strong>
                <p>
                  Speakers discuss the paper. An independent model checks every
                  sentence.
                </p>
              </div>
            </div>
            <div className="guide-step">
              <span>3</span>
              <div>
                <strong>Make it yours</strong>
                <p>
                  Review the transcript, assign voices and listen to the
                  assembled episode.
                </p>
              </div>
            </div>
          </section>
          <div className="editorial-note">
            <Icon name="book" />
            <p>
              Good research deserves a careful listen. Source links stay with
              your transcript, so you can always go back to the paper.
            </p>
          </div>
        </aside>
      </form>
    </>
  );
}

function Episode({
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
  const [tab, setTab] = useState<"transcript" | "sources">("transcript");
  const [claimId, setClaimId] = useState<string | null>(null),
    [timeline, setTimeline] = useState<Timeline | null>(null);
  const [playingCue, setPlayingCue] = useState(-1),
    [busy, setBusy] = useState(false);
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
  const claim = transcript?.claims.find((c) => c.id === claimId);
  const source = transcript?.paper.chunks.find(
    (c) => c.id === claim?.source_id,
  );
  const speakers = new Map(
    transcript?.speakers.map((speaker, i) => [
      speaker.id,
      { ...speaker, index: i },
    ]),
  );
  const cited = new Set(
    transcript?.segments.flatMap((segment) =>
      segment.turns.flatMap((turn) => turn.claim_ids),
    ),
  );
  let turnIndex = -1;
  return (
    <article className="episode-page">
      <div className="episode-header">
        <div
          className={`large-cover cover-${parseInt(job.id.slice(0, 2), 16) % 4}`}
        >
          <Icon name="headphones" />
          <span>
            RESEARCH
            <br />
            IN CONVERSATION
          </span>
        </div>
        <div>
          <span className="eyebrow muted">
            YOUR EPISODE ·{" "}
            {new Date(job.created_at).toLocaleDateString(undefined, {
              month: "short",
              day: "numeric",
            })}
          </span>
          <h1>{job.title}</h1>
          <p className="episode-meta">
            {job.filename}
            {job.transcript_stats && (
              <>
                {" "}
                · {job.transcript_stats.pages} pages ·{" "}
                {job.transcript_stats.words.toLocaleString()} words ·{" "}
                {job.transcript_stats.speakers} speakers
              </>
            )}
          </p>
          <span className={`state-pill ${job.state}`}>
            <i className={`status-dot ${job.state}`} />
            {label(job.state)}
          </span>
        </div>
        {!isActive && (
          <button
            className="icon-button delete-episode"
            aria-label="Delete episode"
            onClick={async () => {
              if (!window.confirm("Delete this episode and all its files?"))
                return;
              try {
                await api(`/jobs/${job.id}`, { method: "DELETE" });
                await onDelete();
              } catch (e) {
                setError((e as Error).message);
              }
            }}
          >
            <Icon name="trash" />
          </button>
        )}
      </div>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      {isActive && (
        <section className="progress-card" role="status">
          <span className="loading-ring" />
          <div>
            <h3>
              {job.cancel_requested
                ? "Stopping at a safe checkpoint…"
                : job.state === "generating_audio"
                  ? "Giving your conversation a voice…"
                  : "Making room for the big ideas…"}
            </h3>
            <p>
              {job.stage === "reviewing"
                ? "Checking every sentence against the source paper"
                : titleCase(job.stage)}
            </p>
            <small>
              Your progress is saved. You can leave this page and come back.
            </small>
          </div>
          <button
            className="secondary-button"
            disabled={busy || job.cancel_requested}
            onClick={() => perform("cancel")}
          >
            Cancel
          </button>
        </section>
      )}
      {["failed", "cancelled"].includes(job.state) && (
        <section className="stopped-card" role="alert">
          <div>
            <h3>
              {job.state === "cancelled"
                ? "Paused on your terms."
                : "This episode needs a moment."}
            </h3>
            <p>
              {job.error ||
                "Completed steps are saved. Resume whenever you are ready."}
            </p>
          </div>
          <button
            className="secondary-button"
            disabled={busy}
            onClick={() => perform("retry")}
          >
            Resume generation
            <Icon name="arrow" />
          </button>
        </section>
      )}
      {job.audio_stats && (
        <section className="player-card">
          <div className="player-heading">
            <span className="player-icon">
              <Icon name="wave" />
            </span>
            <div>
              <span className="eyebrow">READY FOR A LISTEN</span>
              <h3>Your ideas, out loud.</h3>
            </div>
            <span>
              {duration(job.audio_stats.duration_seconds)} ·{" "}
              {titleCase(job.audio_stats.provider)}
            </span>
          </div>
          <audio
            ref={audio}
            controls
            preload="metadata"
            onPlay={() => setError("")}
            src={artifactURL(job.id, "audio")}
            onTimeUpdate={(event) => {
              const current = event.currentTarget.currentTime;
              setPlayingCue(
                timeline?.cues.find(
                  (c) => c.start_seconds <= current && c.end_seconds > current,
                )?.index ?? -1,
              );
            }}
          >
            <track
              kind="captions"
              src={artifactURL(job.id, "captions")}
              srcLang="en"
              label="English"
            />
            Your browser does not support audio playback.
          </audio>
          <div className="download-row">
            <a href={artifactURL(job.id, "audio")} download>
              <Icon name="download" />
              Download MP3
            </a>
            <a href={artifactURL(job.id, "captions")} download>
              Captions
            </a>
            <a href={artifactURL(job.id, "timeline")} download>
              Speaker timeline
            </a>
          </div>
        </section>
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
                Transcript<span>{transcript.word_count} words</span>
              </button>
              <button
                role="tab"
                aria-selected={tab === "sources"}
                onClick={() => setTab("sources")}
              >
                Source evidence<span>{cited.size}</span>
              </button>
            </div>
            <a
              className="text-button"
              href={artifactURL(job.id, "transcript")}
              download
            >
              <Icon name="download" />
              Export transcript
            </a>
          </div>
          <div className={`review-layout ${claim ? "with-evidence" : ""}`}>
            <section
              className="transcript-card"
              aria-label={
                tab === "transcript" ? "Podcast transcript" : "Source evidence"
              }
            >
              {tab === "transcript" ? (
                <>
                  <div className="transcript-intro">
                    <span className="eyebrow muted">THE CONVERSATION</span>
                    <p>
                      Synthetic presenters discussing the paper. Select a
                      citation to see its source.
                    </p>
                  </div>
                  {transcript.segments.map((segment, segmentIndex) => (
                    <section className="segment" key={segmentIndex}>
                      <h3>
                        <span>{String(segmentIndex + 1).padStart(2, "0")}</span>
                        {segment.title}
                      </h3>
                      {segment.turns.map((turn, index) => {
                        const number = ++turnIndex;
                        const speaker = speakers.get(turn.speaker_id);
                        const cue = timeline?.cues[number];
                        return (
                          <div
                            className={`transcript-turn ${playingCue === number ? "currently-playing" : ""}`}
                            key={index}
                          >
                            <span
                              className={`avatar avatar-${speaker?.index ?? 0}`}
                            >
                              {speaker?.name.slice(0, 1)}
                            </span>
                            <div>
                              <div className="turn-heading">
                                <strong>{speaker?.name}</strong>
                                <small>{speaker?.role}</small>
                                {cue && (
                                  <button
                                    className="timestamp-button"
                                    onClick={() => {
                                      if (audio.current) {
                                        audio.current.currentTime =
                                          cue.start_seconds;
                                        audio.current
                                          .play()
                                          .catch((error: unknown) => {
                                            if (
                                              error instanceof DOMException &&
                                              error.name === "AbortError"
                                            )
                                              return;
                                            setError(
                                              "Press play on the audio player to start listening.",
                                            );
                                          });
                                      }
                                    }}
                                  >
                                    {duration(cue.start_seconds)}
                                  </button>
                                )}
                              </div>
                              <p>{turn.text}</p>
                              <div className="citation-row">
                                {turn.claim_ids.map((id) => (
                                  <button
                                    className={
                                      claimId === id
                                        ? "citation selected"
                                        : "citation"
                                    }
                                    key={id}
                                    onClick={() => setClaimId(id)}
                                    aria-label={`View source ${transcript.claims.findIndex((c) => c.id === id) + 1}`}
                                  >
                                    <Icon name="book" />
                                    {transcript.claims.findIndex(
                                      (c) => c.id === id,
                                    ) + 1}
                                  </button>
                                ))}
                              </div>
                            </div>
                          </div>
                        );
                      })}
                    </section>
                  ))}
                </>
              ) : (
                <>
                  <div className="transcript-intro">
                    <span className="eyebrow muted">BACK TO THE PAPER</span>
                    <p>
                      Exact source quotations for the claims cited in this
                      conversation.
                    </p>
                  </div>
                  {transcript.claims
                    .filter((c) => cited.has(c.id))
                    .map((c) => {
                      const chunk = transcript.paper.chunks.find(
                        (s) => s.id === c.source_id,
                      );
                      return (
                        <div className="source-card" key={c.id}>
                          <span className="source-page">
                            PAGE {chunk?.page} · {chunk?.section}
                          </span>
                          <blockquote>{c.quote}</blockquote>
                        </div>
                      );
                    })}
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
            </section>
            {claim && (
              <aside
                className="evidence-panel"
                aria-label="Source evidence panel"
              >
                <div>
                  <span className="eyebrow">SOURCE EVIDENCE</span>
                  <button
                    className="icon-button"
                    aria-label="Close source evidence"
                    onClick={() => setClaimId(null)}
                  >
                    <Icon name="close" />
                  </button>
                </div>
                <span className="source-page">PAGE {source?.page}</span>
                <h3>{source?.section}</h3>
                <blockquote>{claim.quote}</blockquote>
                <p>
                  Exact quotation from {job.filename}. Source links help you
                  assess the conversation in its original context.
                </p>
                <a
                  className="text-button"
                  href={artifactURL(job.id, "source")}
                  download
                >
                  <Icon name="download" />
                  Open the paper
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
    </article>
  );
}

const accents: Record<string, string> = {
  us: "American English",
  "co.uk": "British English",
  "com.au": "Australian English",
  ca: "Canadian English",
  "co.in": "Indian English",
  ie: "Irish English",
};
function VoiceSettings({
  transcript,
  caps,
  onCreate,
}: {
  transcript: Transcript;
  caps: Capabilities;
  onCreate: (values: unknown) => Promise<void>;
}) {
  const [provider, setProvider] = useState(
    caps.gtts_ready ? "gtts" : caps.elevenlabs_ready ? "elevenlabs" : "gtts",
  );
  const [voices, setVoices] = useState<Record<string, string>>(
    Object.fromEntries(
      transcript.speakers.map((s, i) => [s.id, caps.gtts_accents[i]]),
    ),
  );
  const [model, setModel] = useState("eleven_multilingual_v2"),
    [pause, setPause] = useState(300),
    [reviewed, setReviewed] = useState(false),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const ready = provider === "gtts" ? caps.gtts_ready : caps.elevenlabs_ready;
  const valid =
    Object.values(voices).every((v) =>
      provider === "gtts"
        ? caps.gtts_accents.includes(v)
        : /^[A-Za-z0-9_-]{1,128}$/.test(v),
    ) && new Set(Object.values(voices)).size === transcript.speakers.length;
  const changeProvider = (value: string) => {
    setProvider(value);
    setVoices(
      Object.fromEntries(
        transcript.speakers.map((s, i) => [
          s.id,
          value === "gtts" ? caps.gtts_accents[i] : "",
        ]),
      ),
    );
  };
  return (
    <form
      className="voice-card"
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError("");
        try {
          await onCreate({
            provider,
            voices,
            model: provider === "gtts" ? null : model,
            pause_ms: pause,
            reviewed,
          });
        } catch (e) {
          setError((e as Error).message);
        } finally {
          setBusy(false);
        }
      }}
    >
      <div className="card-heading">
        <span className="number-badge">03</span>
        <div>
          <h3>Give the conversation a voice</h3>
          <p>
            Review the transcript above, then choose how each speaker sounds.
          </p>
        </div>
      </div>
      <div className="provider-options">
        <label
          className={
            provider === "gtts" ? "provider-option selected" : "provider-option"
          }
        >
          <input
            type="radio"
            name="provider"
            value="gtts"
            checked={provider === "gtts"}
            onChange={() => changeProvider("gtts")}
          />
          <span>
            <strong>Google TTS</strong>
            <small>Distinct English accent settings</small>
          </span>
          <span className="provider-tag">NO API KEY</span>
        </label>
        <label
          className={
            provider === "elevenlabs"
              ? "provider-option selected"
              : "provider-option"
          }
        >
          <input
            type="radio"
            name="provider"
            value="elevenlabs"
            checked={provider === "elevenlabs"}
            onChange={() => changeProvider("elevenlabs")}
          />
          <span>
            <strong>ElevenLabs</strong>
            <small>Your chosen voice identities</small>
          </span>
        </label>
      </div>
      {!ready && (
        <p className="setup-notice">
          {provider === "elevenlabs"
            ? "Connect ElevenLabs on the server to use your voice IDs."
            : "Install the audio dependencies and FFmpeg on the server to enable Google TTS."}
        </p>
      )}
      <div className="voice-grid">
        {transcript.speakers.map((speaker, i) => (
          <label key={speaker.id}>
            <span className="voice-label">
              <span className={`avatar avatar-${i}`}>
                {speaker.name.slice(0, 1)}
              </span>
              {speaker.name}
            </span>
            {provider === "gtts" ? (
              <select
                aria-label={`${speaker.name} voice`}
                value={voices[speaker.id]}
                onChange={(e) =>
                  setVoices((old) => ({ ...old, [speaker.id]: e.target.value }))
                }
              >
                {caps.gtts_accents.map((accent) => (
                  <option key={accent} value={accent}>
                    {accents[accent] || accent}
                  </option>
                ))}
              </select>
            ) : (
              <input
                aria-label={`${speaker.name} voice ID`}
                required
                placeholder="ElevenLabs voice ID"
                maxLength={128}
                value={voices[speaker.id]}
                onChange={(e) =>
                  setVoices((old) => ({ ...old, [speaker.id]: e.target.value }))
                }
              />
            )}
          </label>
        ))}
      </div>
      <div className="form-grid voice-advanced">
        {provider === "elevenlabs" && (
          <label>
            Speech model
            <input
              value={model}
              required
              maxLength={128}
              onChange={(e) => setModel(e.target.value)}
            />
          </label>
        )}
        <label>
          Pause between turns
          <select
            value={pause}
            onChange={(e) => setPause(Number(e.target.value))}
          >
            <option value={150}>Quick conversation · 150 ms</option>
            <option value={300}>Natural pace · 300 ms</option>
            <option value={600}>Room to reflect · 600 ms</option>
          </select>
        </label>
      </div>
      {!valid && (
        <p className="form-error">
          Assign a different valid voice setting to each speaker.
        </p>
      )}
      <label className="review-checkbox">
        <input
          type="checkbox"
          checked={reviewed}
          onChange={(e) => setReviewed(e.target.checked)}
        />
        <span>I’ve reviewed the transcript and its source evidence.</span>
      </label>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      <div className="submit-row">
        <p>
          Speaker turns are generated separately,
          <br />
          then assembled with your chosen pauses.
        </p>
        <button
          className="primary-button"
          disabled={!ready || !reviewed || !valid || busy}
        >
          {busy ? "Starting audio…" : "Create podcast audio"}
          <Icon name="headphones" />
        </button>
      </div>
    </form>
  );
}
