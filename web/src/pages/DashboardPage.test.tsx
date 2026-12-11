import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, type Health, type Job, type JobList, type Ready, type Resources, type Stats, type SystemInfo } from "../api/client";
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
  weighted_rtf: 0.2631,
  inference_seconds: 120.5,
  queue_depth: 2,
  completed_last_24h: 7,
  failed_last_24h: 1,
  retained: {
    total_jobs: 42,
    by_status: { queued: 2, completed: 30, failed: 4 },
    audio_seconds: 3725.5,
    average_rtf: 0.2874,
    weighted_rtf: 0.2631,
    inference_seconds: 120.5,
    completed_last_24h: 7,
    failed_last_24h: 1,
  },
  historical: {
    total_jobs: 120,
    completed_jobs: 100,
    failed_jobs: 12,
    cancelled_jobs: 8,
    audio_seconds: 9000.0,
    inference_seconds: 300.0,
    average_rtf: 0.3,
    weighted_rtf: 0.29,
    completed_last_24h: 9,
    failed_last_24h: 2,
    since: "2026-12-01T00:00:00Z",
    as_of: "2026-12-10T00:00:00Z",
  },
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
  priority: 0,
  source: "file",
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
  resources: {
    cpu_utilization: 0.125,
    process_rss_bytes: 134_217_728,
    inference_rss_bytes: null,
    memory: {
      total_bytes: 11_811_160_064,
      available_bytes: 3_221_225_472,
    },
    disk: {
      utilization: 0.61,
      data_dir_bytes: {
        audio: 1_048_576,
        artifacts: 2_097_152,
        work: 524_288,
        database: 3_145_728,
        wal: 1_048_576,
        total: 7_864_320,
      },
    },
    temperature_celsius: [{ sensor: "k10temp:temp1", celsius: 48.0 }],
    energy_joules: null,
    gpu: [
      {
        vendor: "amd",
        device: 0,
        available: false,
        reason: "not_configured",
        detail: null,
        metrics: null,
      },
    ],
    available: {
      cpu: true,
      memory: true,
      disk: true,
      temperature: true,
      energy: false,
      inference_rss: false,
      gpu: false,
    },
    unavailable_reason: {
      energy: "no_rapl_counter",
      inference_rss: "no_active_inference_process",
      gpu: "not_configured",
    },
  },
  metrics: { prometheus: "/metrics", availability: { gpu: false } },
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

function resourcesSection(): HTMLElement {
  const heading = screen.getByText("Recursos");
  const section = heading.closest("section");
  if (!section) throw new Error("No se encontró la tarjeta de recursos");
  return section as HTMLElement;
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
    expect(metricValue("RTF ponderado")).toBe("0,263");
    expect(metricValue("Segundos de motor")).toBe("120,5");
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
    expect(screen.getByText("7 días")).toBeInTheDocument();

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
      weighted_rtf: null,
      inference_seconds: 0,
      queue_depth: 0,
      completed_last_24h: 0,
      failed_last_24h: 0,
      retained: {
        total_jobs: 0,
        by_status: {},
        audio_seconds: 0,
        average_rtf: null,
        weighted_rtf: null,
        inference_seconds: 0,
        completed_last_24h: 0,
        failed_last_24h: 0,
      },
      historical: {
        total_jobs: 0,
        completed_jobs: 0,
        failed_jobs: 0,
        cancelled_jobs: 0,
        audio_seconds: 0,
        inference_seconds: 0,
        average_rtf: null,
        weighted_rtf: null,
        completed_last_24h: 0,
        failed_last_24h: 0,
        since: null,
        as_of: null,
      },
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
    expect(metricValue("RTF ponderado")).toBe("—");
    expect(metricValue("Segundos de motor")).toBe("0");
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

  it("shows average and weighted RTF as distinct, labelled metrics", async () => {
    renderPage();

    expect(await screen.findByText("Trabajos totales")).toBeInTheDocument();
    const average = metricValue("RTF medio");
    const weighted = metricValue("RTF ponderado");
    expect(average).toBe("0,287");
    expect(weighted).toBe("0,263");
    expect(average).not.toBe(weighted);
    expect(screen.getByText(/no es la media/)).toBeInTheDocument();
  });

  it("renders host resources as percentages and bytes", async () => {
    renderPage();

    expect(await screen.findByText("Trabajos totales")).toBeInTheDocument();
    const section = resourcesSection();

    expect(within(section).getByText("12,5 %")).toBeInTheDocument();
    expect(within(section).getByText("3.0 GB de 11 GB")).toBeInTheDocument();
    expect(within(section).getByText("128 MB")).toBeInTheDocument();
    expect(within(section).getByText("61 %")).toBeInTheDocument();

    expect(within(section).getByText("1.0 MB")).toBeInTheDocument();
    expect(within(section).getByText("2.0 MB")).toBeInTheDocument();
    expect(within(section).getByText("4.0 MB")).toBeInTheDocument();
    expect(within(section).getByText("512 KB")).toBeInTheDocument();
    expect(within(section).getByText("7.5 MB")).toBeInTheDocument();

    expect(within(section).getByText("48 °C")).toBeInTheDocument();
  });

  it("shows No disponible for unknown resources instead of zero", async () => {
    const unknown: Resources = {
      cpu_utilization: null,
      process_rss_bytes: null,
      inference_rss_bytes: null,
      memory: { total_bytes: null, available_bytes: null },
      disk: { utilization: null, data_dir_bytes: null },
      temperature_celsius: [],
      energy_joules: null,
      gpu: [],
      available: {
        cpu: false,
        memory: false,
        disk: false,
        temperature: false,
        energy: false,
        inference_rss: false,
        gpu: false,
      },
      unavailable_reason: {
        cpu: "sampling_error",
        memory: "sampling_error",
        disk: "sampling_error",
        gpu: "no_device",
      },
    };
    mockState.system = { ...system, resources: unknown };

    renderPage();

    expect(await screen.findByText("Trabajos totales")).toBeInTheDocument();
    const section = resourcesSection();

    expect(within(section).getAllByText(/No disponible/).length).toBeGreaterThanOrEqual(4);
    expect(within(section).queryByText("0 %")).toBeNull();
    expect(within(section).queryByText("0 B")).toBeNull();
    expect(within(section).getByText("Sin GPU compatible detectada.")).toBeInTheDocument();
  });

  it("shows the GPU unavailable reason when there is no compatible device", async () => {
    renderPage();

    expect(await screen.findByText("Trabajos totales")).toBeInTheDocument();
    const section = resourcesSection();

    expect(within(section).getByText("amd · dispositivo 0")).toBeInTheDocument();
    expect(within(section).getByText("No disponible: not_configured")).toBeInTheDocument();
  });

  it("shows real GPU metrics when the device is available", async () => {
    const resources: Resources = {
      ...(system.resources as Resources),
      gpu: [
        {
          vendor: "amd",
          device: 0,
          available: true,
          reason: null,
          detail: null,
          metrics: {
            memory_used_bytes: 2 * 1024 ** 3,
            memory_total_bytes: 8 * 1024 ** 3,
            utilization_ratio: 0.525,
            temperature_celsius: 65,
            power_watts: 120,
            source: "rocm",
          },
        },
      ],
    };
    mockState.system = { ...system, resources };

    renderPage();

    expect(await screen.findByText("Trabajos totales")).toBeInTheDocument();
    const section = resourcesSection();

    expect(within(section).getByText(/utilización 52,5 %/)).toBeInTheDocument();
    expect(within(section).getByText(/VRAM 2.0 GB de 8.0 GB/)).toBeInTheDocument();
    expect(within(section).getByText(/65 °C/)).toBeInTheDocument();
    expect(within(section).getByText(/120 W/)).toBeInTheDocument();
  });
});
