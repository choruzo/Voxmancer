import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { ApiError, type Job, type JobList } from "../api/client";
import { useApi } from "../app/context";
import {
  Button,
  Card,
  ConfirmDialog,
  EmptyState,
  ErrorBanner,
  Field,
  PageHeader,
  Skeleton,
  StatusBadge,
  statusLabel,
} from "../components/ui";
import { errorMessage } from "../lib/errors";
import { formatClock, formatDate, formatRelative } from "../lib/format";
import { usePolling } from "../lib/usePolling";

const PAGE_SIZE = 50;
const POLL_INTERVAL_MS = 5_000;

const ACTIVE_STATUSES = new Set([
  "queued",
  "preprocessing",
  "running",
  "postprocessing",
  "cancelling",
]);

const CANCELABLE_STATUSES = new Set([
  "queued",
  "preprocessing",
  "running",
  "postprocessing",
]);

const TERMINAL_STATUSES = new Set(["completed", "failed", "cancelled"]);

const STATUS_FILTERS = [
  "queued",
  "preprocessing",
  "running",
  "postprocessing",
  "completed",
  "failed",
  "cancelled",
  "cancelling",
] as const;

type PendingAction = { kind: "cancel" | "delete"; job: Job };

function shortId(id: string): string {
  return id.slice(0, 8);
}

function durationSeconds(job: Job): number | null {
  const created = Date.parse(job.created_at);
  if (Number.isNaN(created)) return null;
  const finished = job.finished_at ? Date.parse(job.finished_at) : Date.now();
  if (Number.isNaN(finished)) return null;
  return Math.max(0, (finished - created) / 1000);
}

function failedDetail(job: Job): string | null {
  if (job.status !== "failed") return null;
  return errorMessage(
    new ApiError(
      0,
      job.error_code ?? "request_failed",
      job.error_message ?? "El trabajo falló.",
    ),
  );
}

export function JobsPage() {
  const api = useApi();

  const [items, setItems] = useState<Job[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [actionError, setActionError] = useState<unknown>(null);
  const [pending, setPending] = useState<PendingAction | null>(null);
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [batchPriority, setBatchPriority] = useState(0);
  const [batchMessage, setBatchMessage] = useState("");
  const requestId = useRef(0);

  const load = useCallback(
    async ({ quiet = false }: { quiet?: boolean } = {}) => {
      const ticket = ++requestId.current;
      if (!quiet) setLoading(true);
      try {
        const data: JobList = await api.listJobs({
          status: status || undefined,
          limit: PAGE_SIZE,
          offset,
        });
        if (ticket !== requestId.current) return;
        setItems(data.items);
        setTotal(data.total);
        setError(null);
        const lastPageOffset = Math.max(
          0,
          Math.floor(Math.max(0, data.total - 1) / PAGE_SIZE) * PAGE_SIZE,
        );
        if (offset > lastPageOffset) setOffset(lastPageOffset);
      } catch (requestError) {
        if (ticket !== requestId.current) return;
        setError(requestError);
      } finally {
        if (ticket === requestId.current && !quiet) setLoading(false);
      }
    },
    [api, status, offset],
  );

  useEffect(() => {
    void load();
  }, [load]);

  const hasActive = items.some((job) => ACTIVE_STATUSES.has(job.status));
  usePolling(() => load({ quiet: true }), POLL_INTERVAL_MS, hasActive);

  const refresh = () => {
    setActionError(null);
    void load();
  };

  const changeStatus = (value: string) => {
    setStatus(value);
    setOffset(0);
    setItems([]);
    setTotal(0);
    setError(null);
    setActionError(null);
  };

  const changeOffset = (next: number) => {
    setOffset(Math.max(0, next));
    setItems([]);
    setError(null);
  };

  const confirmAction = async () => {
    if (!pending) return;
    setBusy(true);
    setActionError(null);
    try {
      if (pending.kind === "cancel") await api.cancelJob(pending.job.id);
      else await api.deleteJob(pending.job.id);
      setPending(null);
      await load();
    } catch (requestError) {
      setPending(null);
      setActionError(requestError);
    } finally {
      setBusy(false);
    }
  };

  const toggleSelected = (jobId: string) => {
    setSelected((previous) => {
      const next = new Set(previous);
      if (next.has(jobId)) next.delete(jobId);
      else next.add(jobId);
      return next;
    });
  };

  const createBatch = async () => {
    if (selected.size === 0) return;
    setBusy(true);
    setBatchMessage("");
    setActionError(null);
    try {
      const batch = await api.createBatch([...selected], { priority: batchPriority });
      setSelected(new Set());
      setBatchMessage(
        `Lote ${batch.id.slice(0, 8)} creado con ${batch.total_jobs} trabajo(s) y prioridad ${batch.priority}.`,
      );
      await load();
    } catch (requestError) {
      setActionError(requestError);
    } finally {
      setBusy(false);
    }
  };

  const rangeStart = total === 0 ? 0 : offset + 1;  const rangeEnd = offset + items.length;
  const canPrev = offset > 0;
  const canNext = offset + items.length < total;
  const liveMessage = loading
    ? "Cargando trabajos"
    : total === 0
      ? "No hay trabajos"
      : `Mostrando ${rangeStart} a ${rangeEnd} de ${total}`;

  return (
    <>
      <PageHeader
        title="Trabajos"
        subtitle="Historial de trabajos con estado, duración y acciones."
        actions={
          <Button onClick={refresh} loading={loading} disabled={loading}>
            Actualizar
          </Button>
        }
      />

      <Card title="Listado" hint="Filtra por estado y gestiona los trabajos en curso.">
        <div className="row" style={{ marginBottom: "0.9rem", alignItems: "flex-end" }}>
          <div style={{ width: "min(240px, 100%)" }}>
            <Field label="Estado" htmlFor="jobs-status">
              <select
                id="jobs-status"
                className="select"
                value={status}
                onChange={(event) => changeStatus(event.target.value)}
              >
                <option value="">Todos</option>
                {STATUS_FILTERS.map((value) => (
                  <option key={value} value={value}>
                    {statusLabel(value)}
                  </option>
                ))}
              </select>
            </Field>
          </div>
        </div>

        <p className="visually-hidden" role="status" aria-live="polite">
          {liveMessage}
        </p>

        {selected.size > 0 ? (
          <div className="row" style={{ marginBottom: "0.8rem", alignItems: "flex-end" }}>
            <span className="small muted">{selected.size} seleccionado(s)</span>
            <Field label="Prioridad del lote" htmlFor="batch-priority">
              <select
                id="batch-priority"
                className="select"
                value={batchPriority}
                onChange={(event) => setBatchPriority(Number(event.target.value))}
              >
                <option value={10}>Alta (10)</option>
                <option value={5}>Media (5)</option>
                <option value={0}>Normal (0)</option>
                <option value={-5}>Baja (-5)</option>
              </select>
            </Field>
            <Button onClick={() => void createBatch()} loading={busy}>
              Crear lote
            </Button>
          </div>
        ) : null}

        {batchMessage ? (
          <p className="small" role="status">
            {batchMessage}
          </p>
        ) : null}

        {actionError ? (
          <div style={{ marginBottom: "0.9rem" }}>
            <ErrorBanner error={actionError} title="No se pudo completar la acción" />
          </div>
        ) : null}

        {error ? (
          <div style={{ marginBottom: "0.9rem" }}>
            <ErrorBanner
              error={error}
              title="No se pudieron cargar los trabajos"
              onRetry={refresh}
            />
          </div>
        ) : null}

        {loading && items.length === 0 ? <Skeleton height={220} /> : null}

        {!loading && !error && items.length === 0 ? (
          <EmptyState
            title={
              status ? "No hay trabajos con este estado" : "Todavía no hay trabajos"
            }
            action={
              <Link className="btn btn-primary" to="/new">
                Nueva transcripción
              </Link>
            }
          >
            {status
              ? "Cambia el filtro para ver otros estados."
              : "Sube un audio para crear el primer trabajo."}
          </EmptyState>
        ) : null}

        {items.length > 0 ? (
          <div className="table-wrap">
            <table>
              <caption className="visually-hidden">Listado de trabajos</caption>
              <thead>
                <tr>
                  <th scope="col">
                    <span className="visually-hidden">Seleccionar</span>
                  </th>
                  <th scope="col">ID</th>
                  <th scope="col">Estado</th>
                  <th scope="col">Motor / modelo</th>
                  <th scope="col">Idioma</th>
                  <th scope="col">Creado</th>
                  <th scope="col">Duración</th>
                  <th scope="col">Acciones</th>
                </tr>
              </thead>
              <tbody>
                {items.map((job) => {
                  const detail = failedDetail(job);
                  return (
                    <tr key={job.id}>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={`Seleccionar trabajo ${shortId(job.id)}`}
                          checked={selected.has(job.id)}
                          disabled={
                            !["queued", "preprocessing", "running", "postprocessing"].includes(
                              job.status,
                            )
                          }
                          onChange={() => toggleSelected(job.id)}
                        />
                      </td>
                      <td>
                        <Link to={`/jobs/${job.id}`} className="mono" title={job.id}>
                          {shortId(job.id)}
                        </Link>
                      </td>
                      <td>
                        <StatusBadge status={job.status} />
                        {job.status === "failed" && (job.error_code || detail) ? (
                          <div
                            className="small"
                            style={{
                              color: "var(--danger)",
                              marginTop: "0.2rem",
                              overflowWrap: "anywhere",
                            }}
                          >
                            {job.error_code ? (
                              <span className="mono">{job.error_code}</span>
                            ) : null}
                            {job.error_code && detail ? ": " : null}
                            {detail}
                          </div>
                        ) : null}
                      </td>
                      <td>
                        <span>{job.engine}</span>
                        <span className="muted"> / {job.model}</span>
                      </td>
                      <td>{job.language_detected ?? job.language ?? "—"}</td>
                      <td>
                        <time dateTime={job.created_at} title={formatDate(job.created_at)}>
                          {formatRelative(job.created_at)}
                        </time>
                      </td>
                      <td className="mono">{formatClock(durationSeconds(job))}</td>
                      <td>
                        <div className="row">
                          {CANCELABLE_STATUSES.has(job.status) ? (
                            <Button
                              size="sm"
                              variant="danger"
                              aria-label={`Cancelar trabajo ${shortId(job.id)}`}
                              onClick={() => setPending({ kind: "cancel", job })}
                            >
                              Cancelar
                            </Button>
                          ) : null}
                          {TERMINAL_STATUSES.has(job.status) ? (
                            <Button
                              size="sm"
                              variant="danger"
                              aria-label={`Eliminar trabajo ${shortId(job.id)}`}
                              onClick={() => setPending({ kind: "delete", job })}
                            >
                              Eliminar
                            </Button>
                          ) : null}
                          {!CANCELABLE_STATUSES.has(job.status) &&
                          !TERMINAL_STATUSES.has(job.status) ? (
                            <span className="muted small">Sin acciones</span>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : null}

        {total > 0 ? (
          <div className="row-between" style={{ marginTop: "0.85rem" }}>
            <p className="small muted" style={{ margin: 0 }}>
              {loading
                ? "Cargando trabajos…"
                : `Mostrando ${rangeStart}–${rangeEnd} de ${total}`}
            </p>
            <div className="row">
              <Button
                size="sm"
                aria-label="Página anterior"
                onClick={() => changeOffset(offset - PAGE_SIZE)}
                disabled={!canPrev || loading}
              >
                Anterior
              </Button>
              <Button
                size="sm"
                aria-label="Página siguiente"
                onClick={() => changeOffset(offset + PAGE_SIZE)}
                disabled={!canNext || loading}
              >
                Siguiente
              </Button>
            </div>
          </div>
        ) : null}
      </Card>

      <ConfirmDialog
        open={pending !== null}
        title={pending?.kind === "delete" ? "Eliminar trabajo" : "Cancelar trabajo"}
        description={
          pending ? (
            pending.kind === "cancel" ? (
              <>
                Se solicitará la cancelación del trabajo{" "}
                <span className="mono">{shortId(pending.job.id)}</span> (
                {statusLabel(pending.job.status)}). El audio y los resultados parciales se
                descartarán.
              </>
            ) : (
              <>
                Se eliminarán el audio, la transcripción y los artefactos del trabajo{" "}
                <span className="mono">{shortId(pending.job.id)}</span>. Esta acción no se
                puede deshacer.
              </>
            )
          ) : null
        }
        confirmLabel={
          pending?.kind === "delete" ? "Eliminar" : "Solicitar cancelación"
        }
        danger={pending?.kind === "delete"}
        busy={busy}
        onConfirm={() => void confirmAction()}
        onCancel={() => {
          if (!busy) setPending(null);
        }}
      />
    </>
  );
}
