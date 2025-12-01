import { useRef, useState, type FormEvent } from "react";
import { api, type Capabilities, type EpisodeConfig, type Job } from "../api";
import {
  coverIndex,
  fileSize,
  relativeTime,
  stateLabel,
  titleCase,
} from "../lib/format";
import { Avatar, Icon } from "./Icon";

const styleDetails: Record<string, string> = {
  interview: "The host asks, guests answer.",
  panel: "Speakers discuss the paper together.",
  narrative: "Walks through the paper in order.",
  debate: "Speakers question the claims.",
};
const lengthPresets = [300, 1200, 2400, 4800];

export function NewEpisode({
  caps,
  recent,
  onOpen,
  onCreated,
}: {
  caps: Capabilities;
  recent: Job[];
  onOpen: (id: string) => void;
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
  const [titleTouched, setTitleTouched] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const maxMiB = Math.round(caps.max_upload_bytes / 1024 / 1024);

  const chooseFile = (candidate?: File) => {
    if (!candidate) return;
    if (!candidate.name.toLowerCase().endsWith(".pdf")) {
      setError("Choose a PDF research paper.");
      return;
    }
    if (candidate.size > caps.max_upload_bytes) {
      setError(`Choose a PDF smaller than ${maxMiB} MiB.`);
      return;
    }
    setFile(candidate);
    setError("");
    if (!titleTouched)
      setConfig((old) => ({
        ...old,
        title:
          candidate.name
            .replace(/\.pdf$/i, "")
            .replace(/[_-]+/g, " ")
            .replace(/\s+/g, " ")
            .trim()
            .slice(0, 60) || "Research in Conversation",
      }));
  };
  const update = <K extends keyof EpisodeConfig>(
    key: K,
    value: EpisodeConfig[K],
  ) => setConfig((old) => ({ ...old, [key]: value }));

  const names = [config.host, ...config.guests].map((n) =>
    n.trim().toLowerCase(),
  );
  const duplicate =
    names.some((n) => !n) || new Set(names).size !== names.length;
  const minutes = config.target_words / config.words_per_minute;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!file || duplicate) return;
    setBusy(true);
    setError("");
    try {
      const data = new FormData();
      data.append("file", file);
      data.append(
        "config",
        JSON.stringify({
          ...config,
          title: config.title.trim(),
          host: config.host.trim(),
          guests: config.guests.map((g) => g.trim()),
        }),
      );
      await onCreated(await api<Job>("/jobs", { method: "POST", body: data }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <header className="page-intro">
        <h1>New episode</h1>
        <p>
          Upload a research PDF to generate a multi-speaker transcript. Each
          line cites the passage it is based on. You review the transcript, then
          choose voices to create the audio.
        </p>
      </header>

      <form className="create-layout" onSubmit={submit} noValidate>
        <div className="create-main">
          <section className="form-card" aria-labelledby="step-paper">
            <header className="card-heading">
              <span className="number-badge">1</span>
              <div>
                <h2 id="step-paper">Paper</h2>
                <p>Text-based PDF. Scanned pages are not supported.</p>
              </div>
            </header>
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
              onClick={(e) => {
                if (e.target === e.currentTarget) input.current?.click();
              }}
            >
              {file ? (
                <div className="file-chip">
                  <span className="file-icon">
                    <Icon name="file" />
                  </span>
                  <span className="file-text">
                    <strong>{file.name}</strong>
                    <small>{fileSize(file.size)}</small>
                  </span>
                  <button
                    type="button"
                    className="secondary-button small"
                    onClick={() => input.current?.click()}
                  >
                    Replace
                  </button>
                </div>
              ) : (
                <>
                  <span className="upload-icon">
                    <Icon name="upload" />
                  </span>
                  <strong>Drop a PDF here</strong>
                  <span>PDF up to {maxMiB} MiB · up to 100 pages</span>
                  <button
                    className="secondary-button small"
                    type="button"
                    onClick={() => input.current?.click()}
                  >
                    Browse files
                  </button>
                </>
              )}
              <input
                ref={input}
                className="visually-hidden"
                type="file"
                accept=".pdf,application/pdf"
                aria-label="Research paper PDF"
                onChange={(e) => {
                  chooseFile(e.target.files?.[0]);
                  e.target.value = "";
                }}
              />
            </div>
            <label className="field">
              <span>Episode title</span>
              <input
                required
                maxLength={60}
                value={config.title}
                onChange={(e) => {
                  setTitleTouched(true);
                  update("title", e.target.value);
                }}
              />
            </label>
          </section>

          <section className="form-card" aria-labelledby="step-shape">
            <header className="card-heading">
              <span className="number-badge">2</span>
              <div>
                <h2 id="step-shape">Episode settings</h2>
              </div>
            </header>

            <div className="field">
              <div className="field-row">
                <label htmlFor="episode-length">Episode length</label>
                <output htmlFor="episode-length" className="length-readout">
                  ~{Math.max(1, Math.round(minutes))} min
                  <small> · {config.target_words.toLocaleString()} words</small>
                </output>
              </div>
              <input
                id="episode-length"
                className="range"
                type="range"
                min={300}
                max={4800}
                step={150}
                value={config.target_words}
                onChange={(e) => update("target_words", Number(e.target.value))}
              />
              <div
                className="preset-row"
                role="group"
                aria-label="Length presets"
              >
                {lengthPresets.map((words) => (
                  <button
                    key={words}
                    type="button"
                    className={`chip ${config.target_words === words ? "selected" : ""}`}
                    aria-pressed={config.target_words === words}
                    onClick={() => update("target_words", words)}
                  >
                    {Math.round(words / config.words_per_minute)} min
                  </button>
                ))}
              </div>
            </div>

            <fieldset className="field">
              <legend>Conversation style</legend>
              <div className="option-grid">
                {caps.styles.map((style) => (
                  <label
                    key={style}
                    className={`option-card ${config.style === style ? "selected" : ""}`}
                  >
                    <input
                      type="radio"
                      name="style"
                      value={style}
                      checked={config.style === style}
                      onChange={() => update("style", style)}
                    />
                    <strong>{titleCase(style)}</strong>
                    <small>{styleDetails[style] ?? ""}</small>
                  </label>
                ))}
              </div>
            </fieldset>

            <fieldset className="field">
              <legend>Tone</legend>
              <div className="chip-row">
                {caps.tones.map((tone) => (
                  <label
                    key={tone}
                    className={`chip ${config.tone === tone ? "selected" : ""}`}
                  >
                    <input
                      type="radio"
                      name="tone"
                      value={tone}
                      checked={config.tone === tone}
                      onChange={() => update("tone", tone)}
                    />
                    {titleCase(tone)}
                  </label>
                ))}
              </div>
            </fieldset>

            <fieldset className="field">
              <legend>Audience</legend>
              <div className="segmented">
                {caps.audiences.map((audience) => (
                  <label
                    key={audience}
                    className={config.audience === audience ? "selected" : ""}
                  >
                    <input
                      type="radio"
                      name="audience"
                      value={audience}
                      checked={config.audience === audience}
                      onChange={() => update("audience", audience)}
                    />
                    <strong>{titleCase(audience)}</strong>
                  </label>
                ))}
              </div>
            </fieldset>
          </section>

          <section className="form-card" aria-labelledby="step-voices">
            <header className="card-heading">
              <span className="number-badge">3</span>
              <div>
                <h2 id="step-voices">Speakers</h2>
                <p>
                  One host and up to four guests, each with a different name.
                </p>
              </div>
              <span className="card-meta">
                {config.guests.length + 1} voices
              </span>
            </header>
            <div className="speaker-fields">
              <label className="speaker-field">
                <Avatar name={config.host || "H"} index={0} />
                <span className="speaker-input">
                  <small>Host</small>
                  <input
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
                  <Avatar name={guest || "G"} index={i + 1} />
                  <span className="speaker-input">
                    <small>Guest {i + 1}</small>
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
              {config.guests.length < 4 && (
                <button
                  type="button"
                  className="add-speaker"
                  onClick={() =>
                    setConfig((old) => {
                      const taken = new Set(
                        [old.host, ...old.guests].map((n) => n.toLowerCase()),
                      );
                      let n = old.guests.length + 1;
                      while (taken.has(`guest ${n}`)) n++;
                      return { ...old, guests: [...old.guests, `Guest ${n}`] };
                    })
                  }
                >
                  <Icon name="plus" />
                  Add a guest
                </button>
              )}
            </div>
            {duplicate && (
              <p className="field-hint warn">
                Give every speaker a different, non-empty name.
              </p>
            )}
          </section>
        </div>

        <aside className="create-aside">
          <section className="summary-card" aria-label="Episode summary">
            <h2 className="summary-title">
              {config.title || "Untitled episode"}
            </h2>
            <dl className="summary-list">
              <div>
                <dt>Paper</dt>
                <dd>{file ? file.name : "Not chosen yet"}</dd>
              </div>
              <div>
                <dt>Length</dt>
                <dd>~{Math.max(1, Math.round(minutes))} minutes</dd>
              </div>
              <div>
                <dt>Format</dt>
                <dd>
                  {titleCase(config.style)} · {titleCase(config.tone)}
                </dd>
              </div>
              <div>
                <dt>For</dt>
                <dd>{titleCase(config.audience)} listeners</dd>
              </div>
            </dl>
            <div className="summary-speakers">
              {[config.host, ...config.guests].map((name, i) => (
                <span key={i} className="summary-speaker">
                  <Avatar name={name || "?"} index={i} size="sm" />
                  {name || "Unnamed"}
                </span>
              ))}
            </div>
            {error && (
              <p className="form-error" role="alert">
                {error}
              </p>
            )}
            {!caps.generation_ready && (
              <div className="setup-notice">
                <strong>Groq is not configured</strong>
                <p>
                  Set <code>GROQ_API_KEY</code>, <code>GROQ_MODEL</code> and a
                  different <code>GROQ_REVIEW_MODEL</code> in the server’s{" "}
                  <code>.env</code>, then restart <code>doc2podcast serve</code>
                  .
                </p>
              </div>
            )}
            <button
              className="primary-button wide"
              disabled={!file || busy || duplicate || !caps.generation_ready}
            >
              {busy ? (
                <>
                  <span className="spinner light" />
                  Uploading…
                </>
              ) : (
                <>
                  Create transcript
                  <Icon name="arrow" />
                </>
              )}
            </button>
            <p className="summary-note">
              Audio is created in a separate step, after you review the
              transcript.
            </p>
          </section>

          {recent.length > 0 && (
            <section className="recent-card" aria-label="Recent episodes">
              <h3>Recent episodes</h3>
              {recent.map((job) => (
                <button
                  key={job.id}
                  type="button"
                  className="recent-item"
                  onClick={() => onOpen(job.id)}
                >
                  <span className={`mini-cover cover-${coverIndex(job.id)}`}>
                    <Icon name={job.audio_stats ? "headphones" : "file"} />
                  </span>
                  <span>
                    <strong>{job.title}</strong>
                    <small>
                      {stateLabel(job.state)} · {relativeTime(job.updated_at)}
                    </small>
                  </span>
                  <Icon name="arrow" />
                </button>
              ))}
            </section>
          )}
        </aside>
      </form>
    </>
  );
}
