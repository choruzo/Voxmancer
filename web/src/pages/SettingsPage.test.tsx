import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { KeyCreated, KeyInfo, ResidentSettings } from "../api/client";
import { SettingsPage } from "./SettingsPage";

const mockApi = vi.hoisted(() => ({
  listKeys: vi.fn(),
  createKey: vi.fn(),
  rotateKey: vi.fn(),
  revokeKey: vi.fn(),
  setResidentTimeout: vi.fn(),
  resident: null as ResidentSettings | null,
}));

vi.mock("../app/context", () => ({
  useApi: () => mockApi,
  useAuth: () => ({
    apiKey: "vox_test",
    needsKey: false,
    setApiKey: vi.fn(),
    clearApiKey: vi.fn(),
    requireKey: vi.fn(),
    markAuthenticated: vi.fn(),
  }),
  useConnection: () => ({ baseUrl: "", setBaseUrl: vi.fn() }),
  useBackend: () => ({
    system: {
      version: "0.0.0",
      host: "127.0.0.1",
      auth_required: true,
      engines: ["fake"],
      resident: mockApi.resident,
      queue_depth: 0,
      limits: {
        max_upload_bytes: 1024,
        max_multipart_overhead_bytes: 512,
        max_body_bytes: 1536,
        max_duration_s: 3600,
        max_pending_jobs: 32,
        max_concurrent_jobs: 1,
        inference_timeout_s: 3600,
        request_timeout_s: 300,
      },
      retention: { audio_s: 86400, transcript_s: 2592000, artifact_s: 604800, sweep_s: 300 },
    },
    refresh: vi.fn(),
    error: null,
    status: "online",
    health: { status: "ok" },
    ready: { ready: true, engines: [] },
  }),
  useTheme: () => ({ theme: "dark", setTheme: vi.fn(), toggle: vi.fn() }),
}));

const key: KeyInfo = {
  id: "k1",
  name: "ui-key",
  scopes: ["read", "write"],
  created_at: "2026-12-10T10:00:00",
  last_used_at: null,
  revoked_at: null,
};

const created: KeyCreated = {
  id: "k2",
  name: "integracion",
  key: "vox_new_secret",
  scopes: ["read", "write"],
  created_at: "2026-12-10T10:05:00",
};

beforeEach(() => {
  vi.clearAllMocks();
  mockApi.resident = null;
  mockApi.listKeys.mockResolvedValue([key]);
  mockApi.createKey.mockResolvedValue(created);
  mockApi.rotateKey.mockResolvedValue(created);
  mockApi.revokeKey.mockResolvedValue(undefined);
});

describe("SettingsPage", () => {
  const resident = {
    idle_timeout_s: 300, default_idle_timeout_s: 300, overridden: false,
    loaded_workers: 1, max_workers: 2, editable: true,
  };

  it("saves the idle limit in the backend and restores the operator default", async () => {
    const user = userEvent.setup();
    mockApi.resident = resident;
    mockApi.setResidentTimeout.mockImplementation(async (seconds: number | null) => {
      mockApi.resident = {
        ...resident, idle_timeout_s: seconds ?? 300, overridden: seconds !== null,
      };
      return mockApi.resident;
    });
    const { rerender } = render(<SettingsPage />);
    const input = screen.getByRole("spinbutton", { name: /Tiempo de inactividad/ });
    const save = screen.getByRole("button", { name: "Guardar tiempo" });
    expect(input).toHaveValue(300);
    expect(save).toBeDisabled();
    expect(screen.getByText("Copias en memoria · 1 de 2")).toBeInTheDocument();
    for (const invalid of ["0", "1.5", "86401"]) {
      await user.clear(input);
      await user.type(input, invalid);
      expect(save).toBeDisabled();
    }
    await user.clear(input);
    await user.type(input, "90");
    rerender(<SettingsPage />);
    expect(input).toHaveValue(90);
    await user.click(save);
    expect(mockApi.setResidentTimeout).toHaveBeenCalledWith(90);
    expect(await screen.findByText(/guardado en el servidor \(90 s\)/)).toBeInTheDocument();
    // The global status poll may still be busy with the previous snapshot.
    expect(input).toHaveValue(90);
    expect(save).toBeDisabled();
    expect(screen.getByText("Ajustes web")).toBeInTheDocument();
    rerender(<SettingsPage />);
    await user.click(screen.getByRole("button", { name: /Restaurar valor del servidor/ }));
    expect(mockApi.setResidentTimeout).toHaveBeenLastCalledWith(null);
    rerender(<SettingsPage />);
    expect(input).toHaveValue(300);
  });

  it("keeps the draft on failure and shows a read-only setting without admin", async () => {
    const user = userEvent.setup();
    mockApi.resident = resident;
    mockApi.setResidentTimeout.mockRejectedValueOnce(new Error("storage error"));
    const { rerender } = render(<SettingsPage />);
    const input = screen.getByRole("spinbutton", { name: /Tiempo de inactividad/ });
    await user.clear(input);
    await user.type(input, "60");
    await user.click(screen.getByRole("button", { name: "Guardar tiempo" }));
    expect(await screen.findByText(/No se pudo guardar el tiempo/)).toBeInTheDocument();
    expect(input).toHaveValue(60);
    mockApi.resident = { ...resident, editable: false };
    rerender(<SettingsPage />);
    expect(screen.getByRole("spinbutton", { name: /Tiempo de inactividad/ })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Guardar tiempo" })).not.toBeInTheDocument();
  });

  it("shows the real backend limits and retention", async () => {
    render(<SettingsPage />);
    expect(await screen.findByText("1.0 KB")).toBeInTheDocument();
    expect(screen.getByText("30 días")).toBeInTheDocument();
    expect(screen.queryByRole("spinbutton", { name: /Tiempo de inactividad/ })).toBeNull();
  });

  it("creates a key and shows the secret once", async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);
    await screen.findByText("ui-key");

    await user.type(screen.getByLabelText("Nombre"), "integracion");
    await user.click(screen.getByRole("button", { name: "Crear clave" }));

    await waitFor(() =>
      expect(mockApi.createKey).toHaveBeenCalledWith("integracion", ["read", "write"]),
    );
    expect(await screen.findByText("vox_new_secret")).toBeInTheDocument();
    expect(screen.getByText(/No se volverá a mostrar/)).toBeInTheDocument();
  });

  it("revokes a key after confirmation", async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);
    await screen.findByText("ui-key");

    await user.click(screen.getByRole("button", { name: "Revocar" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Revocar" }));

    await waitFor(() => expect(mockApi.revokeKey).toHaveBeenCalledWith("k1"));
  });
});
