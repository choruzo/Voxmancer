import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";

import { AnalysisPanel } from "./AnalysisPanel";
import { ProviderCard } from "./ProviderCard";

const api = vi.hoisted(() => ({
  discoverModels: vi.fn(), saveProvider: vi.fn(), getSystem: vi.fn(),
  listAnalysis: vi.fn(), createAnalysis: vi.fn(), refresh: vi.fn(),
}));
vi.mock("../app/context", () => ({
  useApi: () => api, useBackend: () => ({ refresh: api.refresh }),
}));

beforeEach(() => {
  vi.clearAllMocks();
  api.getSystem.mockResolvedValue({ llm: {
    available: true, default: "nan", providers: [
      { id: "nan", model: "model", host: "api.nan.builders", revision: "v1", remote: true, enabled: true },
      { id: "ollama", model: "local", host: "localhost", revision: "v2", remote: false, enabled: true },
    ],
  } });
  api.listAnalysis.mockResolvedValue([]);
  api.createAnalysis.mockResolvedValue({ id: "new" });
});

it("FR-92 only discovers models on request and clears credentials after saving", async () => {
  const user = userEvent.setup();
  api.discoverModels.mockResolvedValue(["alpha", "beta"]);
  render(<ProviderCard info={{ available: false, allow_remote: true }} />);
  const key = screen.getByLabelText("Clave del proveedor");
  await user.type(key, "test-key");
  expect(api.discoverModels).not.toHaveBeenCalled();
  await user.click(screen.getByText("Probar conexión y listar modelos"));
  await user.selectOptions(await screen.findByLabelText("Modelos disponibles"), "beta");
  await user.click(screen.getByText("Guardar proveedor"));
  expect(api.saveProvider).toHaveBeenCalledWith(expect.objectContaining({
    api_key: "test-key", provider: "nan", model: "beta", make_default: true,
  }));
  await waitFor(() => expect(key).toHaveValue(""));
  await user.type(key, "second-key");
  await user.selectOptions(screen.getByLabelText("Proveedor"), "custom");
  expect(screen.getByLabelText("Clave del proveedor")).toHaveValue("");
});

it("FR-93 binds consent to one submission and destination", async () => {
  const user = userEvent.setup();
  render(<AnalysisPanel jobId="job" />);
  const generate = await screen.findByText("Generar");
  expect(generate).toBeDisabled();
  await user.click(screen.getByRole("checkbox"));
  await user.click(generate);
  expect(api.createAnalysis).toHaveBeenCalledWith("job", expect.objectContaining({
    provider: "nan", provider_revision: "v1", remote_consent: true, profile: "summary",
  }));
  await waitFor(() => expect(generate).toBeDisabled());
  expect(screen.getByRole("checkbox")).not.toBeChecked();
  await user.selectOptions(screen.getByLabelText("Proveedor y modelo"), "ollama");
  expect(screen.queryByRole("checkbox")).toBeNull();
  expect(generate).toBeEnabled();
});

it("FR-94/95 shows cited answers and sends context only with the selected chat", async () => {
  const user = userEvent.setup();
  api.listAnalysis.mockResolvedValue([{
    id: "previous", kind: "llm", profile: "chat", status: "succeeded",
    result: { question: "Anterior", provenance: { provider_revision: "v2", usage: { input_tokens: 5, output_tokens: 3 } },
      result: { topics: [{ title: "Tema", summary: "Respuesta", segment_ids: [7] }] } },
  }]);
  render(<AnalysisPanel jobId="one" />);
  expect(await screen.findByText("Anterior")).toBeInTheDocument();
  expect(screen.getByText("[7]")).toBeInTheDocument();
  expect(screen.getByText(/5 de entrada/)).toBeInTheDocument();
  await user.selectOptions(screen.getByLabelText("Proveedor y modelo"), "ollama");
  await user.selectOptions(screen.getByLabelText("Perfil de análisis"), "chat");
  expect(screen.getByText("Preguntar")).toBeDisabled();
  await user.click(screen.getByRole("checkbox"));
  await user.type(screen.getByLabelText("Pregunta"), "¿Cuándo?");
  await user.click(screen.getByText("Preguntar"));
  expect(api.createAnalysis).toHaveBeenCalledWith("one", expect.objectContaining({
    profile: "chat", instructions: "¿Cuándo?", previous_id: "previous", remote_consent: false,
  }));
});

it("offers the system key without requesting it from the browser", async () => {
  const user = userEvent.setup();
  render(<ProviderCard info={{ available: false, nan_key_available: true, allow_remote: true }} />);
  expect(screen.getByPlaceholderText("Detectada en el servidor")).toHaveValue("");
  await user.click(screen.getByText("Guardar proveedor"));
  expect(api.saveProvider).toHaveBeenCalledWith(expect.objectContaining({ provider: "nan", api_key: null }));
  await user.selectOptions(screen.getByLabelText("Proveedor"), "openai");
  expect(screen.getByLabelText("Clave del proveedor")).toBeRequired();
});
