import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";

import { AnalysisPanel } from "./AnalysisPanel";
import { ProviderCard } from "./ProviderCard";

const api = vi.hoisted(() => ({
  discoverModels: vi.fn(), saveProvider: vi.fn(), getSystem: vi.fn(),
  setTask: vi.fn(), listAnalysis: vi.fn(), createAnalysis: vi.fn(), refresh: vi.fn(),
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

it("FR-97 shows cited deadlines, saves task completion and leaves stale results read-only", async () => {
  const user = userEvent.setup();
  const item = {
    id: "act", kind: "llm", profile: "minutes", status: "succeeded",
    result: { result: {
      decisions: [{ text: "Publicar", segment_ids: [0] }],
      action_items: [{ task: "Preparar guía", owner: "Ana", due_text: "el jueves", segment_ids: [0] }],
      open_questions: [{ text: "¿Cuándo?", segment_ids: [0] }],
    } },
  };
  api.listAnalysis.mockResolvedValue([item]);
  api.setTask.mockResolvedValue({ completed_tasks: [0] });
  const first = render(<AnalysisPanel jobId="job" />);
  expect(await screen.findByText("Ana · el jueves")).toBeInTheDocument();
  expect(screen.getByText("Decisiones")).toBeInTheDocument();
  expect(screen.getByText("Preguntas abiertas")).toBeInTheDocument();
  const box = screen.getByRole("checkbox", { name: "Preparar guía" });
  await user.click(box);
  expect(api.setTask).toHaveBeenCalledWith("act", 0, true);
  await waitFor(() => expect(box).toBeChecked());
  first.unmount();
  api.listAnalysis.mockResolvedValue([{ ...item, stale: true, completed_tasks: [0] }]);
  render(<AnalysisPanel jobId="job" />);
  expect(await screen.findByRole("checkbox", { name: "Preparar guía" })).toBeDisabled();
});

it("FR-96 displays linked chat turns chronologically without mixing conversations", async () => {
  const turn = (id: string, previous_id?: string) => ({
    id, kind: "llm", profile: "chat", status: "succeeded",
    result: { previous_id, question: "Pregunta " + id, result: { overview: "Respuesta " + id } },
  });
  api.listAnalysis.mockResolvedValue([turn("C", "A"), turn("B"), turn("A")]);
  render(<AnalysisPanel jobId="job" />);
  const log = await screen.findByRole("log");
  expect(log.textContent).toMatch(/Pregunta A.*Respuesta A.*Pregunta C.*Respuesta C/);
  expect(log.textContent).not.toContain("Respuesta B");
});

it("restores the checkbox if the server rejects an update", async () => {
  const user = userEvent.setup();
  api.listAnalysis.mockResolvedValue([{
    id: "a1", kind: "llm", profile: "minutes", status: "succeeded",
    result: { result: { action_items: [{ task: "Preparar acta", segment_ids: [1] }] } },
  }]);
  api.setTask.mockRejectedValueOnce(new Error("No se pudo guardar"));
  render(<AnalysisPanel jobId="job" />);
  const task = await screen.findByRole("checkbox", { name: "Preparar acta" });
  await user.click(task);
  await waitFor(() => expect(task).toBeEnabled());
  expect(task).not.toBeChecked();
  expect(api.listAnalysis).toHaveBeenCalledTimes(2);
});
