import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";

const config = {
  title: "A research conversation",
  host: "Alex",
  guests: ["Sam"],
  tone: "conversational",
  audience: "general",
  style: "interview",
  target_words: 300,
  words_per_minute: 145,
  word_tolerance: 0.2,
};
const caps = {
  generation_ready: true,
  gtts_ready: true,
  elevenlabs_ready: false,
  max_upload_bytes: 20 * 1024 * 1024,
  defaults: config,
  tones: ["conversational", "curious"],
  audiences: ["general", "students"],
  styles: ["interview", "panel"],
  gtts_accents: ["us", "co.uk", "com.au", "ca", "co.in"],
};
const id = "a".repeat(32);
const transcript = {
  config,
  speakers: [
    { id: "host", name: "Alex", role: "host" },
    { id: "guest_1", name: "Sam", role: "guest" },
  ],
  segments: [
    {
      title: "The reported findings",
      turns: [
        {
          speaker_id: "host",
          text: "We are synthetic presenters discussing this paper.",
          claim_ids: ["claim_1"],
        },
        {
          speaker_id: "guest_1",
          text: "The study used synthetic observations.",
          claim_ids: ["claim_1"],
        },
      ],
    },
  ],
  claims: [
    {
      id: "claim_1",
      source_id: "source_1",
      text: "The study used synthetic observations.",
      quote: "The study used synthetic observations.",
    },
  ],
  paper: {
    filename: "research.pdf",
    page_count: 2,
    chunks: [
      {
        id: "source_1",
        page: 2,
        section: "Methods",
        text: "The study used synthetic observations.",
      },
    ],
  },
  word_count: 300,
  estimated_minutes: 2.07,
};
const job = {
  id,
  config,
  title: "A research conversation",
  filename: "research.pdf",
  created_at: "2026-12-14T10:00:00Z",
  updated_at: "2026-12-14T10:00:00Z",
  state: "ready",
  stage: "Transcript ready for review",
  task: "transcript",
  error: null,
  cancel_requested: false,
  transcript_stats: {
    words: 300,
    speakers: 2,
    estimated_minutes: 2.07,
    pages: 2,
  },
  audio_config: null,
  audio_stats: null,
};
const reply = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { "content-type": "application/json" },
  });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  window.history.replaceState({}, "", "/");
});

describe("podcast workspace", () => {
  it.each(["AbortError", "NotAllowedError"])(
    "handles timestamp playback rejection %s without a misleading warning",
    async (name) => {
      const completed = {
        ...job,
        state: "completed",
        task: "audio",
        audio_config: {
          provider: "gtts",
          voices: { host: "us", guest_1: "co.uk" },
        },
        audio_stats: {
          duration_seconds: 4.3,
          bytes: 30000,
          provider: "gtts",
          turns: 2,
        },
      };
      window.history.replaceState({}, "", `/?episode=${id}`);
      vi.stubGlobal(
        "fetch",
        vi.fn(async (path: string) => {
          if (path === "/api/session")
            return reply({
              authenticated: true,
              authentication_required: false,
            });
          if (path === "/api/capabilities") return reply(caps);
          if (path === "/api/jobs")
            return reply({ items: [completed], total: 1 });
          if (path.endsWith("/transcript")) return reply(transcript);
          if (path.endsWith("/timeline"))
            return reply({
              cues: [
                { index: 0, start_seconds: 0, end_seconds: 1 },
                { index: 1, start_seconds: 1, end_seconds: 4.3 },
              ],
            });
          return reply(completed);
        }),
      );
      const play = vi
        .spyOn(HTMLMediaElement.prototype, "play")
        .mockRejectedValue(new DOMException("Controlled media action", name));
      const { container } = render(<App />);
      fireEvent.click(
        await screen.findByRole("button", { name: "Play from 0:01" }),
      );
      await waitFor(() => expect(play).toHaveBeenCalled());
      const warning = "Press play on the audio player to start listening.";
      if (name === "AbortError")
        expect(screen.queryByText(warning)).not.toBeInTheDocument();
      else {
        expect(await screen.findByText(warning)).toBeInTheDocument();
        fireEvent.play(container.querySelector("audio")!);
        expect(screen.queryByText(warning)).not.toBeInTheDocument();
      }
    },
  );

  it("uploads a paper, reviews source evidence and queues audio only after acknowledgement", async () => {
    let current: Record<string, unknown> | null = null;
    const requests: { path: string; init?: RequestInit }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string, init?: RequestInit) => {
        requests.push({ path, init });
        if (path === "/api/session")
          return reply({ authenticated: true, authentication_required: false });
        if (path === "/api/capabilities") return reply(caps);
        if (path === "/api/jobs" && init?.method === "POST") {
          current = job;
          return reply(current, 202);
        }
        if (path === "/api/jobs")
          return reply({
            items: current ? [current] : [],
            total: current ? 1 : 0,
          });
        if (path === `/api/jobs/${id}`) return reply(current);
        if (path.endsWith("/transcript")) return reply(transcript);
        if (path.endsWith("/audio") && init?.method === "POST") {
          current = {
            ...job,
            state: "completed",
            task: "audio",
            audio_config: {
              provider: "gtts",
              voices: { host: "us", guest_1: "co.uk" },
            },
            audio_stats: {
              duration_seconds: 4.3,
              bytes: 30000,
              provider: "gtts",
              turns: 2,
            },
          };
          return reply(current, 202);
        }
        if (path.endsWith("/timeline")) return reply({ cues: [] });
        return reply({ detail: "Unknown fixture route" }, 404);
      }),
    );
    render(<App />);
    expect(
      await screen.findByRole("heading", {
        name: /a paper worth listening to/i,
      }),
    ).toBeInTheDocument();
    const file = new File(["%PDF-fixture"], "research.pdf", {
      type: "application/pdf",
    });
    fireEvent.change(screen.getByLabelText("Research paper PDF"), {
      target: { files: [file] },
    });
    fireEvent.change(screen.getByLabelText("Episode length"), {
      target: { value: "300" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create transcript" }));
    expect(
      await screen.findByText("The reported findings"),
    ).toBeInTheDocument();
    const upload = requests.find(
      (r) => r.path === "/api/jobs" && r.init?.method === "POST",
    );
    expect((upload?.init?.body as FormData).get("file")).toBe(file);
    expect(
      JSON.parse(String((upload?.init?.body as FormData).get("config")))
        .target_words,
    ).toBe(300);
    fireEvent.click(
      screen.getAllByRole("button", { name: "View source 1" })[0],
    );
    expect(
      within(
        screen.getByRole("complementary", { name: "Source evidence panel" }),
      ).getByText("The study used synthetic observations."),
    ).toBeInTheDocument();
    const createAudio = screen.getByRole("button", {
      name: "Create podcast audio",
    });
    expect(createAudio).toBeDisabled();
    fireEvent.click(
      screen.getByRole("checkbox", { name: /reviewed the transcript/i }),
    );
    expect(createAudio).toBeEnabled();
    fireEvent.click(createAudio);
    expect(
      await screen.findByRole("heading", { name: "Your ideas, out loud." }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Download MP3" })).toHaveAttribute(
      "href",
      `/api/jobs/${id}/artifacts/audio`,
    );
    const audio = requests.find(
      (r) => r.path.endsWith("/audio") && r.init?.method === "POST",
    );
    expect(JSON.parse(String(audio?.init?.body))).toMatchObject({
      reviewed: true,
      provider: "gtts",
      voices: { host: "us", guest_1: "co.uk" },
    });
  });

  it("rejects invalid uploads and exposes missing provider configuration", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string) =>
        reply(
          path === "/api/session"
            ? { authenticated: true, authentication_required: false }
            : path === "/api/capabilities"
              ? { ...caps, generation_ready: false }
              : { items: [], total: 0 },
        ),
      ),
    );
    render(<App />);
    await screen.findByRole("heading", { name: /a paper worth listening to/i });
    fireEvent.change(screen.getByLabelText("Research paper PDF"), {
      target: { files: [new File(["text"], "notes.txt")] },
    });
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Choose a PDF research paper.",
    );
    const large = new File(["%PDF"], "large.pdf");
    Object.defineProperty(large, "size", { value: 25 * 1024 * 1024 });
    fireEvent.change(screen.getByLabelText("Research paper PDF"), {
      target: { files: [large] },
    });
    expect(screen.getByRole("alert")).toHaveTextContent("smaller than 20 MiB");
    expect(
      screen.getByRole("button", { name: "Create transcript" }),
    ).toBeDisabled();
  });

  it("authenticates through the server session without browser token storage", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string, init?: RequestInit) => {
        if (path === "/api/session" && init?.method === "POST")
          return reply({ authenticated: true });
        if (path === "/api/session")
          return reply({ authenticated: false, authentication_required: true });
        if (path === "/api/capabilities") return reply(caps);
        return reply({ items: [], total: 0 });
      }),
    );
    render(<App />);
    await screen.findByRole("heading", { name: "Welcome back." });
    fireEvent.change(screen.getByLabelText("Access key"), {
      target: { value: "a-fixture-access-key" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Open workspace" }));
    await waitFor(() =>
      expect(
        screen.getByRole("heading", { name: /a paper worth listening to/i }),
      ).toBeInTheDocument(),
    );
    expect(localStorage.length).toBe(0);
  });
  it("confirms deletion in an in-app dialog and shows a missing episode", async () => {
    let deleted = false;
    window.history.replaceState({}, "", `/?episode=${id}`);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string, init?: RequestInit) => {
        if (path === "/api/session")
          return reply({ authenticated: true, authentication_required: false });
        if (path === "/api/capabilities") return reply(caps);
        if (path === `/api/jobs/${id}` && init?.method === "DELETE") {
          deleted = true;
          return reply({ deleted: true });
        }
        if (path === `/api/jobs/${id}`)
          return deleted ? reply({ detail: "Not found" }, 404) : reply(job);
        if (path.endsWith("/transcript")) return reply(transcript);
        return reply({ items: deleted ? [] : [job], total: deleted ? 0 : 1 });
      }),
    );
    const confirm = vi.fn();
    vi.stubGlobal("confirm", confirm);
    render(<App />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Delete episode" }),
    );
    const dialog = screen.getByRole("alertdialog");
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Keep episode" }),
    );
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete episode" }));
    fireEvent.click(
      within(screen.getByRole("alertdialog")).getByRole("button", {
        name: "Delete episode",
      }),
    );
    expect(
      await screen.findByRole("heading", {
        name: /a paper worth listening to/i,
      }),
    ).toBeInTheDocument();
    expect(deleted).toBe(true);
    expect(confirm).not.toHaveBeenCalled();

    cleanup();
    window.history.replaceState({}, "", `/?episode=${id}`);
    render(<App />);
    expect(
      await screen.findByRole("heading", { name: /isn’t here anymore/i }),
    ).toBeInTheDocument();
  });

  it("summarises the automated evidence review", async () => {
    window.history.replaceState({}, "", `/?episode=${id}`);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (path: string) => {
        if (path === "/api/session")
          return reply({ authenticated: true, authentication_required: false });
        if (path === "/api/capabilities") return reply(caps);
        if (path === `/api/jobs/${id}`) return reply(job);
        if (path.endsWith("/transcript"))
          return reply({
            ...transcript,
            provider: "groq",
            model: "writer",
            warnings: ["Speaking time is an estimate."],
            grounding_checks: [
              {
                reviewer: "groq",
                model: "independent-reviewer",
                verdicts: [
                  { sentence_id: "t0s0", verdict: "nonfactual", reason: "x" },
                  { sentence_id: "t1s0", verdict: "supported", reason: "y" },
                ],
              },
            ],
          });
        return reply({ items: [job], total: 1 });
      }),
    );
    render(<App />);
    fireEvent.click(await screen.findByRole("tab", { name: /Review notes/ }));
    const panel = screen.getByRole("tabpanel", { name: "Review notes" });
    expect(within(panel).getByText(/independent-reviewer/)).toBeInTheDocument();
    expect(
      within(panel).getByText("Speaking time is an estimate."),
    ).toBeInTheDocument();
    expect(
      within(panel).getByText("Supported by a source").nextSibling,
    ).toHaveTextContent("1");
  });
});
