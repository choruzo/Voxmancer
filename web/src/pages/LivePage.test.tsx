import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { LivePage } from "./LivePage";

const mocks = vi.hoisted(() => ({
  getLiveConfig: vi.fn(),
  createLiveTicket: vi.fn(),
}));

vi.mock("../app/context", () => ({
  useApi: () => ({
    getLiveConfig: mocks.getLiveConfig,
    createLiveTicket: mocks.createLiveTicket,
  }),
  useConnection: () => ({ baseUrl: "" }),
}));

const config = {
  protocol: "voxmancer.live",
  version: 1,
  sample_rate: 16_000,
  channels: 1,
  format: "s16le",
  frame_ms_min: 20,
  frame_ms_max: 200,
  partials_default: false,
  limits: {
    max_sessions: 2,
    max_session_s: 3600,
    max_frame_ms: 200,
    buffer_s: 30,
    max_segment_queue: 4,
  },
  vad: {
    threshold: 0.006,
    min_speech_ms: 120,
    min_silence_ms: 500,
    pre_roll_ms: 300,
    post_roll_ms: 300,
    max_segment_s: 25,
  },
  engines: [
    {
      id: "fake",
      models: ["fake-model"],
      languages: ["es", "auto"],
      transcript_modes: ["verbatim"],
      segment_timestamps: true,
      word_timestamps: true,
      word_resolution_ms: 10,
      native_streaming: false,
      max_concurrency: 1,
      device: "cpu",
    },
  ],
};

describe("LivePage", () => {
  it("renders the capture controls without simulating activity", async () => {
    mocks.getLiveConfig.mockResolvedValue(config);
    render(<LivePage />);
    expect(screen.getByRole("heading", { name: "Voxmancer Live" })).toBeInTheDocument();
    expect(screen.getByLabelText("Fuente de audio")).toBeInTheDocument();
    expect(screen.getByText("Sin voz")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Buscar micrófonos" })).toBeInTheDocument();
    expect(screen.getByLabelText(/Resultados provisionales/)).not.toBeChecked();
    expect(screen.getByRole("option", { name: "Micrófono predeterminado del sistema" })).toBeInTheDocument();
    expect(screen.getByRole("meter", { name: "Nivel de audio" })).toHaveAttribute(
      "aria-valuenow",
      "0",
    );
    expect(await screen.findByRole("option", { name: "fake-model" })).toBeInTheDocument();
  });
});
