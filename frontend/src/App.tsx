import { useCallback, useEffect, useState } from "react";
import {
  api,
  ApiError,
  activeStates,
  type Capabilities,
  type Job,
} from "./api";
import { Brand, Icon } from "./components/Icon";
import { Sidebar } from "./components/Sidebar";
import { NewEpisode } from "./components/NewEpisode";
import { Episode } from "./components/Episode";

type Session = { authenticated: boolean; authentication_required: boolean };

const initialId = () =>
  new URLSearchParams(window.location.search).get("episode");

export default function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [error, setError] = useState("");
  const [caps, setCaps] = useState<Capabilities | null>(null);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [total, setTotal] = useState(0);
  const [selected, setSelected] = useState<string | null>(initialId);
  const [detail, setDetail] = useState<Job | null>(null);
  const [missing, setMissing] = useState(false);
  const [drawer, setDrawer] = useState(false);

  const select = useCallback((id: string | null) => {
    setSelected(id);
    setDetail(null);
    setMissing(false);
    setError("");
    setDrawer(false);
    window.history.pushState(
      null,
      "",
      window.location.pathname + (id ? `?episode=${id}` : ""),
    );
    window.scrollTo({ top: 0 });
  }, []);

  // Keep the browser back button in step with the selected episode.
  useEffect(() => {
    const restore = () => {
      setSelected(initialId());
      setDetail(null);
      setMissing(false);
    };
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, []);

  const refresh = useCallback(async () => {
    const data = await api<{ items: Job[]; total: number }>("/jobs");
    setJobs((previous) =>
      data.total <= data.items.length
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
    api<Session>("/session")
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
  }, [session?.authenticated, refresh]);

  // Poll quickly only while something is being generated.
  const anyActive = jobs.some((j) => activeStates.has(j.state));
  useEffect(() => {
    if (!session?.authenticated) return;
    const timer = window.setInterval(
      () => refresh().catch((e) => setError(e.message)),
      anyActive ? 3000 : 20000,
    );
    return () => window.clearInterval(timer);
  }, [session?.authenticated, refresh, anyActive]);

  const detailActive = detail ? activeStates.has(detail.state) : true;
  useEffect(() => {
    if (!selected || !session?.authenticated) return;
    const controller = new AbortController();
    const load = () =>
      api<Job>(`/jobs/${selected}`, { signal: controller.signal })
        .then((job) => {
          setDetail(job);
          setMissing(false);
        })
        .catch((e) => {
          if (e.name === "AbortError") return;
          if (e instanceof ApiError && e.status === 404) setMissing(true);
          else setError(e.message);
        });
    load();
    if (!detailActive) return () => controller.abort();
    const timer = window.setInterval(load, 1500);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [selected, session?.authenticated, detailActive]);

  if (!session)
    return (
      <main className="gate">
        <Brand />
        <p role="status" className="gate-status">
          {error ? error : <span className="spinner" />}
          {!error && "Opening your workspace…"}
        </p>
        {error && (
          <button
            className="secondary-button"
            onClick={() => window.location.reload()}
          >
            <Icon name="refresh" />
            Try again
          </button>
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
    <div className={`app-shell ${drawer ? "drawer-open" : ""}`}>
      <Sidebar
        jobs={jobs}
        total={total}
        selected={selected}
        onSelect={select}
        onLoadMore={async () => {
          const next = await api<{ items: Job[]; total: number }>(
            `/jobs?offset=${jobs.length}`,
          );
          setJobs((old) => [
            ...old,
            ...next.items.filter((x) => !old.some((y) => y.id === x.id)),
          ]);
        }}
        onError={setError}
        signOut={
          session.authentication_required
            ? async () => {
                await api("/session", { method: "DELETE" });
                setSession({ ...session, authenticated: false });
              }
            : undefined
        }
        onClose={() => setDrawer(false)}
      />
      <button
        className="drawer-scrim"
        aria-label="Close library"
        tabIndex={drawer ? 0 : -1}
        onClick={() => setDrawer(false)}
      />
      <main className="workspace">
        <header className="topbar">
          <button
            className="icon-button menu-button"
            aria-label="Open library"
            onClick={() => setDrawer(true)}
          >
            <Icon name="menu" />
          </button>
          <span className="topbar-brand">
            <Brand compact />
          </span>
          <span className="topbar-crumb">
            {job ? (
              <>
                <button className="crumb-link" onClick={() => select(null)}>
                  Studio
                </button>
                <span aria-hidden="true">/</span>
                <strong>{job.title}</strong>
              </>
            ) : (
              <strong>Studio</strong>
            )}
          </span>
          {caps && <ServiceStatus caps={caps} />}
          {selected && (
            <button
              className="primary-button small topbar-new"
              onClick={() => select(null)}
            >
              <Icon name="plus" />
              <span>New episode</span>
            </button>
          )}
        </header>
        <div className="page-body">
          {error && (
            <div className="error-banner" role="alert">
              <Icon name="alert" />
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
              recent={jobs.slice(0, 3)}
              onOpen={select}
              onCreated={async (result) => {
                setJobs((old) => [result, ...old]);
                setTotal((old) => old + 1);
                select(result.id);
                await refresh();
              }}
            />
          )}
          {!selected && !caps && <Skeleton />}
          {selected && missing && (
            <section className="empty-state">
              <span className="empty-icon">
                <Icon name="search" />
              </span>
              <h2>This episode isn’t here anymore.</h2>
              <p>It may have been deleted. Your other episodes are safe.</p>
              <button className="primary-button" onClick={() => select(null)}>
                Back to the studio
                <Icon name="arrow" />
              </button>
            </section>
          )}
          {selected && !missing && !job && !error && <Skeleton />}
          {job && caps && !missing && (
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
                setTotal((old) => Math.max(0, old - 1));
                select(null);
                await refresh();
              }}
            />
          )}
        </div>
        <footer className="page-footer">
          <span>Synthetic presenters. Real sources. Your review.</span>
          <span>doc to podcast</span>
        </footer>
      </main>
    </div>
  );
}

function ServiceStatus({ caps }: { caps: Capabilities }) {
  const voices = [
    caps.gtts_ready && "Google TTS",
    caps.elevenlabs_ready && "ElevenLabs",
  ].filter(Boolean);
  return (
    <div className="service-status" aria-label="Service status">
      <span
        className={`status-chip ${caps.generation_ready ? "ok" : "warn"}`}
        title={
          caps.generation_ready
            ? "Groq generation and review models are configured."
            : "Set GROQ_API_KEY, GROQ_MODEL and GROQ_REVIEW_MODEL on the server."
        }
      >
        <i />
        {caps.generation_ready ? "Writer ready" : "Writer not set up"}
      </span>
      <span
        className={`status-chip ${voices.length ? "ok" : "warn"}`}
        title={
          voices.length
            ? `Voices available: ${voices.join(", ")}`
            : "Install FFmpeg and the audio extra, or set ELEVENLABS_API_KEY."
        }
      >
        <i />
        {voices.length ? `Voices: ${voices.join(" · ")}` : "No voices yet"}
      </span>
    </div>
  );
}

function Skeleton() {
  return (
    <div className="skeleton" role="status" aria-label="Loading">
      <span className="skeleton-block tall" />
      <span className="skeleton-block" />
      <span className="skeleton-block short" />
    </div>
  );
}

function Login({ onSuccess }: { onSuccess: () => void }) {
  const [token, setToken] = useState(""),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  return (
    <main className="gate">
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
        <Brand />
        <span className="eyebrow">Your private studio</span>
        <h1>Welcome back.</h1>
        <p>Enter your workspace access key to open your library.</p>
        <label className="field">
          <span>Access key</span>
          <input
            type="password"
            autoComplete="current-password"
            required
            autoFocus
            value={token}
            onChange={(e) => setToken(e.target.value)}
          />
        </label>
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
        <button className="primary-button wide" disabled={busy}>
          {busy ? "Opening…" : "Open workspace"}
          <Icon name="arrow" />
        </button>
      </form>
    </main>
  );
}
