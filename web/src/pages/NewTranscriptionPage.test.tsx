import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, type Capabilities, type SystemInfo } from "../api/client";

const mocks = vi.hoisted(() => ({
  api: {
    listEngines: vi.fn(),
    uploadJob: vi.fn(),
    getSystem: vi.fn(),
  },
  backend: {
    status: "online",
    health: null,
    ready: null,
    system: null as SystemInfo | null,
    error: null as unknown,
    refresh: vi.fn(),
  },
  navigate: vi.fn(),
}));

vi.mock("../app/context", () => ({
  useApi: () => mocks.api,
  useBackend: () => mocks.backend,
}));

vi.mock("react-router-dom", async (importOriginal) => {
  const actual = await importOriginal<typeof import("react-router-dom")>();
  return { ...actual, useNavigate: () => mocks.navigate };
});

import { NewTranscriptionPage } from "./NewTranscriptionPage";

const ENGINE_ALPHA: Capabilities = {
  id: "alpha",
  models: ["alpha-base", "alpha-large"],
  languages: ["es", "en", "auto"],
  transcript_modes: ["verbatim", "clean"],
  segment_timestamps: true,
  word_timestamps: true,
  word_resolution_ms: 10,
  native_streaming: false,
  max_concurrency: 1,
  device: "cpu",
};

const ENGINE_BETA: Capabilities = {
  id: "beta",
  models: ["beta-small"],
  languages: ["es"],
  transcript_modes: ["verbatim"],
  segment_timestamps: true,
  word_timestamps: false,
  word_resolution_ms: null,
  native_streaming: false,
  max_concurrency: 1,
  device: "cpu",
};

function makeSystem(maxUploadBytes = 10 * 1024 * 1024): SystemInfo {
  return {
    version: "0.1.0",
    host: "test",
    auth_required: false,
    engines: ["alpha"],
    queue_depth: 0,
    limits: {
      max_upload_bytes: maxUploadBytes,
      max_multipart_overhead_bytes: 65536,
      max_body_bytes: maxUploadBytes + 65536,
      max_duration_s: 7200,
      max_pending_jobs: 10,
      max_concurrent_jobs: 1,
      inference_timeout_s: 600,
      request_timeout_s: 30,
    },
    retention: {
      audio_s: 86400,
      transcript_s: 86400,
      artifact_s: 86400,
      sweep_s: 600,
    },
  };
}

function fileWithSize(name: string, type: string, size: number): File {
  const file = new File(["sample"], name, { type });
  Object.defineProperty(file, "size", { value: size });
  return file;
}

const getFileInput = () =>
  screen.getByLabelText("Archivo de audio o vídeo") as HTMLInputElement;

beforeEach(() => {
  mocks.api.listEngines.mockReset();
  mocks.api.uploadJob.mockReset();
  mocks.api.getSystem.mockReset();
  mocks.navigate.mockReset();
  mocks.backend.refresh.mockReset();
  mocks.backend.status = "online";
  mocks.backend.system = makeSystem();
  mocks.backend.error = null;
});

describe("NewTranscriptionPage", () => {
  it("renders only declared capabilities and resets options when the engine changes", async () => {
    const user = userEvent.setup();
    mocks.api.listEngines.mockResolvedValue([ENGINE_ALPHA, ENGINE_BETA]);

    render(<NewTranscriptionPage />);

    const engineSelect = await screen.findByLabelText("Motor");
    expect(engineSelect).toHaveValue("alpha");
    expect(screen.getByRole("option", { name: "alpha" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "beta" })).toBeInTheDocument();

    expect(screen.getByLabelText("Modelo")).toHaveValue("alpha-base");
    expect(screen.getByLabelText("Idioma")).toHaveValue("auto");
    expect(screen.getByLabelText("Modo de transcripción")).toHaveValue("verbatim");
    expect(screen.getByRole("checkbox", { name: /Timestamps por palabra/ })).toBeChecked();

    await user.selectOptions(engineSelect, "beta");

    await waitFor(() => expect(screen.getByLabelText("Modelo")).toHaveValue("beta-small"));
    expect(screen.getByLabelText("Idioma")).toHaveValue("es");
    expect(screen.getByLabelText("Modo de transcripción")).toHaveValue("verbatim");
    expect(screen.queryByRole("checkbox", { name: /Timestamps por palabra/ })).not.toBeInTheDocument();
  });

  it("rejects a file larger than the configured limit before uploading", async () => {
    mocks.api.listEngines.mockResolvedValue([ENGINE_ALPHA]);
    mocks.backend.system = makeSystem(1024);

    render(<NewTranscriptionPage />);

    await screen.findByText(/Tamaño máximo: 1\.0 KB/);
    const oversized = fileWithSize("grande.wav", "audio/wav", 2048);
    fireEvent.change(getFileInput(), { target: { files: [oversized] } });

    expect(screen.getByRole("alert")).toHaveTextContent(
      /El fichero ocupa 2\.0 KB y el máximo configurado es 1\.0 KB/,
    );
    expect(screen.getByRole("button", { name: "Iniciar transcripción" })).toBeDisabled();
    expect(mocks.api.uploadJob).not.toHaveBeenCalled();
  });

  it("uploads the selected options, shows real progress and navigates to the job", async () => {
    const user = userEvent.setup();
    mocks.api.listEngines.mockResolvedValue([ENGINE_ALPHA]);

    let resolveUpload!: (value: { id: string; status: string }) => void;
    mocks.api.uploadJob.mockImplementation(
      (_file: File, _fields: unknown, options: { onProgress?: (value: number | null) => void }) => {
        options.onProgress?.(0.42);
        return new Promise((resolve) => {
          resolveUpload = resolve;
        });
      },
    );

    render(<NewTranscriptionPage />);

    await screen.findByLabelText("Modelo");
    await user.selectOptions(screen.getByLabelText("Modelo"), "alpha-large");
    await user.selectOptions(screen.getByLabelText("Idioma"), "en");
    await user.selectOptions(screen.getByLabelText("Modo de transcripción"), "clean");

    const file = fileWithSize("entrevista.wav", "audio/wav", 4096);
    fireEvent.change(getFileInput(), { target: { files: [file] } });

    expect(screen.getByText("entrevista.wav")).toBeInTheDocument();
    expect(screen.getByText(/4\.0 KB · audio\/wav · WAV/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Iniciar transcripción" }));

    await waitFor(() => expect(mocks.api.uploadJob).toHaveBeenCalledTimes(1));
    expect(mocks.api.uploadJob).toHaveBeenCalledWith(
      file,
      {
        engine_id: "alpha",
        model: "alpha-large",
        language: "en",
        transcript_mode: "clean",
        word_timestamps: true,
      },
      expect.objectContaining({
        signal: expect.anything(),
        onProgress: expect.any(Function),
      }),
    );

    expect(await screen.findByRole("progressbar", { name: "Progreso de subida" })).toHaveValue(42);
    expect(screen.getByText("42 %")).toBeInTheDocument();

    resolveUpload({ id: "job-1", status: "queued" });

    await waitFor(() => expect(mocks.navigate).toHaveBeenCalledWith("/jobs/job-1"));
  });

  it("aborts an in-flight upload through the AbortController", async () => {
    const user = userEvent.setup();
    mocks.api.listEngines.mockResolvedValue([ENGINE_ALPHA]);

    let signal: AbortSignal | undefined;
    mocks.api.uploadJob.mockImplementation(
      (_file: File, _fields: unknown, options: { signal?: AbortSignal }) => {
        signal = options.signal;
        return new Promise((_resolve, reject) => {
          options.signal?.addEventListener("abort", () => {
            reject(new ApiError(0, "aborted", "La subida se canceló"));
          });
        });
      },
    );

    render(<NewTranscriptionPage />);

    await screen.findByLabelText("Modelo");
    const file = fileWithSize("entrevista.wav", "audio/wav", 4096);
    fireEvent.change(getFileInput(), { target: { files: [file] } });
    await user.click(screen.getByRole("button", { name: "Iniciar transcripción" }));

    const abortButton = await screen.findByRole("button", { name: "Cancelar subida" });
    await user.click(abortButton);

    await waitFor(() => expect(signal?.aborted).toBe(true));
    expect(await screen.findByText("Subida cancelada")).toBeInTheDocument();
    expect(screen.getByText("La operación se canceló.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Iniciar transcripción" })).toBeEnabled();
  });
});
