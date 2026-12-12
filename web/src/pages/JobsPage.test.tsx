import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Job } from "../api/client";

const apiMock = vi.hoisted(() => ({
  listJobs: vi.fn(),
  cancelJob: vi.fn(),
  deleteJob: vi.fn(),
}));

const pollingMock = vi.hoisted(() => ({
  calls: [] as Array<{ intervalMs: number; enabled: boolean }>,
}));

vi.mock("../app/context", () => ({
  useApi: () => apiMock,
}));

vi.mock("../lib/usePolling", () => ({
  usePolling: (_callback: () => void, intervalMs: number, enabled = true) => {
    pollingMock.calls.push({ intervalMs, enabled });
  },
}));

import { JobsPage } from "./JobsPage";

const JOB_ID = "abcdef12-3456-7890-abcd-ef1234567890";

function makeJob(overrides: Partial<Job> = {}): Job {
  return {
    id: JOB_ID,
    status: "completed",
    engine: "faster-whisper",
    model: "large-v3",
    language: "es",
    transcript_mode: "verbatim",
    word_timestamps: true,
    priority: 0,
    source: "file",
    progress: 1,
    error_code: null,
    error_message: null,
    audio_duration_s: 12.5,
    rtf: 0.4,
    result_expired: false,
    created_at: "2026-01-01T10:00:00Z",
    queued_at: "2026-01-01T10:00:00Z",
    started_at: "2026-01-01T10:00:01Z",
    finished_at: "2026-01-01T10:00:10Z",
    ...overrides,
  };
}

function renderPage() {
  return render(
    <MemoryRouter>
      <JobsPage />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  apiMock.listJobs.mockReset();
  apiMock.cancelJob.mockReset();
  apiMock.deleteJob.mockReset();
  pollingMock.calls.length = 0;
});

describe("JobsPage", () => {
  it("loads the first page and renders the table", async () => {
    apiMock.listJobs.mockResolvedValue({ items: [makeJob()], total: 1 });
    renderPage();

    expect(await screen.findByRole("link", { name: "abcdef12" })).toHaveAttribute(
      "href",
      `/jobs/${JOB_ID}`,
    );
    expect(apiMock.listJobs).toHaveBeenCalledWith({
      status: undefined,
      limit: 50,
      offset: 0,
    });
    expect(screen.getByRole("columnheader", { name: "Estado" })).toBeInTheDocument();
    expect(screen.getByText("faster-whisper")).toBeInTheDocument();
    expect(screen.getByText(/large-v3/)).toBeInTheDocument();
    expect(screen.getByText("0:10")).toBeInTheDocument();
    expect(screen.getByText("Mostrando 1–1 de 1")).toBeInTheDocument();
  });

  it("queries the selected status and resets the offset", async () => {
    const user = userEvent.setup();
    apiMock.listJobs.mockResolvedValue({ items: [makeJob()], total: 120 });
    renderPage();

    await screen.findByRole("link", { name: "abcdef12" });
    await user.click(screen.getByRole("button", { name: "Página siguiente" }));
    await waitFor(() =>
      expect(apiMock.listJobs).toHaveBeenLastCalledWith({
        status: undefined,
        limit: 50,
        offset: 50,
      }),
    );

    await user.selectOptions(screen.getByLabelText("Estado"), "failed");
    await waitFor(() =>
      expect(apiMock.listJobs).toHaveBeenLastCalledWith({
        status: "failed",
        limit: 50,
        offset: 0,
      }),
    );
  });

  it("enables polling while a job is active", async () => {
    apiMock.listJobs.mockResolvedValue({
      items: [makeJob({ status: "running", finished_at: null })],
      total: 1,
    });
    renderPage();

    await screen.findByRole("link", { name: "abcdef12" });
    await waitFor(() =>
      expect(pollingMock.calls.some((call) => call.enabled)).toBe(true),
    );
    expect(pollingMock.calls.some((call) => call.intervalMs === 5_000)).toBe(true);
  });

  it("does not poll when every job is terminal", async () => {
    apiMock.listJobs.mockResolvedValue({
      items: [makeJob({ status: "completed" })],
      total: 1,
    });
    renderPage();

    await screen.findByRole("link", { name: "abcdef12" });
    expect(pollingMock.calls.every((call) => call.enabled === false)).toBe(true);
  });

  it("cancels a job after confirmation and reloads", async () => {
    const user = userEvent.setup();
    const job = makeJob({ status: "running", finished_at: null });
    apiMock.listJobs.mockResolvedValue({ items: [job], total: 1 });
    apiMock.cancelJob.mockResolvedValue({ ...job, status: "cancelling" });
    renderPage();

    await screen.findByRole("link", { name: "abcdef12" });
    await user.click(
      screen.getByRole("button", { name: "Cancelar trabajo abcdef12" }),
    );

    const dialog = await screen.findByRole("dialog");
    expect(
      within(dialog).getByRole("heading", { name: "Cancelar trabajo" }),
    ).toBeInTheDocument();
    expect(apiMock.cancelJob).not.toHaveBeenCalled();

    await user.click(
      within(dialog).getByRole("button", { name: "Solicitar cancelación" }),
    );
    await waitFor(() => expect(apiMock.cancelJob).toHaveBeenCalledWith(job.id));
    await waitFor(() => expect(apiMock.listJobs).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("deletes a terminal job after confirmation and reloads", async () => {
    const user = userEvent.setup();
    const job = makeJob({ status: "completed" });
    apiMock.listJobs.mockResolvedValue({ items: [job], total: 1 });
    apiMock.deleteJob.mockResolvedValue(undefined);
    renderPage();

    await screen.findByRole("link", { name: "abcdef12" });
    await user.click(
      screen.getByRole("button", { name: "Eliminar trabajo abcdef12" }),
    );

    const dialog = await screen.findByRole("dialog");
    expect(
      within(dialog).getByRole("heading", { name: "Eliminar trabajo" }),
    ).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Eliminar" }));
    await waitFor(() => expect(apiMock.deleteJob).toHaveBeenCalledWith(job.id));
    await waitFor(() => expect(apiMock.listJobs).toHaveBeenCalledTimes(2));
  });

  it("shows the error code and a readable message for failed jobs", async () => {
    apiMock.listJobs.mockResolvedValue({
      items: [
        makeJob({
          status: "failed",
          error_code: "engine_timeout",
          error_message: "inference timed out",
        }),
      ],
      total: 1,
    });
    renderPage();

    expect(await screen.findByText("engine_timeout")).toBeInTheDocument();
    expect(
      screen.getByText(/El motor superó el tiempo máximo de inferencia/),
    ).toBeInTheDocument();
  });

  it("shows an empty state with a link to create a job", async () => {
    apiMock.listJobs.mockResolvedValue({ items: [], total: 0 });
    renderPage();

    expect(
      await screen.findByText("Todavía no hay trabajos"),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Nueva transcripción" })).toHaveAttribute(
      "href",
      "/new",
    );
  });
});
