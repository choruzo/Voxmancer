import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, type Health, type Job, type JobList, type Ready, type Stats, type SystemInfo } from "../api/client";
import { DashboardPage } from "./DashboardPage";

const mockState = vi.hoisted(() => ({
  stats: null as Stats | null,
  jobs: null as JobList | null,
  system: null as SystemInfo | null,
  ready: null as Ready | null,
  health: null as Health | null,
  status: "online" as "checking" | "online" | "degraded" | "offline" | "auth",
  error: null as unknown,
  refresh: vi.fn(),
  getStats: vi.fn(),
  listJobs: vi.fn(),
}));

vi.mock("../app/context", () => ({
  useApi: () => ({
    getStats: mockState.getStats,
    listJobs: mockState.listJobs,
  }),
  useBackend: () => ({
    status: mockState.status,
    health: mockState.health,
    ready: mockState.ready,
    system: mockState.system,
    error: mockState.error,
    refresh: mockState.refresh,
  }),
}));

const stats: Stats = {
  total_jobs: 42,
  by_status: {
    queued: 2,
    preprocessing: 1,
    running: 3,
    postprocessing: 1,
    cancelling: 1,
    completed: 30,
    failed: 4,
  },
  audio_seconds: 3725.5,
  average_rtf: 0.2874,
  queue_depth: 2,
  completed_last_24h: 7,
  failed_last_24h: 1,
};

const job: Job = {
  id: "12345678-90ab-cdef-1234-567890abcdef",
  status: "completed",
  engine: "crispasr",
  model: "large-v3",
  language: "es",
  transcript_mode: "verbatim",
  word_timestamps: true,
  progress: 1,
  error_code: null,
  error_message: null,
  audio_duration_s: 120,
  rtf: 0.2,
  result_expired: false,
  created_at: "2026-12-09T10:00:00Z",
  queued_at: "2026-12-09T10:00:00Z",
  started_at: "2026-12-09T10:00:05Z",
  finished_at: "2026-12-09T10:02:00Z",
};

const system: SystemInfo = {
  version: "1.2.3",
  host: "127.0.0.1",
  auth_required: true,
  engines: ["crispasr", "fake"],
  queue_depth: 2,
  limits: {
    max_upload_bytes: 25 * 1024 * 1024,
    max_multipart_overhead_bytes: 65_536,
    max_body_bytes: 27_525_120,
    max_duration_s: 3600,
    max_pending_jobs: 50,
    max_concurrent_jobs: 2,
    inference_timeout_s: 900,
    request_timeout_s: 30,
  },
  retention: {
    audio_s: 86_400,
    transcript_s: 604_800,
    artifact_s: 259_200,
    sweep_s: 3600,
  },
};

const ready: Ready = {
  ready: true,
  engines: [
    { id: "crispasr", health: { ok: true, version: "0.3.1", device: "cuda" } },
    { id: "fake", health: { ok: true } },
  ],
};

function renderPage() {
  return render(
    <MemoryRouter>
      <DashboardPage />
    </MemoryRouter>,
  );
}

function metricValue(label: string): string {
  const metric = screen.getByText(label).closest(".metric");
  if (!metric) throw new Error(`No se encontró la métrica ${label}`);
  return metric.querySelector(".metric-value")?.textContent ?? "";
}

beforeEach(() => {
  vi.clearAllMocks();
  mockState.stats = stats;
  mockState.jobs = { total: 1, items: [job] };
  mockState.system = system;
  mockState.ready = ready;
  mockState.health = { status: "ok" };
  mockState.status = "online";
  mockState.error = null;
  mockState.getStats.mockResolvedValue(stats);
  mockState.listJobs.mockResolvedValue({ total: 1, items: [job] });
});

describe("DashboardPage", () => {
  it("renders stats, service readiness, limits and recent job links", async () => {
    renderPage();

    expect(await screen.findByText("Trabajos totales")).toBeInTheDocument();
    expect(metricValue("Trabajos totales")).toBe("42");
    expect(metricValue("Trabajos activos")).toBe("8");
    expect(metricValue("Completados")).toBe("30");
    expect(metricValue("Fallidos")).toBe("4");
    expect(metricValue("Audio procesado")).toBe("1 h 02 min");
    expect(metricValue("RTF medio")).toBe("0,287");
    expect(metricValue("Profundidad de cola")).toBe("2");
    expect(metricValue("Completados últimas 24 h")).toBe("7");
    expect(metricValue("Fallidos últimas 24 h")).toBe("1");

    expect(screen.getByText("1.2.3")).toBeInTheDocument();
    expect(screen.getByText("127.0.0.1")).toBeInTheDocument();
    expect(screen.getByText("Requerida")).toBeInTheDocument();
    expect(screen.getAllByText("Listo")).toHaveLength(2);
    expect(screen.getByText(/versión 0\.3\.1/)).toBeInTheDocument();
    expect(screen.getByText(/dispositivo cuda/)).toBeInTheDocument();

    expect(screen.getByText("25 MB")).toBeInTheDocument();
    expect(screen.getByText("24 h 00 min")).toBeInTheDocument();
    expect(screen.getByText("168 h 00 min")).toBeInTheDocument();

    const jobLink = screen.getByRole("link", { name: `Abrir trabajo ${job.id}` });
    expect(jobLink).toHaveAttribute("href", `/jobs/${job.id}`);
    expect(screen.getByText("Completado")).toBeInTheDocument();
  });

  it("shows the zero and empty state with a link to create a transcription", async () => {
    mockState.getStats.mockResolvedValue({
      total_jobs: 0,
      by_status: {},
      audio_seconds: 0,
      average_rtf: null,
      queue_depth: 0,
      completed_last_24h: 0,
      failed_last_24h: 0,
    });
    mockState.listJobs.mockResolvedValue({ total: 0, items: [] });

    renderPage();

    expect(await screen.findByText("Trabajos totales")).toBeInTheDocument();
    expect(metricValue("Trabajos totales")).toBe("0");
    expect(metricValue("Trabajos activos")).toBe("0");
    expect(metricValue("Completados")).toBe("0");
    expect(metricValue("Fallidos")).toBe("0");
    expect(metricValue("Audio procesado")).toBe("0 s");
    expect(metricValue("RTF medio")).toBe("—");
    expect(metricValue("Profundidad de cola")).toBe("0");

    expect(screen.getByText("Todavía no hay trabajos")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Nueva transcripción" })).toHaveAttribute(
      "href",
      "/new",
    );
  });

  it("reports degraded readiness and the 503 state of the engines", async () => {
    mockState.ready = {
      ready: false,
      engines: [
        { id: "crispasr", health: { ok: false, missing: ["model"] } },
        { id: "fake", health: { ok: true } },
      ],
    };

    renderPage();

    expect(await screen.findByText("Trabajos totales")).toBeInTheDocument();
    expect(screen.getByText("Servicio degradado (HTTP 503)")).toBeInTheDocument();
    expect(screen.getByText("Degradado (HTTP 503)")).toBeInTheDocument();
    expect(screen.getByText("No disponible")).toBeInTheDocument();
    expect(screen.getByText("Listo")).toBeInTheDocument();
  });

  it("shows an error state and retries the stats request", async () => {
    const user = userEvent.setup();
    mockState.getStats
      .mockRejectedValueOnce(new ApiError(0, "network_error", "sin conexión"))
      .mockResolvedValueOnce(stats);
    mockState.listJobs.mockResolvedValue({ total: 0, items: [] });

    renderPage();

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("No se pudieron cargar las métricas");
    expect(alert).toHaveTextContent("No se pudo contactar con el backend.");

    await user.click(within(alert).getByRole("button", { name: "Reintentar" }));

    expect(await screen.findByText("Trabajos totales")).toBeInTheDocument();
    expect(metricValue("Trabajos totales")).toBe("42");
    expect(mockState.refresh).toHaveBeenCalledTimes(1);
    expect(mockState.getStats).toHaveBeenCalledTimes(2);
  });

  it("uses em dashes for limits and retention when the system info is unavailable", async () => {
    mockState.system = null;
    mockState.ready = null;
    mockState.health = null;

    renderPage();

    expect(await screen.findByText("Trabajos totales")).toBeInTheDocument();
    expect(screen.getByText("Sin datos de readiness")).toBeInTheDocument();
    expect(screen.getByText("Sin datos de /system.")).toBeInTheDocument();

    const limits = screen.getByText("Límites").closest("section");
    const retention = screen.getByText("Retención").closest("section");
    expect(limits).not.toBeNull();
    expect(retention).not.toBeNull();
    expect(within(limits as HTMLElement).getAllByText("—")).toHaveLength(8);
    expect(within(retention as HTMLElement).getAllByText("—")).toHaveLength(4);
  });
});
