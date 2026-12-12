import { useCallback, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";

import { useApi } from "../app/context";
import type { SearchPage as SearchPayload } from "../api/client";
import {
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  PageHeader,
  Spinner,
  TextInput,
} from "../components/ui";
import { errorMessage } from "../lib/errors";
import { formatTimestamp } from "../lib/format";

function Highlighted({ snippet }: { snippet: string }) {
  const parts = snippet.split(/(\[[^\]]*\])/g);
  return (
    <>
      {parts.map((part, index) =>
        part.startsWith("[") && part.endsWith("]") ? (
          <mark key={index}>{part.slice(1, -1)}</mark>
        ) : (
          <span key={index}>{part}</span>
        ),
      )}
    </>
  );
}

export function SearchPage() {
  const api = useApi();
  const [query, setQuery] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [page, setPage] = useState<SearchPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const run = useCallback(
    async (term: string) => {
      if (!term.trim()) return;
      setLoading(true);
      setError(null);
      try {
        const result = await api.searchHistory({ q: term.trim(), limit: 50 });
        setPage(result);
        setSubmitted(term.trim());
      } catch (err) {
        setError(err);
        setPage(null);
      } finally {
        setLoading(false);
      }
    },
    [api],
  );

  const submit = (event: FormEvent) => {
    event.preventDefault();
    void run(query);
  };

  return (
    <div className="stack">
      <PageHeader
        title="Buscar en el historial"
        subtitle="Búsqueda de texto completo sobre las transcripciones conservadas. Los trabajos borrados o caducados no aparecen."
      />

      <Card>
        <form className="row" onSubmit={submit} role="search">
          <div className="grow">
            <TextInput
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Palabra o frase"
              aria-label="Buscar en las transcripciones"
              maxLength={200}
            />
          </div>
          <Button type="submit" loading={loading} disabled={!query.trim()}>
            Buscar
          </Button>
        </form>
        {page ? (
          <p className="small muted" style={{ margin: "0.6rem 0 0" }}>
            {page.total} resultado(s) · índice: {page.mode === "fts5" ? "FTS5" : "degradado (LIKE)"}
          </p>
        ) : null}
      </Card>

      {error ? <ErrorBanner error={error} title={errorMessage(error)} /> : null}

      {loading && !page ? (
        <Card>
          <Spinner label="Buscando" />
        </Card>
      ) : null}

      {page && page.items.length === 0 ? (
        <EmptyState title="Sin resultados">
          {submitted
            ? `No hay coincidencias para «${submitted}».`
            : "Escribe un término para buscar en tus transcripciones."}
        </EmptyState>
      ) : null}

      {page && page.items.length > 0 ? (
        <Card title="Resultados" hint={`Término: «${submitted}»`}>
          <ul className="stack-sm" style={{ listStyle: "none", padding: 0, margin: 0 }}>
            {page.items.map((hit) => (
              <li key={`${hit.job_id}-${hit.segment_index}`}>
                <Link to={`/jobs/${hit.job_id}`} className="stack-sm">
                  <span className="small mono muted">
                    {hit.job_id.slice(0, 8)} · {formatTimestamp(hit.start_s)} · segmento{" "}
                    {hit.segment_index}
                    {hit.matched_field === "edited"
                      ? " · texto editado"
                      : hit.matched_field === "both"
                        ? " · original y editado"
                        : ""}
                  </span>
                  <span>
                    <Highlighted snippet={hit.snippet} />
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </Card>
      ) : null}
    </div>
  );
}
