import type { Job } from "../api";

export const titleCase = (text: string) =>
  text.replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());

export const clock = (seconds: number) => {
  const safe = Number.isFinite(seconds) ? Math.max(0, seconds) : 0;
  const hours = Math.floor(safe / 3600);
  const minutes = Math.floor((safe % 3600) / 60);
  const rest = String(Math.floor(safe % 60)).padStart(2, "0");
  return hours
    ? `${hours}:${String(minutes).padStart(2, "0")}:${rest}`
    : `${minutes}:${rest}`;
};

export const minutesLabel = (minutes: number) =>
  minutes < 1 ? "under a minute" : `${Math.round(minutes)} min`;

export const relativeTime = (iso: string, now = Date.now()) => {
  const seconds = Math.round((now - new Date(iso).getTime()) / 1000);
  if (!Number.isFinite(seconds)) return "";
  if (seconds < 45) return "just now";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  if (days < 7) return `${days} d ago`;
  return new Date(iso).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
  });
};

export const fileSize = (bytes: number) =>
  bytes < 1024 * 1024
    ? `${Math.max(1, Math.round(bytes / 1024))} KB`
    : `${(bytes / 1024 / 1024).toFixed(1)} MB`;

const stateLabels: Record<string, string> = {
  uploading: "Uploading",
  queued: "Queued",
  generating_transcript: "Writing transcript",
  ready: "Ready for review",
  generating_audio: "Recording audio",
  completed: "Ready to listen",
  failed: "Needs attention",
  cancelled: "Paused",
  deleting: "Deleting",
};
export const stateLabel = (state: string) =>
  stateLabels[state] ?? titleCase(state);

export const providerLabel = (provider: string) =>
  ({ gtts: "Google TTS", elevenlabs: "ElevenLabs" })[provider] ??
  titleCase(provider);

/** Stable 0-3 palette slot for an episode, so covers keep their colour. */
export const coverIndex = (id: string) =>
  (parseInt(id.slice(0, 2), 16) || 0) % 4;

/** Transcript pipeline stages, in the order the server reports them. */
export const transcriptSteps = [
  { key: "extracting", label: "Reading the paper" },
  { key: "summarizing", label: "Finding the evidence" },
  { key: "selecting", label: "Choosing key claims" },
  { key: "outlining", label: "Planning the episode" },
  { key: "scripting", label: "Writing the conversation" },
  { key: "reviewing", label: "Checking every sentence" },
] as const;

export function transcriptStep(stage: string) {
  const index = transcriptSteps.findIndex((step) => step.key === stage);
  return index;
}

/** Parses "Synthesizing turn 3 of 12" into a 0-1 fraction. */
export function audioProgress(job: Job) {
  const match = /turn (\d+) of (\d+)/i.exec(job.stage);
  if (match) return Number(match[1]) / Number(match[2]);
  if (/assembling/i.test(job.stage)) return 1;
  return 0;
}
