import { useCallback, useState } from "react";
import { Link } from "react-router-dom";

import type { JobList, Stats } from "../api/client";
import { useApi, useBackend } from "../app/context";
import {
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  PageHeader,
  Skeleton,
  StatusBadge,
} from "../components/ui";
import { errorMessage } from "../lib/errors";
import {
  formatBytes,
  formatDate,
  formatDuration,
  formatNumber,
  formatRelative,
} from "../lib/format";
import { usePolling } from "../lib/usePolling";

const POLL_MS = 5_000;
const ACTIVE_STATUSES = [
  "queued",
  "preprocessing",
  "running",
  "postprocessing",
  "cancelling",
] as const;

function Metric({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <Card>
      <div className="metric">
        <div className="metric-value">{value}</div>
        <div className="metric-label">{label}</div>
        {hint ? <div className="small muted">{hint}</div> : null}
      </div>
    </Card>
  );
}

function stringField(source: Record<string, unknown> | undefined, key: string): string | null {
  const value = source?.[key];
  if (typeof value === "string" && value.trim()) return value;
  if (typeof value === "number") return String(value);
  return null;
}

export function DashboardPage() {
  const api = useApi();
  const { system, ready, status, health, refresh } = useBackend();

  const [stats, setStats] = useState<Stats | null>(null);
  const [statsError, setStatsError] = useState<unknown>(null);
  const [jobs, setJobs] = useState<JobList | null>(null);
  const [jobsError, setJobsError] = useState<unknown>(null);

  const loadStats = useCallback(async () => {
    try {
      const result = await api.getStats();
      setStats(result);
      setStatsError(null);
    } catch (requestError) {
      setStatsError(requestError);
    }
  }, [api]);

  const loadJobs = useCallback(async () => {
    try {
      const result = await api.listJobs({ limit: 5 });
      setJobs(result);
      setJobsError(null);
    } catch (requestError) {
      setJobsError(requestError);
    }
  }, [api]);

  const loadDashboard = useCallback(async () => {
    await Promise.all([loadStats(), loadJobs()]);
  }, [loadStats, loadJobs]);

  const pollingEnabled = status !== "offline" && status !== "auth";
  usePolling(loadDashboard, POLL_MS, pollingEnabled);

  const retry = useCallback(() => {
    void refresh();
    void loadStats();
    void loadJobs();
  }, [refresh, loadStats, loadJobs]);

  const offline = status === "offline" || status === "auth";
  const showUpdateError = offline || statsError != null;
  const activeJobs = stats
    ? ACTIVE_STATUSES.reduce((total, name) => total + (stats.by_status[name] ?? 0), 0)
    : 0;

  const readyById = new Map((ready?.engines ?? []).map((engine) => [engine.id, engine]));
  const declaredEngines = system?.engines ?? [];

  const serviceState = !ready
    ? { dot: "pending", label: "Sin datos de readiness" }
    : ready.ready && (health == null || health.status === "ok")
      ? { dot: "ok", label: "Listo" }
      : ready.ready
        ? { dot: "bad", label: "Estado no saludable" }
        : { dot: "bad", label: "Degradado (HTTP 503)" };

  const statsStatus = statsError
    ? "No se pudieron actualizar las métricas."
    : stats
      ? "Métricas cargadas. Actualización automática cada 5 segundos."
      : "Cargando métricas.";

  return (
    <>
      <PageHeader
        title="Panel"
        subtitle="Estado real del backend, trabajos, audio procesado y RTF."
        actions={
          <Button onClick={retry} disabled={status === "checking"}>
            Actualizar
          </Button>
        }
      />
      <p className="visually-hidden" role="status" aria-live="polite">
        {statsStatus}
      </p>
      <div className="stack">
        {showUpdateError ? (
          <div className="banner banner-error" role="alert">
            <div className="grow">
              <div className="banner-title">
                {offline ? "Backend no disponible" : "No se pudieron cargar las métricas"}
              </div>
              <div className="small">
                {statsError
                  ? errorMessage(statsError)
                  : "Revisa que el servicio esté arrancado y la URL de conexión en Ajustes."}
              </div>
            </div>
            <Button size="sm" onClick={retry}>
              Reintentar
            </Button>
          </div>
        ) : null}

        <section
          aria-labelledby="metrics-heading"
          aria-busy={stats == null && !showUpdateError}
        >
          <h2 className="visually-hidden" id="metrics-heading">
            Métricas operativas
          </h2>
          {stats ? (
            <div className="grid-3">
              <Metric label="Trabajos totales" value={formatNumber(stats.total_jobs, 0)} />
              <Metric
                label="Trabajos activos"
                value={formatNumber(activeJobs, 0)}
                hint="Cola, preparación, inferencia y cierre"
              />
              <Metric
                label="Completados"
                value={formatNumber(stats.by_status.completed ?? 0, 0)}
              />
              <Metric label="Fallidos" value={formatNumber(stats.by_status.failed ?? 0, 0)} />
              <Metric
                label="Audio procesado"
                value={formatDuration(stats.audio_seconds)}
                hint={`${formatNumber(stats.audio_seconds, 1)} s`}
              />
              <Metric
                label="RTF medio"
                value={formatNumber(stats.average_rtf, 3)}
                hint="Tiempo de inferencia por segundo de audio"
              />
              <Metric label="Profundidad de cola" value={formatNumber(stats.queue_depth, 0)} />
              <Metric
                label="Completados últimas 24 h"
                value={formatNumber(stats.completed_last_24h, 0)}
              />
              <Metric
                label="Fallidos últimas 24 h"
                value={formatNumber(stats.failed_last_24h, 0)}
              />
            </div>
          ) : showUpdateError ? null : (
            <div className="grid-3">
              {Array.from({ length: 9 }, (_, index) => (
                <Card key={index}>
                  <Skeleton height={32} width="45%" />
                  <div style={{ height: "0.5rem" }} />
                  <Skeleton height={14} width="70%" />
                </Card>
              ))}
            </div>
          )}
        </section>

        <Card
          title="Servicio"
          hint="Datos declarados por el backend y comprobación de motores."
        >
          <div className="row-between">
            <span className="row small">
              <span className={`status-dot ${serviceState.dot}`} aria-hidden="true" />
              <span>{serviceState.label}</span>
            </span>
            <span className="badge">
              {system
                ? system.auth_required
                  ? "Clave API requerida"
                  : "Sin autenticación"
                : "—"}
            </span>
          </div>

          {ready && !ready.ready ? (
            <div className="banner banner-warning" role="status" style={{ marginTop: "0.85rem" }}>
              <div>
                <div className="banner-title">Servicio degradado (HTTP 503)</div>
                <div className="small">
                  Al menos un motor no supera su comprobación de readiness. Las
                  transcripciones pueden fallar hasta que vuelva a estar disponible.
                </div>
              </div>
            </div>
          ) : null}

          <dl className="kv" style={{ marginTop: "0.9rem" }}>
            <dt>Versión</dt>
            <dd className="mono">{system?.version ?? "—"}</dd>
            <dt>Host</dt>
            <dd className="mono">{system?.host ?? "—"}</dd>
            <dt>Autenticación</dt>
            <dd>
              {system ? (system.auth_required ? "Requerida" : "No requerida") : "—"}
            </dd>
            <dt>Estado /health</dt>
            <dd>{health?.status ?? "—"}</dd>
            <dt>Motores declarados</dt>
            <dd>{system ? formatNumber(declaredEngines.length, 0) : "—"}</dd>
          </dl>

          <h3 className="card-title" style={{ marginTop: "1rem" }}>
            Motores
          </h3>
          {declaredEngines.length === 0 ? (
            <p className="small muted no-margin">
              {system ? "Sin motores declarados en /system." : "Sin datos de /system."}
            </p>
          ) : (
            <div className="stack-sm">
              {declaredEngines.map((engineId) => {
                const engine = readyById.get(engineId);
                const engineHealth = engine?.health;
                const engineOk = engineHealth?.ok === true;
                const engineBad = engineHealth?.ok === false;
                const version = stringField(engineHealth, "version");
                const device = stringField(engineHealth, "device");
                const details = [
                  engineOk ? "Listo" : engineBad ? "No disponible" : "Sin comprobar",
                  version ? `versión ${version}` : null,
                  device ? `dispositivo ${device}` : null,
                ]
                  .filter(Boolean)
                  .join(", ");
                return (
                  <div className="row-between" key={engineId}>
                    <span className="row">
                      <span
                        className={`status-dot ${engineOk ? "ok" : engineBad ? "bad" : "pending"}`}
                        aria-hidden="true"
                      />
                      <span className="mono small">{engineId}</span>
                    </span>
                    <span className="small muted">{details}</span>
                  </div>
                );
              })}
            </div>
          )}
        </Card>

        <div className="grid-2">
          <Card title="Límites" hint="Valores efectivos de configuración del backend.">
            <dl className="kv">
              <dt>Tamaño máximo de subida</dt>
              <dd>{formatBytes(system?.limits.max_upload_bytes)}</dd>
              <dt>Tamaño máximo del cuerpo</dt>
              <dd>{formatBytes(system?.limits.max_body_bytes)}</dd>
              <dt>Sobrecarga multipart</dt>
              <dd>{formatBytes(system?.limits.max_multipart_overhead_bytes)}</dd>
              <dt>Duración máxima</dt>
              <dd>{formatDuration(system?.limits.max_duration_s)}</dd>
              <dt>Trabajos pendientes</dt>
              <dd>{formatNumber(system?.limits.max_pending_jobs, 0)}</dd>
              <dt>Trabajos concurrentes</dt>
              <dd>{formatNumber(system?.limits.max_concurrent_jobs, 0)}</dd>
              <dt>Timeout de inferencia</dt>
              <dd>{formatDuration(system?.limits.inference_timeout_s)}</dd>
              <dt>Timeout de petición</dt>
              <dd>{formatDuration(system?.limits.request_timeout_s)}</dd>
            </dl>
          </Card>

          <Card title="Retención" hint="Tiempo que se conservan los datos del trabajo.">
            <dl className="kv">
              <dt>Audio</dt>
              <dd>{formatDuration(system?.retention.audio_s)}</dd>
              <dt>Transcripción</dt>
              <dd>{formatDuration(system?.retention.transcript_s)}</dd>
              <dt>Artefactos</dt>
              <dd>{formatDuration(system?.retention.artifact_s)}</dd>
              <dt>Barrido</dt>
              <dd>{formatDuration(system?.retention.sweep_s)}</dd>
            </dl>
          </Card>
        </div>

        <Card
          title="Actividad reciente"
          hint="Últimos trabajos creados en el backend."
          actions={<Link to="/jobs">Ver todos</Link>}
        >
          {jobsError ? (
            <ErrorBanner
              error={jobsError}
              title="No se pudieron cargar los trabajos recientes"
              onRetry={() => void loadJobs()}
            />
          ) : jobs == null ? (
            offline ? (
              <p className="small muted no-margin">
                Sin datos mientras el backend no esté disponible.
              </p>
            ) : (
              <div className="stack-sm">
                <Skeleton height={32} />
                <Skeleton height={32} />
                <Skeleton height={32} />
              </div>
            )
          ) : jobs.items.length === 0 ? (
            <EmptyState
              title="Todavía no hay trabajos"
              action={
                <Link className="btn btn-primary btn-sm" to="/new">
                  Nueva transcripción
                </Link>
              }
            >
              Sube un audio para crear el primer trabajo.
            </EmptyState>
          ) : (
            <div className="table-wrap">
              <table>
                <caption className="visually-hidden">Trabajos recientes</caption>
                <thead>
                  <tr>
                    <th scope="col">Estado</th>
                    <th scope="col">Trabajo</th>
                    <th scope="col">Motor / modelo</th>
                    <th scope="col">Creado</th>
                  </tr>
                </thead>
                <tbody>
                  {jobs.items.map((job) => (
                    <tr key={job.id}>
                      <td>
                        <StatusBadge status={job.status} />
                      </td>
                      <td>
                        <Link
                          to={`/jobs/${job.id}`}
                          className="mono"
                          aria-label={`Abrir trabajo ${job.id}`}
                        >
                          {job.id.slice(0, 8)}
                        </Link>
                      </td>
                      <td>
                        <span className="mono small">{job.engine}</span>
                        <span className="muted small"> / {job.model}</span>
                      </td>
                      <td className="small">
                        <time dateTime={job.created_at} title={formatRelative(job.created_at)}>
                          {formatDate(job.created_at)}
                        </time>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>
    </>
  );
}
