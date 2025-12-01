export interface EpisodeConfig {
  title: string;
  host: string;
  guests: string[];
  tone: string;
  audience: string;
  style: string;
  target_words: number;
  words_per_minute: number;
  word_tolerance: number;
}
export interface Capabilities {
  generation_ready: boolean;
  gtts_ready: boolean;
  elevenlabs_ready: boolean;
  max_upload_bytes: number;
  defaults: EpisodeConfig;
  tones: string[];
  audiences: string[];
  styles: string[];
  gtts_accents: string[];
}
export interface Job {
  id: string;
  title: string;
  filename: string;
  created_at: string;
  updated_at: string;
  state: string;
  stage: string;
  task: string;
  error: string | null;
  cancel_requested: boolean;
  config: EpisodeConfig;
  audio_config: { provider: string; voices: Record<string, string> } | null;
  transcript_stats: {
    words: number;
    speakers: number;
    estimated_minutes: number;
    pages: number;
  } | null;
  audio_stats: {
    duration_seconds: number;
    bytes: number;
    provider: string;
    turns: number;
  } | null;
}
export interface Transcript {
  config: EpisodeConfig;
  speakers: { id: string; name: string; role: string }[];
  segments: {
    title: string;
    turns: { speaker_id: string; text: string; claim_ids: string[] }[];
  }[];
  claims: { id: string; source_id: string; text: string; quote: string }[];
  paper: {
    filename: string;
    page_count: number;
    chunks: { id: string; page: number; section: string; text: string }[];
  };
  word_count: number;
  estimated_minutes: number;
  provider?: string;
  model?: string;
  review_status?: string;
  warnings?: string[];
  grounding_checks?: {
    reviewer: string;
    model: string;
    verdicts: { sentence_id: string; verdict: string; reason: string }[];
  }[];
}
export interface Timeline {
  cues: { index: number; start_seconds: number; end_seconds: number }[];
}
export const activeStates = new Set([
  "uploading",
  "queued",
  "generating_transcript",
  "generating_audio",
]);
export type Artifact =
  | "audio"
  | "captions"
  | "timeline"
  | "transcript"
  | "transcript_json"
  | "source";
export const artifactURL = (id: string, artifact: Artifact) =>
  `/api/jobs/${encodeURIComponent(id)}/artifacts/${artifact}`;

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (typeof init.body === "string")
    headers.set("Content-Type", "application/json");
  const response = await fetch(`/api${path}`, {
    ...init,
    headers,
    credentials: "same-origin",
  });
  if (!response.ok) {
    if (response.status === 401 && path !== "/session")
      window.dispatchEvent(new Event("workspace-unauthorized"));
    let message = `Request failed (${response.status}).`;
    try {
      const data = await response.json();
      message =
        typeof data.detail === "string"
          ? data.detail
          : Array.isArray(data.detail)
            ? data.detail.map((item: { msg: string }) => item.msg).join(" ")
            : message;
    } catch {
      /* Keep the HTTP status when a proxy returns an HTML error. */
    }
    throw new ApiError(message, response.status);
  }
  return response.json();
}
