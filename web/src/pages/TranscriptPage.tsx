import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";

import {
  ApiError,
  type ExportFormat,
  type Job,
  type Result,
  type Segment,
} from "../api/client";
import { AnalysisPanel } from "../components/AnalysisPanel";
import {
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  PageHeader,
  Spinner,
  StatusBadge,
  statusLabel,
} from "../components/ui";
import { useApi } from "../app/context";
import { errorMessage } from "../lib/errors";
import { formatDate, formatDuration, formatNumber, formatTimestamp } from "../lib/format";
import { usePolling } from "../lib/usePolling";

type SegmentView = Segment;
type ResultView = Result;

type ActiveWord = { segment: number; index: number };

const ACTIVE_STATUSES = new Set([
  "queued",
  "preprocessing",
  "running",
  "postprocessing",
  "cancelling",
]);

const EXPORTS: Array<{ format: ExportFormat; label: string }> = [
  { format: "txt", label: "TXT" },
  { format: "json", label: "JSON" },
  { format: "srt", label: "SRT" },
  { format: "vtt", label: "VTT" },
  { format: "md", label: "MD" },
  { format: "html", label: "HTML" },
];

const TEMPLATES = [
  { value: "", label: "Estándar" },
  { value: "meeting_minutes", label: "Acta" },
  { value: "interview", label: "Entrevista" },
  { value: "diarized_report", label: "Informe HTML" },
];

function isExpiredError(error: unknown, code: string): boolean {
  return error instanceof ApiError && (error.status === 410 || error.code === code);
}

function warningParts(warning: Record<string, unknown>): { code: string; message: string } {
  const code = typeof warning.code === "string" ? warning.code : "aviso";
  const message = typeof warning.message === "string" ? warning.message : "";
  return { code, message };
}

export function TranscriptPage() {
  const { jobId } = useParams<{ jobId: string }>();
  const api = useApi();

  const [job, setJob] = useState<Job | null>(null);
  const [result, setResult] = useState<ResultView | null>(null);
  const [loading, setLoading] = useState(true);
  const [jobError, setJobError] = useState<unknown>(null);
  const [resultError, setResultError] = useState<unknown>(null);
  const [notFound, setNotFound] = useState(false);
  const [resultExpired, setResultExpired] = useState(false);
  const [fatalError, setFatalError] = useState(false);

  const [audioUrl, setAudioUrl] = useState<string | null>(null);
  const [audioExpiresAt, setAudioExpiresAt] = useState<string | null>(null);
  const [audioLoading, setAudioLoading] = useState(false);
  const [audioError, setAudioError] = useState<unknown>(null);
  const [audioExpired, setAudioExpired] = useState(false);

  const [tab, setTab] = useState<"segments" | "text">("segments");
  const [editingIndex, setEditingIndex] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const [editBusyIndex, setEditBusyIndex] = useState<number | null>(null);
  const [editError, setEditError] = useState<unknown>(null);

  const [copyStatus, setCopyStatus] = useState("");
  const [exportError, setExportError] = useState<unknown>(null);
  const [exporting, setExporting] = useState<ExportFormat | null>(null);
  const [template, setTemplate] = useState("");
  const [speakerMap, setSpeakerMap] = useState<Record<number, string>>({});

  const [activeSegment, setActiveSegment] = useState<number | null>(null);
  const [activeWord, setActiveWord] = useState<ActiveWord | null>(null);

  const audioRef = useRef<HTMLAudioElement | null>(null);
  const pendingSeek = useRef<number | null>(null);
  const audioUrlRef = useRef<string | null>(null);
  const renewAttempts = useRef(0);
  const jobRef = useRef<string | undefined>(jobId);
  const segmentsTabRef = useRef<HTMLButtonElement>(null);
  const textTabRef = useRef<HTMLButtonElement>(null);

  const replaceAudioUrl = useCallback((next: string | null) => {
    // M3-R01: the player uses a short-lived Range-capable URL, not a Blob URL,
    // so there is no object URL to revoke.
    audioUrlRef.current = next;
    setAudioUrl(next);
  }, []);

  useEffect(() => {
    return () => {
      audioUrlRef.current = null;
    };
  }, []);

  useEffect(() => {
    jobRef.current = jobId;
    setJob(null);
    setResult(null);
    setLoading(true);
    setJobError(null);
    setResultError(null);
    setNotFound(false);
    setResultExpired(false);
    setFatalError(false);
    setAudioLoading(false);
    setAudioError(null);
    setAudioExpired(false);
    setAudioExpiresAt(null);
    renewAttempts.current = 0;
    setTab("segments");
    setEditingIndex(null);
    setDraft("");
    setEditBusyIndex(null);
    setEditError(null);
    setCopyStatus("");
    setExportError(null);
    setExporting(null);
    setActiveSegment(null);
    setActiveWord(null);
    pendingSeek.current = null;
    replaceAudioUrl(null);
    return () => {
      if (jobRef.current === jobId) jobRef.current = undefined;
    };
  }, [jobId, replaceAudioUrl]);

  const load = useCallback(async () => {
    if (!jobId) return;
    const target = jobId;
    try {
      const nextJob = await api.getJob(target);
      if (jobRef.current !== target) return;
      setJob(nextJob);
      setJobError(null);
      setNotFound(false);
      setLoading(false);
      setFatalError(false);

      if (nextJob.status !== "completed") return;

      if (nextJob.result_expired) {
        setResultExpired(true);
        setResult(null);
        return;
      }
      if (result || resultExpired) return;

      try {
        const nextResult = (await api.getResult(target)) as ResultView;
        if (jobRef.current !== target) return;
        setResult(nextResult);
        setResultError(null);
      } catch (error) {
        if (jobRef.current !== target) return;
        if (isExpiredError(error, "result_expired")) {
          setResultExpired(true);
          setResult(null);
        } else if (error instanceof ApiError && error.status === 409) {
          // The job just completed; keep polling until the result is readable.
        } else {
          setResultError(error);
          setFatalError(true);
        }
      }
    } catch (error) {
      if (jobRef.current !== target) return;
      setLoading(false);
      if (error instanceof ApiError && error.status === 404) {
        setNotFound(true);
        setJob(null);
        return;
      }
      setJobError(error);
      setFatalError(true);
    }
  }, [api, jobId, result, resultExpired]);

  const jobActive = job ? ACTIVE_STATUSES.has(job.status) : false;
  const needsResult =
    job?.status === "completed" && !job.result_expired && !result && !resultExpired;
  const polling =
    Boolean(jobId) && !notFound && !fatalError && (job === null || jobActive || needsResult);

  usePolling(load, 2000, polling);

  const retry = () => {
    setJobError(null);
    setResultError(null);
    setFatalError(false);
  };

  const renewAudio = useCallback(
    async (target: string, resumeAt: number) => {
      // Cap consecutive failures so a permanently broken URL cannot loop, but
      // reset on actual playback (onPlaying): a long recording may legitimately
      // need many short-lived tokens.
      if (renewAttempts.current >= 3) {
        setAudioExpired(true);
        return;
      }
      renewAttempts.current += 1;
      try {
        const { url, expiresAt } = await api.getAudioStream(target);
        if (jobRef.current !== target) return;
        pendingSeek.current = resumeAt;
        replaceAudioUrl(url);
        setAudioExpiresAt(expiresAt);
        setAudioExpired(false);
        setAudioError(null);
      } catch (error) {
        if (jobRef.current !== target) return;
        if (isExpiredError(error, "audio_expired")) {
          setAudioExpired(true);
        } else {
          setAudioError(error);
        }
      }
    },
    [api, replaceAudioUrl],
  );

  const loadAudio = async (start = 0) => {
    if (!jobId) return;
    const target = jobId;
    pendingSeek.current = start;
    setAudioLoading(true);
    setAudioError(null);
    renewAttempts.current = 0;
    try {
      const { url, expiresAt } = await api.getAudioStream(target);
      if (jobRef.current !== target) return;
      replaceAudioUrl(url);
      setAudioExpiresAt(expiresAt);
      setAudioExpired(false);
    } catch (error) {
      if (jobRef.current !== target) return;
      if (isExpiredError(error, "audio_expired")) {
        setAudioExpired(true);
      } else {
        setAudioError(error);
      }
    } finally {
      if (jobRef.current === target) setAudioLoading(false);
    }
  };

  useEffect(() => {
    if (!jobId || !audioUrl || !audioExpiresAt) return;
    const target = jobId;
    const id = window.setInterval(() => {
      const element = audioRef.current;
      if (!element || element.paused) return;
      const remaining = Date.parse(audioExpiresAt) - Date.now();
      if (remaining > 0 && remaining < 20_000) {
        void renewAudio(target, element.currentTime || 0);
      }
    }, 5_000);
    return () => window.clearInterval(id);
  }, [audioUrl, audioExpiresAt, jobId, renewAudio]);

  const updateActive = (time: number) => {
    const segments = result?.segments ?? [];
    const segment = segments.find((item) => time >= item.start && time < item.end) ?? null;
    const segmentIndex = segment ? segment.index : null;
    setActiveSegment((previous) => (previous === segmentIndex ? previous : segmentIndex));

    let hit: ActiveWord | null = null;
    if (segment?.words) {
      const wordIndex = segment.words.findIndex(
        (word) => time >= word.start && time < word.end,
      );
      if (wordIndex >= 0) hit = { segment: segment.index, index: wordIndex };
    }
    setActiveWord((previous) =>
      previous?.segment === hit?.segment && previous?.index === hit?.index ? previous : hit,
    );
  };

  const seekTo = (time: number, segmentIndex?: number, word?: ActiveWord) => {
    if (segmentIndex !== undefined) setActiveSegment(segmentIndex);
    if (word !== undefined) setActiveWord(word);
    const element = audioRef.current;
    if (!element || !audioUrl) {
      pendingSeek.current = time;
      return;
    }
    try {
      element.currentTime = Math.max(0, time);
    } catch {
      pendingSeek.current = time;
    }
  };

  const onLoadedMetadata = () => {
    if (pendingSeek.current == null || !audioRef.current) return;
    const time = pendingSeek.current;
    pendingSeek.current = null;
    try {
      audioRef.current.currentTime = time;
    } catch {
      pendingSeek.current = time;
      return;
    }
    updateActive(time);
  };

  const startEdit = (segment: SegmentView) => {
    setEditingIndex(segment.index);
    setDraft(segment.text);
    setEditError(null);
  };

  const cancelEdit = () => {
    setEditingIndex(null);
    setDraft("");
    setEditError(null);
  };

  const applyEdit = async (index: number, text: string) => {
    if (!jobId) return;
    const target = jobId;
    setEditBusyIndex(index);
    setEditError(null);
    try {
      const updated = (await api.editResult(target, [{ index, text }])) as ResultView;
      if (jobRef.current !== target) return;
      setResult(updated);
      setEditingIndex(null);
      setDraft("");
    } catch (error) {
      if (jobRef.current === target) setEditError(error);
    } finally {
      if (jobRef.current === target) setEditBusyIndex(null);
    }
  };

  const restoreOriginal = (segment: SegmentView) => {
    if (segment.original == null) return;
    void applyEdit(segment.index, segment.original);
  };

  const copyText = async () => {
    if (!result) return;
    setCopyStatus("");
    try {
      if (!navigator.clipboard) {
        throw new Error("El portapapeles no está disponible en este navegador.");
      }
      await navigator.clipboard.writeText(result.text);
      setCopyStatus("Texto copiado al portapapeles.");
    } catch (error) {
      setCopyStatus(errorMessage(error));
    }
  };

  const exportResult = async (format: ExportFormat) => {
    if (!jobId) return;
    const target = jobId;
    setExporting(format);
    setExportError(null);
    try {
      const { blob, filename } = await api.downloadExport(target, format, {
        template: template || undefined,
        speakers: Object.keys(speakerMap).length > 0,
      });
      if (jobRef.current !== target) return;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename.split(/[\\/]/).pop() || filename;
      anchor.rel = "noopener";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      if (jobRef.current === target) setExportError(error);
    } finally {
      if (jobRef.current === target) setExporting(null);
    }
  };

  if (!jobId || notFound) {
    return (
      <>
        <PageHeader title="Transcripción" subtitle="Visor, audio y edición." />
        <Card>
          <EmptyState
            title="Trabajo no encontrado"
            action={
              <Link className="btn" to="/jobs">
                Volver a trabajos
              </Link>
            }
          >
            El identificador solicitado no existe o se ha eliminado.
          </EmptyState>
        </Card>
      </>
    );
  }

  if (!job && loading) {
    return (
      <>
        <PageHeader title="Transcripción" subtitle="Visor, audio y edición." />
        <Card>
          <Spinner label="Cargando trabajo" />
        </Card>
      </>
    );
  }

  if (!job) {
    return (
      <>
        <PageHeader
          title="Transcripción"
          subtitle="Visor, audio y edición."
          actions={
            <Link className="btn" to="/jobs">
              Volver a trabajos
            </Link>
          }
        />
        <ErrorBanner
          error={jobError ?? new Error("No se pudo cargar el trabajo.")}
          title="No se pudo cargar el trabajo"
          onRetry={retry}
        />
      </>
    );
  }

  const detectedLanguage = job.language_detected ?? result?.language_detected ?? null;
  const duration = job.audio_duration_s ?? result?.duration_s ?? null;
  const warnings = result?.warnings ?? [];
  const failed = job.status === "failed";
  const cancelled = job.status === "cancelled";

  const selectTab = (next: "segments" | "text") => {
    setTab(next);
    const target = next === "segments" ? segmentsTabRef.current : textTabRef.current;
    target?.focus();
  };

  return (
    <>
      <PageHeader
        title="Transcripción"
        subtitle={
          <>
            <span className="mono" title={job.id}>
              {job.id.slice(0, 8)}
            </span>{" "}
            · {statusLabel(job.status)}
          </>
        }
        actions={
          <Link className="btn" to="/jobs">
            Volver a trabajos
          </Link>
        }
      />

      <div className="stack">
        {jobError ? (
          <ErrorBanner
            error={jobError}
            title="No se pudo actualizar el trabajo"
            onRetry={retry}
          />
        ) : null}
        {resultError ? (
          <ErrorBanner
            error={resultError}
            title="No se pudo cargar la transcripción"
            onRetry={retry}
          />
        ) : null}

        <div className="grid-2">
          <Card title="Detalles" hint="Datos declarados por el backend; sin estimaciones.">
            <dl className="kv">
              <dt>Trabajo</dt>
              <dd className="mono" title={job.id}>
                {job.id.slice(0, 8)}
              </dd>
              <dt>Estado</dt>
              <dd>
                <StatusBadge status={job.status} />
              </dd>
              <dt>Motor</dt>
              <dd>
                {job.engine}
                {job.engine_version ? ` · ${job.engine_version}` : ""}
              </dd>
              <dt>Modelo</dt>
              <dd className="mono">{job.model}</dd>
              <dt>Dispositivo</dt>
              <dd>{job.device ?? "—"}</dd>
              <dt>Idioma solicitado</dt>
              <dd>{job.language ?? "auto"}</dd>
              <dt>Idioma detectado</dt>
              <dd>{detectedLanguage ?? "—"}</dd>
              <dt>Duración</dt>
              <dd>{formatDuration(duration)}</dd>
              <dt>RTF</dt>
              <dd className="mono">{formatNumber(job.rtf)}</dd>
              <dt>Creado</dt>
              <dd>{formatDate(job.created_at)}</dd>
              <dt>Finalizado</dt>
              <dd>{formatDate(job.finished_at)}</dd>
            </dl>
          </Card>

          <Card
            title="Audio"
            hint="Reproducción progresiva con Range y un token temporal de un solo trabajo; nunca se expone la clave API en la URL."
          >
            <div id="audio-position" tabIndex={-1} />
            {audioExpired ? (
              <div className="banner banner-warning" role="status">
                <div className="grow">
                  <div className="banner-title">Audio no disponible</div>
                  <div className="small">
                    El audio ha caducado por la política de retención o se ha eliminado. La
                    transcripción sigue siendo válida si no ha caducado.
                  </div>
                </div>
              </div>
            ) : audioUrl ? (
              <div className="player">
                <audio
                  ref={audioRef}
                  src={audioUrl}
                  controls
                  preload="metadata"
                  onTimeUpdate={() => updateActive(audioRef.current?.currentTime ?? 0)}
                  onLoadedMetadata={onLoadedMetadata}
                  onPlaying={() => {
                    renewAttempts.current = 0;
                  }}
                  onError={() => {
                    if (!jobId) return;
                    const at = audioRef.current?.currentTime || 0;
                    void renewAudio(jobId, at);
                  }}
                >
                  Tu navegador no permite reproducir este audio.
                </audio>
              </div>
            ) : (
              <div className="stack-sm">
                <Button onClick={() => void loadAudio()} loading={audioLoading}>
                  Cargar audio
                </Button>
                <p className="small muted no-margin">
                  La reproducción usa una URL temporal de un solo trabajo con soporte
                  Range; nunca contiene la clave API y el audio no se sirve por una URL
                  pública permanente.
                </p>
              </div>
            )}
            {audioError ? (
              <div style={{ marginTop: "0.6rem" }}>
                <ErrorBanner
                  error={audioError}
                  title="No se pudo cargar el audio"
                  onRetry={() => void loadAudio()}
                />
              </div>
            ) : null}
          </Card>
        </div>

        {jobActive ? (
          <Card title="Progreso" hint="Valor declarado por el backend en este momento.">
            <div className="stack-sm" aria-live="polite">
              <Spinner label={`Estado: ${statusLabel(job.status)}`} />
              <p className="small muted no-margin">Progreso: {job.progress} %</p>
            </div>
          </Card>
        ) : null}

        {failed ? (
          <div className="banner banner-error" role="alert">
            <div className="grow">
              <div className="banner-title">El trabajo falló</div>
              <div className="small">
                {job.error_message ?? "El motor no devolvió ningún detalle."}
              </div>
              {job.error_code ? <div className="small mono">{job.error_code}</div> : null}
            </div>
          </div>
        ) : null}

        {cancelled ? (
          <div className="banner banner-info" role="status">
            <div className="grow">
              <div className="banner-title">El trabajo se canceló</div>
              <div className="small">No hay transcripción disponible para este trabajo.</div>
            </div>
          </div>
        ) : null}

        {resultExpired ? (
          <div className="banner banner-warning" role="status">
            <div className="grow">
              <div className="banner-title">Transcripción caducada</div>
              <div className="small">
                El resultado ya no está disponible por la política de retención. Los metadatos
                del trabajo siguen visibles.
              </div>
            </div>
          </div>
        ) : null}

        {!result && !resultExpired && job.status === "completed" && !resultError ? (
          <Card>
            <Spinner label="Cargando transcripción" />
          </Card>
        ) : null}

        {warnings.length > 0 ? (
          <Card title="Advertencias" hint="Emitidas por el motor durante la transcripción.">
            <ul className="stack-sm small" style={{ margin: 0, paddingLeft: "1.1rem" }}>
              {warnings.map((warning, index) => {
                const { code, message } = warningParts(warning);
                return (
                  <li key={`${code}-${index}`}>
                    <span className="mono">{code}</span>
                    {message ? `: ${message}` : ""}
                  </li>
                );
              })}
            </ul>
          </Card>
        ) : null}

        {job && job.status === "completed" && !job.result_expired ? (
          <AnalysisPanel
            key={job.id}
            jobId={job.id}
            onSpeakers={setSpeakerMap}
            segments={result?.segments}
            onSeek={(segment) => {
              setTab("segments");
              seekTo(segment.start, segment.index);
              if (!audioExpired && !audioUrl && !audioLoading) void loadAudio(segment.start);
              window.requestAnimationFrame(() => {
                const target = audioExpired
                  ? document.getElementById(`segment-${segment.index}`)
                  : document.getElementById("audio-position");
                target?.scrollIntoView?.({ block: "center" });
                target?.focus({ preventScroll: true });
              });
            }}
          />
        ) : null}

        {result ? (
          <Card
            title="Transcripción"
            hint={`${result.segments.length} segmentos · ${formatDuration(result.duration_s)}`}
            actions={
              <>
                <Button size="sm" onClick={() => void copyText()}>
                  Copiar texto
                </Button>
                <div className="row" role="group" aria-label="Exportar transcripción">
                  <select
                    aria-label="Plantilla de exportación"
                    value={template}
                    onChange={(event) => setTemplate(event.target.value)}
                  >
                    {TEMPLATES.map((item) => (
                      <option key={item.value} value={item.value}>
                        {item.label}
                      </option>
                    ))}
                  </select>
                  {EXPORTS.map(({ format, label }) => (
                    <Button
                      key={format}
                      size="sm"
                      loading={exporting === format}
                      disabled={exporting !== null && exporting !== format}
                      onClick={() => void exportResult(format)}
                    >
                      {label}
                    </Button>
                  ))}
                </div>
              </>
            }
          >
            <div className="stack-sm">
              <p className="small muted no-margin" role="status" aria-live="polite">
                {copyStatus}
              </p>
              {exportError ? (
                <ErrorBanner error={exportError} title="No se pudo exportar la transcripción" />
              ) : null}
              {editError ? (
                <ErrorBanner error={editError} title="No se pudo guardar la edición" />
              ) : null}
            </div>

            <div className="tabs" role="tablist" aria-label="Vista de la transcripción">
              <button
                ref={segmentsTabRef}
                type="button"
                role="tab"
                id="transcript-tab-segments"
                className="tab"
                aria-selected={tab === "segments"}
                aria-controls="transcript-panel-segments"
                tabIndex={tab === "segments" ? 0 : -1}
                onClick={() => setTab("segments")}
                onKeyDown={(event) => {
                  if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
                    event.preventDefault();
                    selectTab(tab === "segments" ? "text" : "segments");
                  }
                }}
              >
                Segmentos
              </button>
              <button
                ref={textTabRef}
                type="button"
                role="tab"
                id="transcript-tab-text"
                className="tab"
                aria-selected={tab === "text"}
                aria-controls="transcript-panel-text"
                tabIndex={tab === "text" ? 0 : -1}
                onClick={() => setTab("text")}
                onKeyDown={(event) => {
                  if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
                    event.preventDefault();
                    selectTab(tab === "segments" ? "text" : "segments");
                  }
                }}
              >
                Texto completo
              </button>
            </div>

            {tab === "segments" ? (
              <div
                className="transcript"
                id="transcript-panel-segments"
                role="tabpanel"
                aria-labelledby="transcript-tab-segments"
              >
                {result.segments.map((segment) => {
                  const words = segment.words ?? [];
                  const edited = segment.edited != null;
                  const isEditing = editingIndex === segment.index;
                  const isActive = activeSegment === segment.index;
                  return (
                    <div
                      key={segment.index}
                      id={`segment-${segment.index}`} tabIndex={-1}
                      className={`segment${isActive ? " is-active" : ""}`}
                    >
                      <button
                        type="button"
                        className="segment-time"
                        title={`Ir a ${formatTimestamp(segment.start)}`}
                        aria-label={`Ir a ${formatTimestamp(segment.start)}`}
                        onClick={() => seekTo(segment.start, segment.index)}
                      >
                        {formatTimestamp(segment.start)}
                      </button>

                      <div>
                        {speakerMap[segment.index] ? (
                          <span
                            className="badge"
                            style={{ marginRight: "0.4rem" }}
                            title="Etiqueta de clúster; no es una identidad"
                          >
                            {speakerMap[segment.index]}
                          </span>
                        ) : null}
                        {isEditing ? (
                          <div className="stack-sm">
                            <label
                              className="visually-hidden"
                              htmlFor={`segment-editor-${segment.index}`}
                            >
                              Texto del segmento {segment.index + 1}
                            </label>
                            <textarea
                              id={`segment-editor-${segment.index}`}
                              className="textarea"
                              value={draft}
                              onChange={(event) => setDraft(event.target.value)}
                            />
                            <div className="row">
                              <Button
                                size="sm"
                                variant="primary"
                                loading={editBusyIndex === segment.index}
                                onClick={() => void applyEdit(segment.index, draft)}
                              >
                                Guardar
                              </Button>
                              <Button
                                size="sm"
                                variant="ghost"
                                disabled={editBusyIndex === segment.index}
                                onClick={cancelEdit}
                              >
                                Cancelar
                              </Button>
                            </div>
                          </div>
                        ) : (
                          <>
                            {words.length > 0 && !edited ? (
                              <p className="segment-text">
                                {words.map((word, wordIndex) => {
                                  const wordActive =
                                    activeWord?.segment === segment.index &&
                                    activeWord.index === wordIndex;
                                  return (
                                    <Fragment key={`${segment.index}-${wordIndex}`}>
                                      <button
                                        type="button"
                                        className={`word${wordActive ? " is-word-active" : ""}`}
                                        data-start={word.start}
                                        title={`Ir a ${formatTimestamp(word.start)}`}
                                        onClick={() =>
                                          seekTo(word.start, segment.index, {
                                            segment: segment.index,
                                            index: wordIndex,
                                          })
                                        }
                                      >
                                        {word.text}
                                      </button>
                                      {wordIndex < words.length - 1 ? " " : null}
                                    </Fragment>
                                  );
                                })}
                              </p>
                            ) : (
                              <p className="segment-text">{segment.text}</p>
                            )}
                            {edited ? (
                              <p className="segment-text small muted" style={{ marginTop: "0.3rem" }}>
                                Original: {segment.original ?? "—"}
                              </p>
                            ) : null}
                            <div className="row" style={{ marginTop: "0.35rem" }}>
                              <Button
                                size="sm"
                                variant="ghost"
                                onClick={() => startEdit(segment)}
                                aria-label={`Editar segmento ${segment.index + 1}`}
                              >
                                Editar
                              </Button>
                              {edited ? (
                                <>
                                  <span className="badge">Editado</span>
                                  <Button
                                    size="sm"
                                    variant="ghost"
                                    loading={editBusyIndex === segment.index}
                                    onClick={() => restoreOriginal(segment)}
                                  >
                                    Restaurar original
                                  </Button>
                                </>
                              ) : null}
                            </div>
                          </>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div
                id="transcript-panel-text"
                role="tabpanel"
                aria-labelledby="transcript-tab-text"
              >
                <p className="segment-text">{result.text}</p>
              </div>
            )}
          </Card>
        ) : null}
      </div>
    </>
  );
}
