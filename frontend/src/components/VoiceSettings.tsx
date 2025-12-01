import { useState } from "react";
import type { Capabilities, Transcript } from "../api";
import { Avatar, Icon } from "./Icon";

const accents: Record<string, string> = {
  us: "American English",
  "co.uk": "British English",
  "com.au": "Australian English",
  ca: "Canadian English",
  "co.in": "Indian English",
  ie: "Irish English",
};
const pauses = [150, 300, 600];

export function VoiceSettings({
  transcript,
  caps,
  onCreate,
}: {
  transcript: Transcript;
  caps: Capabilities;
  onCreate: (values: unknown) => Promise<void>;
}) {
  const defaultsFor = (provider: string) =>
    Object.fromEntries(
      transcript.speakers.map((s, i) => [
        s.id,
        provider === "gtts"
          ? (caps.gtts_accents[i % caps.gtts_accents.length] ?? "")
          : "",
      ]),
    );
  const [provider, setProvider] = useState(
    caps.gtts_ready ? "gtts" : caps.elevenlabs_ready ? "elevenlabs" : "gtts",
  );
  const [voices, setVoices] = useState<Record<string, string>>(() =>
    defaultsFor(provider),
  );
  const [model, setModel] = useState("eleven_multilingual_v2"),
    [pause, setPause] = useState(300),
    [reviewed, setReviewed] = useState(false),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const ready = provider === "gtts" ? caps.gtts_ready : caps.elevenlabs_ready;
  const values = Object.values(voices);
  const distinct = new Set(values).size === transcript.speakers.length;
  const wellFormed = values.every((v) =>
    provider === "gtts"
      ? caps.gtts_accents.includes(v)
      : /^[A-Za-z0-9_-]{1,128}$/.test(v),
  );
  const tooManyForGtts =
    provider === "gtts" &&
    transcript.speakers.length > caps.gtts_accents.length;
  const valid = wellFormed && distinct;

  const changeProvider = (value: string) => {
    setProvider(value);
    setVoices(defaultsFor(value));
  };

  return (
    <form
      className="voice-card form-card"
      aria-labelledby="voice-title"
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
      <header className="card-heading">
        <span className="number-badge">
          <Icon name="mic" />
        </span>
        <div>
          <h2 id="voice-title">Create audio</h2>
          <p>
            Choose a voice for each speaker. Read the transcript above before
            you start.
          </p>
        </div>
      </header>

      <fieldset className="field">
        <legend>Voice provider</legend>
        <div className="option-grid two">
          <label
            className={`option-card ${provider === "gtts" ? "selected" : ""} ${caps.gtts_ready ? "" : "unavailable"}`}
          >
            <input
              type="radio"
              name="provider"
              value="gtts"
              checked={provider === "gtts"}
              onChange={() => changeProvider("gtts")}
            />
            <strong>
              Google TTS <span className="tag">No API key</span>
            </strong>
            <small>
              {caps.gtts_ready
                ? "Free. Speakers are told apart by English accent."
                : "Needs FFmpeg and the audio extra on the server."}
            </small>
          </label>
          <label
            className={`option-card ${provider === "elevenlabs" ? "selected" : ""} ${caps.elevenlabs_ready ? "" : "unavailable"}`}
          >
            <input
              type="radio"
              name="provider"
              value="elevenlabs"
              checked={provider === "elevenlabs"}
              onChange={() => changeProvider("elevenlabs")}
            />
            <strong>ElevenLabs</strong>
            <small>
              {caps.elevenlabs_ready
                ? "Uses voice IDs from your ElevenLabs account."
                : "Set ELEVENLABS_API_KEY on the server to enable."}
            </small>
          </label>
        </div>
      </fieldset>

      {!ready && (
        <div className="setup-notice">
          <strong>
            {provider === "elevenlabs"
              ? "ElevenLabs is not configured"
              : "Google TTS is not available"}
          </strong>
          <p>
            {provider === "elevenlabs" ? (
              <>
                Add <code>ELEVENLABS_API_KEY</code> to the server’s{" "}
                <code>.env</code> and make sure FFmpeg is installed.
              </>
            ) : (
              <>
                Run <code>uv sync --extra audio</code> and install FFmpeg on the
                server, then restart it.
              </>
            )}
          </p>
        </div>
      )}

      <div className="voice-grid">
        {transcript.speakers.map((speaker, i) => (
          <label key={speaker.id} className="voice-row">
            <span className="voice-label">
              <Avatar name={speaker.name} index={i} size="sm" />
              <span>
                <strong>{speaker.name}</strong>
                <small>{speaker.role}</small>
              </span>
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
                  setVoices((old) => ({
                    ...old,
                    [speaker.id]: e.target.value.trim(),
                  }))
                }
              />
            )}
          </label>
        ))}
      </div>

      <div className="voice-advanced">
        {provider === "elevenlabs" && (
          <label className="field">
            <span>Speech model</span>
            <input
              value={model}
              required
              maxLength={128}
              onChange={(e) => setModel(e.target.value)}
            />
          </label>
        )}
        <fieldset className="field">
          <legend>Pause between turns</legend>
          <div className="segmented">
            {pauses.map((ms) => (
              <label key={ms} className={pause === ms ? "selected" : ""}>
                <input
                  type="radio"
                  name="pause"
                  value={ms}
                  checked={pause === ms}
                  onChange={() => setPause(ms)}
                />
                <strong>{ms} ms</strong>
              </label>
            ))}
          </div>
        </fieldset>
      </div>

      {!valid && (
        <p className="field-hint warn">
          {tooManyForGtts
            ? "Google TTS has fewer accents than there are speakers. Use ElevenLabs or fewer guests."
            : "Each speaker needs a different voice."}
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
          Each line is synthesized separately. If generation stops, it resumes
          from the last finished line.
        </p>
        <button
          className="primary-button"
          disabled={!ready || !reviewed || !valid || busy}
        >
          {busy ? "Starting…" : "Create podcast audio"}
          <Icon name="headphones" />
        </button>
      </div>
    </form>
  );
}
