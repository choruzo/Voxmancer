import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { SearchPage } from "./SearchPage";

const apiMock = vi.hoisted(() => ({ searchHistory: vi.fn() }));

vi.mock("../app/context", () => ({ useApi: () => apiMock }));

describe("SearchPage", () => {
  it("searches and renders snippets with highlighted terms", async () => {
    apiMock.searchHistory.mockResolvedValue({
      total: 1,
      mode: "fts5",
      items: [
        {
          job_id: "abcdef123456",
          segment_index: 2,
          start_s: 12.5,
          end_s: 15,
          snippet: "mencionó el [presupuesto] anual",
          rank: -1.2,
          edited: false,
        },
      ],
    });
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <SearchPage />
      </MemoryRouter>,
    );

    await user.type(screen.getByLabelText(/Buscar en las transcripciones/), "presupuesto");
    await user.click(screen.getByRole("button", { name: "Buscar" }));

    await waitFor(() => {
      expect(apiMock.searchHistory).toHaveBeenCalledWith({ q: "presupuesto", limit: 50 });
    });
    expect(await screen.findByText("presupuesto")).toBeInTheDocument();
    expect(screen.getByText(/1 resultado/)).toBeInTheDocument();
  });

  it("shows the empty state when there are no matches", async () => {
    apiMock.searchHistory.mockResolvedValue({ total: 0, mode: "like", items: [] });
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <SearchPage />
      </MemoryRouter>,
    );
    await user.type(screen.getByLabelText(/Buscar en las transcripciones/), "nada");
    await user.click(screen.getByRole("button", { name: "Buscar" }));
    expect(await screen.findByText("Sin resultados")).toBeInTheDocument();
    expect(screen.getByText(/degradado \(LIKE\)/)).toBeInTheDocument();
  });
});
