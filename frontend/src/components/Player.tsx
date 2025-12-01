import { useEffect, useRef, useState, type RefObject } from "react";
import { artifactURL, type Job, type Timeline } from "../api";
import { clock, providerLabel } from "../lib/format";
import { Avatar, Icon } from "./Icon";

export interface FlatTurn {
  number: number;
  segment: number;
  speakerName: string;
  speakerIndex: number;
  text: string;
  claimIds: string[];
}

const speeds = [0.75, 1, 1.25, 1.5, 2];

export function Player({
  job,
  audio,
  timeline,
  turns,
  segments,
  playingCue,
  onCue,
  onPlay,
}: {
  job: Job;
  audio: RefObject<HTMLAudioElement | null>;
  timeline: Timeline | null;
  turns: FlatTurn[];
  segments: string[];
  playingCue: number;
  onCue: (index: number) => void;
  onPlay?: () => void;
}) {
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [length, setLength] = useState(job.audio_stats?.duration_seconds ?? 0);
  const [speed, setSpeed] = useState(1);
  const [docked, setDocked] = useState(false);
  const [failed, setFailed] = useState(false);
  const card = useRef<HTMLElement>(null);

  // Show a compact player at the bottom once the full player scrolls away.
  useEffect(() => {
    const node = card.current;
    if (!node || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      ([entry]) => setDocked(!entry.isIntersecting),
      { threshold: 0 },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  // Space toggles playback, arrows skip, unless the user is typing.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement;
      if (
        target.closest("input, textarea, select, button, a, [contenteditable]")
      )
        return;
      if (event.code === "Space") {
        event.preventDefault();
        toggle();
      } else if (event.code === "ArrowLeft") skip(-10);
      else if (event.code === "ArrowRight") skip(10);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const toggle = () => {
    const node = audio.current;
    if (!node) return;
    if (node.paused) node.play().catch(() => setFailed(true));
    else node.pause();
  };
  const skip = (seconds: number) => {
    const node = audio.current;
    if (node)
      node.currentTime = Math.min(
        Math.max(0, node.currentTime + seconds),
        length || node.duration || 0,
      );
  };
  const seek = (seconds: number) => {
    if (audio.current) audio.current.currentTime = seconds;
  };

  const current = turns[playingCue] ?? null;
  const progress = length ? Math.min(1, time / length) : 0;
  const chapters =
    timeline && timeline.cues.length
      ? segments
          .map((title, segment) => {
            const first = turns.find((t) => t.segment === segment);
            const cue = first ? timeline.cues[first.number] : undefined;
            return cue ? { title, start: cue.start_seconds } : null;
          })
          .filter((x): x is { title: string; start: number } => !!x)
      : [];

  const controls = (compact: boolean) => (
    <div className={`player-controls ${compact ? "compact" : ""}`}>
      {!compact && (
        <button
          className="round-button ghost"
          aria-label="Back 15 seconds"
          onClick={() => skip(-15)}
        >
          <Icon name="rewind" />
          <small>15</small>
        </button>
      )}
      <button
        className="round-button play"
        aria-label={playing ? "Pause" : "Play"}
        onClick={toggle}
      >
        <Icon name={playing ? "pause" : "play"} />
      </button>
      {!compact && (
        <button
          className="round-button ghost"
          aria-label="Forward 15 seconds"
          onClick={() => skip(15)}
        >
          <Icon name="forward" />
          <small>15</small>
        </button>
      )}
    </div>
  );

  const scrubber = (
    <div className="scrubber">
      <span className="time">{clock(time)}</span>
      <div className="scrub-track">
        <div className="scrub-fill" style={{ width: `${progress * 100}%` }} />
        {length > 0 &&
          chapters
            .slice(1)
            .map((chapter) => (
              <span
                key={chapter.start}
                className="chapter-tick"
                title={chapter.title}
                style={{ left: `${(chapter.start / length) * 100}%` }}
              />
            ))}
        <input
          type="range"
          aria-label="Seek"
          min={0}
          max={length || 0}
          step={0.1}
          value={Math.min(time, length || 0)}
          onChange={(e) => {
            const value = Number(e.target.value);
            setTime(value);
            seek(value);
          }}
        />
      </div>
      <span className="time">{clock(length)}</span>
    </div>
  );

  return (
    <>
      <section className="player-card" ref={card} aria-label="Podcast player">
        <div className="player-heading">
          <div>
            <span className="eyebrow light">Ready for a listen</span>
            <h2>Your ideas, out loud.</h2>
          </div>
          <span className="player-meta">
            {clock(job.audio_stats?.duration_seconds ?? 0)} ·{" "}
            {providerLabel(job.audio_stats?.provider ?? "")}
          </span>
        </div>
        <div className="player-body">
          {controls(false)}
          <div className="player-main">
            <div className="now-speaking" aria-live="polite">
              {current ? (
                <>
                  <Avatar
                    name={current.speakerName}
                    index={current.speakerIndex}
                    size="sm"
                    speaking={playing}
                  />
                  <span>
                    <strong>{current.speakerName}</strong>
                    <small>{segments[current.segment]}</small>
                  </span>
                </>
              ) : (
                <span className="muted-light">
                  {failed
                    ? "Your browser blocked playback. Press play to start."
                    : "Press play or tap any line in the transcript."}
                </span>
              )}
              <span className={`eq ${playing ? "on" : ""}`} aria-hidden="true">
                <i />
                <i />
                <i />
                <i />
              </span>
            </div>
            {scrubber}
          </div>
          <label className="speed">
            <span className="visually-hidden">Playback speed</span>
            <select
              value={speed}
              onChange={(e) => {
                const value = Number(e.target.value);
                setSpeed(value);
                if (audio.current) audio.current.playbackRate = value;
              }}
            >
              {speeds.map((s) => (
                <option key={s} value={s}>
                  {s}×
                </option>
              ))}
            </select>
          </label>
        </div>
        {chapters.length > 1 && (
          <div className="chapter-row" aria-label="Chapters">
            {chapters.map((chapter, i) => (
              <button
                key={chapter.start}
                className="chapter-chip"
                onClick={() => {
                  seek(chapter.start);
                  audio.current?.play().catch(() => setFailed(true));
                }}
              >
                <span>{String(i + 1).padStart(2, "0")}</span>
                {chapter.title}
                <small>{clock(chapter.start)}</small>
              </button>
            ))}
          </div>
        )}
        <div className="download-row">
          <a href={artifactURL(job.id, "audio")} download>
            <Icon name="download" />
            Download MP3
          </a>
          <a href={artifactURL(job.id, "captions")} download>
            Captions (VTT)
          </a>
          <a href={artifactURL(job.id, "timeline")} download>
            Speaker timeline
          </a>
        </div>
        <audio
          ref={audio}
          preload="metadata"
          src={artifactURL(job.id, "audio")}
          onPlay={() => {
            onPlay?.();
            setPlaying(true);
            setFailed(false);
          }}
          onPause={() => setPlaying(false)}
          onEnded={() => setPlaying(false)}
          onLoadedMetadata={(e) => {
            if (Number.isFinite(e.currentTarget.duration))
              setLength(e.currentTarget.duration);
            e.currentTarget.playbackRate = speed;
          }}
          onTimeUpdate={(event) => {
            const now = event.currentTarget.currentTime;
            setTime(now);
            onCue(
              timeline?.cues.find(
                (c) => c.start_seconds <= now && c.end_seconds > now,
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
        </audio>
      </section>
      {docked && (
        <div className="mini-player" aria-label="Mini player">
          {controls(true)}
          <div className="mini-text">
            <strong>{current ? current.speakerName : job.title}</strong>
            <small>
              {clock(time)} / {clock(length)}
            </small>
          </div>
          <div className="mini-track" aria-hidden="true">
            <span style={{ width: `${progress * 100}%` }} />
          </div>
        </div>
      )}
    </>
  );
}
