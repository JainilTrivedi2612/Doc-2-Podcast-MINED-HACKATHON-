import { useState } from "react";
import { activeStates, type Job } from "../api";
import {
  audioProgress,
  coverIndex,
  relativeTime,
  stateLabel,
  transcriptStep,
  transcriptSteps,
} from "../lib/format";
import { Brand, Icon } from "./Icon";

export function jobProgress(job: Job) {
  if (job.state === "generating_audio") return audioProgress(job);
  if (job.state === "generating_transcript") {
    const step = transcriptStep(job.stage);
    return step < 0 ? 0.04 : (step + 0.5) / transcriptSteps.length;
  }
  return 0;
}

export function Sidebar({
  jobs,
  total,
  selected,
  onSelect,
  onLoadMore,
  onError,
  signOut,
  onClose,
}: {
  jobs: Job[];
  total: number;
  selected: string | null;
  onSelect: (id: string | null) => void;
  onLoadMore: () => Promise<void>;
  onError: (message: string) => void;
  signOut?: () => Promise<void>;
  onClose: () => void;
}) {
  const [search, setSearch] = useState("");
  const [loadingMore, setLoadingMore] = useState(false);
  const query = search.trim().toLowerCase();
  const visible = jobs.filter(
    (item) =>
      !query ||
      item.title.toLowerCase().includes(query) ||
      item.filename.toLowerCase().includes(query),
  );
  return (
    <aside className="sidebar" aria-label="Episode library">
      <div className="sidebar-top">
        <Brand />
        <button
          className="icon-button drawer-close"
          aria-label="Close library"
          onClick={onClose}
        >
          <Icon name="close" />
        </button>
      </div>
      <button
        className={`new-button ${!selected ? "selected" : ""}`}
        onClick={() => onSelect(null)}
      >
        <Icon name="plus" />
        New episode
      </button>
      <div className="library-heading">
        <span>Your library</span>
        <span className="count">{total}</span>
      </div>
      {jobs.length > 0 && (
        <label className="library-search">
          <Icon name="search" />
          <input
            aria-label="Search episodes"
            placeholder="Search episodes"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </label>
      )}
      <nav className="episode-list" aria-label="Episodes">
        {visible.map((item) => {
          const active = activeStates.has(item.state);
          return (
            <button
              key={item.id}
              className={`library-item ${selected === item.id ? "active" : ""}`}
              aria-current={selected === item.id ? "page" : undefined}
              onClick={() => onSelect(item.id)}
            >
              <span className={`mini-cover cover-${coverIndex(item.id)}`}>
                <Icon
                  name={
                    item.audio_stats
                      ? "headphones"
                      : active
                        ? "sparkle"
                        : "file"
                  }
                />
              </span>
              <span className="library-item-text">
                <strong>{item.title}</strong>
                <small>
                  <i className={`status-dot ${item.state}`} />
                  {stateLabel(item.state)}
                  <span className="muted">
                    {" "}
                    · {relativeTime(item.updated_at)}
                  </span>
                </small>
                {active && (
                  <span className="mini-progress" aria-hidden="true">
                    <span
                      style={{
                        width: `${Math.round(Math.max(0.06, jobProgress(item)) * 100)}%`,
                      }}
                    />
                  </span>
                )}
              </span>
            </button>
          );
        })}
        {!jobs.length && (
          <div className="library-empty">
            <span className="empty-wave" aria-hidden="true">
              {Array.from({ length: 9 }, (_, i) => (
                <i key={i} />
              ))}
            </span>
            <p>
              Your episodes will live here. Start with a paper and we’ll keep
              every transcript, source and recording together.
            </p>
          </div>
        )}
        {jobs.length > 0 && !visible.length && (
          <p className="library-empty">No episodes match “{search}”.</p>
        )}
        {jobs.length < total && !query && (
          <button
            className="text-button load-more"
            disabled={loadingMore}
            onClick={async () => {
              setLoadingMore(true);
              try {
                await onLoadMore();
              } catch (e) {
                onError((e as Error).message);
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
        <span className="workspace-avatar">
          <Icon name="headphones" />
        </span>
        <div>
          <strong>Personal studio</strong>
          <small>Keys stay on your server</small>
        </div>
        {signOut && (
          <button
            className="icon-button"
            aria-label="Sign out"
            onClick={() => signOut().catch((e) => onError(e.message))}
          >
            <Icon name="logout" />
          </button>
        )}
      </div>
    </aside>
  );
}
