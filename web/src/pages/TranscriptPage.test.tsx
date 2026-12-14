import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Job, Result } from "../api/client";
import { TranscriptPage } from "./TranscriptPage";

const { api } = vi.hoisted(() => ({
  api: {
    listAnalysis: vi.fn(),
    getSystem: vi.fn(),
    getJob: vi.fn(),
    getResult: vi.fn(),
    editResult: vi.fn(),
    getAudioStream: vi.fn(),
    downloadExport: vi.fn(),
  },
}));

vi.mock("../app/context", () => ({ useApi: () => api }));

const JOB_ID = "job-abcdef123";

const JOB: Job = {
  id: JOB_ID,
  status: "completed",
  engine: "faster-whisper",
  model: "small",
  language: "es",
  transcript_mode: "verbatim",
  word_timestamps: true,
  progress: 100,
  priority: 0,
  source: "file",
  engine_version: "1.2.0",
  device: "cpu",
  language_detected: "es",
  word_resolution_ms: 20,
  error_code: null,
  error_message: null,
  audio_duration_s: 12.5,
  rtf: 0.25,
  result_expired: false,
  created_at: "2026-12-09T10:00:00Z",
  queued_at: "2026-12-09T10:00:00Z",
  started_at: "2026-12-09T10:00:01Z",
  finished_at: "2026-12-09T10:00:20Z",
};

const RESULT: Result = {
  schema_version: "1",
  job_id: JOB_ID,
  text: "Hola mundo. Segunda parte.",
  language: "es",
  language_detected: "es",
  duration_s: 12.5,
  segments: [
    {
      index: 0,
      start: 0,
      end: 2.5,
      text: "Hola mundo.",
      edited: null,
      words: [
        { text: "Hola", start: 0, end: 1 },
        { text: "mundo.", start: 1, end: 2.5 },
      ],
    },
    {
      index: 1,
      start: 2.5,
      end: 5,
      text: "Segunda parte.",
      edited: null,
      words: [],
    },
  ],
  word_timestamps: { enabled: true, resolution_ms: 20 },
  engine: { id: "faster-whisper", version: "1.2.0" },
  warnings: [{ code: "low_confidence", message: "Segmento 2 con baja confianza" }],
};

function renderPage() {
  return render(
    <MemoryRouter initialEntries={[`/jobs/${JOB_ID}`]}>
      <Routes>
        <Route path="/jobs/:jobId" element={<TranscriptPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  api.getJob.mockResolvedValue(JOB);
  api.listAnalysis.mockResolvedValue([]);
  api.getSystem.mockResolvedValue({});
  api.getResult.mockResolvedValue(RESULT);
  api.getAudioStream.mockResolvedValue({
    url: `/api/v1/jobs/${JOB_ID}/audio?token=test-token`,
    expiresAt: new Date(Date.now() + 60_000).toISOString(),
  });
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    writable: true,
    value: vi.fn(() => "blob:mock"),
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    writable: true,
    value: vi.fn(),
  });
});

describe("TranscriptPage", () => {
  it("renders metadata, warnings and the segment text with word timestamps", async () => {
    renderPage();

    expect(await screen.findByRole("button", { name: "Hola" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "mundo." })).toBeInTheDocument();
    expect(screen.getByText("Segunda parte.")).toBeInTheDocument();

    expect(screen.getByText("faster-whisper · 1.2.0")).toBeInTheDocument();
    expect(screen.getByText("small")).toBeInTheDocument();
    expect(screen.getByText("Completado")).toBeInTheDocument();
    expect(screen.getByText("0,25")).toBeInTheDocument();
    expect(screen.getByText("low_confidence")).toBeInTheDocument();
    expect(screen.getByText(/Segmento 2 con baja confianza/)).toBeInTheDocument();
  });

  it("seeks the audio when a segment timestamp is clicked", async () => {
    const user = userEvent.setup();
    const { container } = renderPage();

    expect(await screen.findByRole("button", { name: "Hola" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cargar audio" }));

    const audio = await waitFor(() => {
      const element = container.querySelector("audio");
      expect(element).not.toBeNull();
      return element as HTMLAudioElement;
    });
    expect(api.getAudioStream).toHaveBeenCalledWith(JOB_ID);

    await user.click(screen.getByRole("button", { name: "Ir a 00:02.500" }));
    expect(audio.currentTime).toBe(2.5);
  });

  it("renews the playback token repeatedly without false expiry", async () => {
    const user = userEvent.setup();
    const { container } = renderPage();
    await screen.findByRole("button", { name: "Hola" });
    await user.click(screen.getByRole("button", { name: "Cargar audio" }));
    const audio = await waitFor(() => {
      const element = container.querySelector("audio");
      expect(element).not.toBeNull();
      return element as HTMLAudioElement;
    });
    expect(api.getAudioStream).toHaveBeenCalledTimes(1);

    fireEvent.error(audio);
    fireEvent.error(audio);
    fireEvent.error(audio);
    await waitFor(() => expect(api.getAudioStream).toHaveBeenCalledTimes(4));
    expect(screen.queryByText(/ha caducado/i)).not.toBeInTheDocument();

    fireEvent.error(audio);
    await waitFor(() => expect(screen.getByText(/ha caducado/i)).toBeInTheDocument());
  });

  it("sends the edited segment text and keeps the original visible", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByRole("button", { name: "Hola" });
    await user.click(screen.getByRole("button", { name: "Editar segmento 1" }));

    const editor = screen.getByRole("textbox", { name: "Texto del segmento 1" });
    await user.clear(editor);
    await user.type(editor, "Hola mundo editado.");

    api.editResult.mockResolvedValueOnce({
      ...RESULT,
      text: "Hola mundo editado. Segunda parte.",
      segments: [
        {
          ...RESULT.segments[0],
          text: "Hola mundo editado.",
          edited: "Hola mundo editado.",
          original: "Hola mundo.",
        },
        RESULT.segments[1],
      ],
    });

    await user.click(screen.getByRole("button", { name: "Guardar" }));

    expect(api.editResult).toHaveBeenCalledWith(JOB_ID, [
      { index: 0, text: "Hola mundo editado." },
    ]);
    expect(await screen.findByText("Hola mundo editado.")).toBeInTheDocument();
    expect(screen.getByText("Editado")).toBeInTheDocument();
    expect(screen.getByText(/Original: Hola mundo\./)).toBeInTheDocument();
  });

  it("downloads the selected export format", async () => {
    const user = userEvent.setup();
    const clickSpy = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);
    api.downloadExport.mockResolvedValue({
      blob: new Blob(["texto"]),
      filename: `${JOB_ID}.txt`,
    });

    renderPage();
    await screen.findByRole("button", { name: "Hola" });

    await user.click(screen.getByRole("button", { name: "TXT" }));

    expect(api.downloadExport).toHaveBeenCalledWith(JOB_ID, "txt", {
      template: undefined,
      speakers: false,
    });
    expect(URL.createObjectURL).toHaveBeenCalled();
    expect(clickSpy).toHaveBeenCalledTimes(1);
  });

  it("shows a clear banner when the result expired and does not request it", async () => {
    api.getJob.mockResolvedValue({ ...JOB, result_expired: true });

    renderPage();

    expect(await screen.findByText("Transcripción caducada")).toBeInTheDocument();
    expect(api.getResult).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: "Hola" })).not.toBeInTheDocument();
  });
});

it("FR-96 loads the player at the cited segment and seeks again without a new URL", async () => {
  const user = userEvent.setup();
  api.listAnalysis.mockResolvedValue([{
    kind: "llm", profile: "minutes", status: "succeeded", id: "minutes",
    result: { result: { decisions: [{ text: "Publicar", segment_ids: [1, 0] }] } },
  }]);
  const { container } = renderPage();
  await user.click(await screen.findByRole("button", { name: "Ir a la cita 00:02.500" }));
  const audio = await waitFor(() => {
    const node = container.querySelector("audio");
    expect(node).toBeInTheDocument();
    return node!;
  });
  fireEvent.loadedMetadata(audio);
  expect(audio.currentTime).toBe(2.5);
  await user.click(screen.getByRole("button", { name: "Ir a la cita 00:00.000" }));
  expect(audio.currentTime).toBe(0);
  expect(api.getAudioStream).toHaveBeenCalledTimes(1);
});
