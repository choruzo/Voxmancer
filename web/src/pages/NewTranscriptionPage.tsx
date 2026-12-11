import {
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
  type FormEvent,
} from "react";
import { useNavigate } from "react-router-dom";

import { ApiError, type Capabilities } from "../api/client";
import { useApi, useBackend } from "../app/context";
import {
  Button,
  Card,
  EmptyState,
  ErrorBanner,
  Field,
  PageHeader,
  Spinner,
} from "../components/ui";
import { formatBytes, formatDuration } from "../lib/format";

const ACCEPT = "audio/*,video/*,.wav,.mp3,.m4a,.flac,.ogg,.opus,.webm,.mp4";

const MODE_LABELS: Record<string, string> = {
  verbatim: "Literal",
  clean: "Limpio",
};

type Selection = {
  engineId: string;
  model: string;
  language: string;
  mode: string;
  wordTimestamps: boolean;
};

type Phase = "idle" | "uploading" | "queued";

function defaultLanguage(engine: Capabilities): string {
  if (engine.languages.includes("auto")) return "auto";
  return engine.languages[0] ?? "";
}

function defaultsFor(engine: Capabilities): Selection {
  return {
    engineId: engine.id,
    model: engine.models[0] ?? "",
    language: defaultLanguage(engine),
    mode: engine.transcript_modes[0] ?? "",
    wordTimestamps: engine.word_timestamps,
  };
}

function normalizeSelection(engine: Capabilities, previous: Selection): Selection {
  return {
    engineId: engine.id,
    model: engine.models.includes(previous.model)
      ? previous.model
      : (engine.models[0] ?? ""),
    language: engine.languages.includes(previous.language)
      ? previous.language
      : defaultLanguage(engine),
    mode: engine.transcript_modes.includes(previous.mode)
      ? previous.mode
      : (engine.transcript_modes[0] ?? ""),
    wordTimestamps: engine.word_timestamps ? previous.wordTimestamps : false,
  };
}

function modeLabel(mode: string): string {
  const label = MODE_LABELS[mode];
  return label ? `${label} (${mode})` : mode;
}

function languageLabel(language: string): string {
  return language === "auto" ? "Auto (detectar)" : language;
}

function fileFormat(file: File): string {
  const extension = /\.([^.]+)$/.exec(file.name)?.[1];
  const mime = file.type || "tipo desconocido";
  return extension ? `${mime} · ${extension.toUpperCase()}` : mime;
}

function tooLargeReason(file: File, maxBytes: number): string | null {
  if (file.size <= maxBytes) return null;
  return `El fichero ocupa ${formatBytes(file.size)} y el máximo configurado es ${formatBytes(
    maxBytes,
  )}. Elige uno más pequeño.`;
}

export function NewTranscriptionPage() {
  const api = useApi();
  const navigate = useNavigate();
  const { system, error: backendError, refresh } = useBackend();

  const [engines, setEngines] = useState<Capabilities[] | null>(null);
  const [engineError, setEngineError] = useState<unknown>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const [selection, setSelection] = useState<Selection>({
    engineId: "",
    model: "",
    language: "",
    mode: "",
    wordTimestamps: false,
  });
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [phase, setPhase] = useState<Phase>("idle");
  const [progress, setProgress] = useState<number | null>(null);
  const [uploadError, setUploadError] = useState<unknown>(null);
  const [aborting, setAborting] = useState(false);

  const inputRef = useRef<HTMLInputElement>(null);
  const controllerRef = useRef<AbortController | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      controllerRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    let active = true;
    setEngineError(null);
    api
      .listEngines()
      .then((list) => {
        if (!active) return;
        setEngines(list);
        if (list.length > 0) {
          setSelection((previous) => {
            const current = list.find((engine) => engine.id === previous.engineId);
            return current
              ? normalizeSelection(current, previous)
              : defaultsFor(list[0]);
          });
        }
      })
      .catch((requestError: unknown) => {
        if (!active) return;
        setEngineError(requestError);
      });
    return () => {
      active = false;
    };
  }, [api, reloadToken]);

  const engine =
    engines?.find((candidate) => candidate.id === selection.engineId) ??
    engines?.[0] ??
    null;
  const active = engine ? normalizeSelection(engine, selection) : selection;

  const maxBytes = system?.limits.max_upload_bytes ?? null;
  const sizeError = file && maxBytes != null ? tooLargeReason(file, maxBytes) : null;

  const uploading = phase === "uploading";
  const busy = phase !== "idle";

  let blockedReason: string | null = null;
  if (!engine) blockedReason = "No hay ningún motor disponible.";
  else if (!active.model) blockedReason = "El motor no declara modelos.";
  else if (!file) blockedReason = "Selecciona un audio o vídeo.";
  else if (sizeError) blockedReason = sizeError;

  const selectFile = (chosen: File | null) => {
    setUploadError(null);
    setFile(chosen);
  };

  const openPicker = () => inputRef.current?.click();

  const onInputChange = (event: ChangeEvent<HTMLInputElement>) => {
    if (busy) return;
    const chosen = event.target.files?.[0] ?? null;
    if (chosen) selectFile(chosen);
    event.target.value = "";
  };

  const onDrop = (event: DragEvent<HTMLElement>) => {
    event.preventDefault();
    setDragging(false);
    if (busy) return;
    const chosen = event.dataTransfer.files?.[0] ?? null;
    if (chosen) selectFile(chosen);
  };

  const onDragOver = (event: DragEvent<HTMLElement>) => {
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    setDragging(true);
  };

  const changeEngine = (engineId: string) => {
    const next = engines?.find((candidate) => candidate.id === engineId);
    if (next) {
      setSelection(defaultsFor(next));
      setUploadError(null);
    }
  };

  const abortUpload = () => {
    setAborting(true);
    controllerRef.current?.abort();
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!engine || !file || blockedReason || busy) return;

    const controller = new AbortController();
    controllerRef.current = controller;
    setUploadError(null);
    setProgress(null);
    setAborting(false);
    setPhase("uploading");

    try {
      const created = await api.uploadJob(
        file,
        {
          engine_id: engine.id,
          model: active.model,
          language: active.language || undefined,
          transcript_mode: active.mode || undefined,
          word_timestamps: active.wordTimestamps,
        },
        {
          signal: controller.signal,
          onProgress: (fraction) => {
            if (mountedRef.current) setProgress(fraction);
          },
        },
      );
      if (!mountedRef.current) return;
      setPhase("queued");
      navigate(`/jobs/${created.id}`);
    } catch (requestError) {
      if (!mountedRef.current) return;
      setUploadError(requestError);
      setPhase("idle");
      setProgress(null);
    } finally {
      if (controllerRef.current === controller) controllerRef.current = null;
      if (mountedRef.current) setAborting(false);
    }
  };

  const header = (
    <PageHeader
      title="Nueva transcripción"
      subtitle="Sube un audio, elige motor y opciones y sigue el trabajo."
    />
  );

  const engineLoading = engines === null && engineError === null;
  const systemLoading = system === null && backendError === null;

  if (engineLoading || systemLoading) {
    return (
      <>
        {header}
        <Card>
          <Spinner label="Cargando motores y límites del servidor" />
        </Card>
      </>
    );
  }

  if (engineError && engines === null) {
    return (
      <>
        {header}
        <ErrorBanner
          title="No se pudieron cargar los motores"
          error={engineError}
          onRetry={() => setReloadToken((value) => value + 1)}
        />
      </>
    );
  }

  if (system === null) {
    return (
      <>
        {header}
        <ErrorBanner
          title="No se pudieron cargar los límites del servidor"
          error={
            backendError ?? new Error("El backend no devolvió la configuración del sistema.")
          }
          onRetry={() => void refresh()}
        />
      </>
    );
  }

  if (!engines || engines.length === 0) {
    return (
      <>
        {header}
        <Card>
          <EmptyState title="No hay motores disponibles">
            Revisa la configuración del backend y vuelve a cargar la página.
          </EmptyState>
        </Card>
      </>
    );
  }

  if (!engine) {
    return (
      <>
        {header}
        <Card>
          <EmptyState title="No hay ningún motor disponible">
            Revisa la configuración del backend y vuelve a cargar la página.
          </EmptyState>
        </Card>
      </>
    );
  }

  const uploadErrorTitle =
    uploadError instanceof ApiError && uploadError.code === "aborted"
      ? "Subida cancelada"
      : undefined;

  return (
    <>
      {header}
      {uploadError ? (
        <div style={{ marginBottom: "1rem" }}>
          <ErrorBanner title={uploadErrorTitle} error={uploadError} />
        </div>
      ) : null}
      {engineError ? (
        <div style={{ marginBottom: "1rem" }}>
          <ErrorBanner
            title="No se pudieron actualizar los motores"
            error={engineError}
            onRetry={() => setReloadToken((value) => value + 1)}
          />
        </div>
      ) : null}
      <form className="stack" onSubmit={submit} aria-busy={uploading || undefined}>
        <div className="grid-2" style={{ alignItems: "start" }}>
          <div className="stack">
            <Card
              title="Archivo"
              hint="Audio o vídeo. El servidor valida el contenido real antes de procesarlo."
            >
              <div className="stack">
                {file ? (
                  <div
                    className={`dropzone${dragging ? " is-dragging" : ""}`}
                    style={{ cursor: "default" }}
                    onDrop={onDrop}
                    onDragOver={onDragOver}
                    onDragLeave={() => setDragging(false)}
                  >
                    <span
                      className="dropzone-title"
                      style={{ overflowWrap: "anywhere" }}
                    >
                      {file.name}
                    </span>
                    <span className="small muted">
                      {formatBytes(file.size)} · {fileFormat(file)}
                    </span>
                    {sizeError ? (
                      <p className="field-hint" role="alert" style={{ color: "var(--danger)" }}>
                        {sizeError}
                      </p>
                    ) : null}
                    <div className="row">
                      <Button size="sm" onClick={openPicker} disabled={busy}>
                        Cambiar fichero
                      </Button>
                      <Button
                        size="sm"
                        variant="danger"
                        onClick={() => selectFile(null)}
                        disabled={busy}
                      >
                        Quitar
                      </Button>
                    </div>
                  </div>
                ) : (
                  <button
                    type="button"
                    className={`dropzone${dragging ? " is-dragging" : ""}`}
                    onClick={openPicker}
                    onDrop={onDrop}
                    onDragOver={onDragOver}
                    onDragLeave={() => setDragging(false)}
                  >
                    <span className="dropzone-title">Arrastra un audio o vídeo</span>
                    <span className="small muted">o pulsa para elegir un fichero</span>
                    <span className="small muted mono">
                      WAV · MP3 · M4A · FLAC · OGG · OPUS · WEBM · MP4
                    </span>
                  </button>
                )}
                <input
                  ref={inputRef}
                  type="file"
                  accept={ACCEPT}
                  className="visually-hidden"
                  aria-label="Archivo de audio o vídeo"
                  tabIndex={-1}
                  disabled={busy}
                  onChange={onInputChange}
                />
                <p className="small muted no-margin">
                  Tamaño máximo: {formatBytes(system.limits.max_upload_bytes)} · Duración
                  máxima: {formatDuration(system.limits.max_duration_s)}
                </p>
              </div>
            </Card>

            <Card title="Motor y opciones" hint="Solo se muestran las capacidades declaradas por el motor.">
              <div className="stack">
                {engines.length > 1 ? (
                  <Field label="Motor" htmlFor="transcription-engine">
                    <select
                      id="transcription-engine"
                      className="select"
                      value={engine.id}
                      onChange={(event) => changeEngine(event.target.value)}
                      disabled={busy}
                    >
                      {engines.map((candidate) => (
                        <option key={candidate.id} value={candidate.id}>
                          {candidate.id}
                        </option>
                      ))}
                    </select>
                  </Field>
                ) : (
                  <div className="field">
                    <span className="field-label">Motor</span>
                    <p className="mono no-margin">{engine.id}</p>
                  </div>
                )}

                {engine.models.length > 0 ? (
                  <Field
                    label="Modelo"
                    htmlFor="transcription-model"
                    hint={`${engine.models.length} ${
                      engine.models.length === 1 ? "modelo disponible" : "modelos disponibles"
                    } en ${engine.id}.`}
                  >
                    <select
                      id="transcription-model"
                      className="select"
                      value={active.model}
                      onChange={(event) =>
                        setSelection((previous) => ({
                          ...previous,
                          model: event.target.value,
                        }))
                      }
                      disabled={busy}
                    >
                      {engine.models.map((model) => (
                        <option key={model} value={model}>
                          {model}
                        </option>
                      ))}
                    </select>
                  </Field>
                ) : null}

                {engine.languages.length > 0 ? (
                  <Field label="Idioma" htmlFor="transcription-language">
                    <select
                      id="transcription-language"
                      className="select"
                      value={active.language}
                      onChange={(event) =>
                        setSelection((previous) => ({
                          ...previous,
                          language: event.target.value,
                        }))
                      }
                      disabled={busy}
                    >
                      {engine.languages.map((language) => (
                        <option key={language} value={language}>
                          {languageLabel(language)}
                        </option>
                      ))}
                    </select>
                  </Field>
                ) : null}

                {engine.transcript_modes.length > 0 ? (
                  <Field label="Modo de transcripción" htmlFor="transcription-mode">
                    <select
                      id="transcription-mode"
                      className="select"
                      value={active.mode}
                      onChange={(event) =>
                        setSelection((previous) => ({
                          ...previous,
                          mode: event.target.value,
                        }))
                      }
                      disabled={busy}
                    >
                      {engine.transcript_modes.map((mode) => (
                        <option key={mode} value={mode}>
                          {modeLabel(mode)}
                        </option>
                      ))}
                    </select>
                  </Field>
                ) : null}

                {engine.word_timestamps ? (
                  <label className="checkbox">
                    <input
                      type="checkbox"
                      checked={active.wordTimestamps}
                      onChange={(event) =>
                        setSelection((previous) => ({
                          ...previous,
                          wordTimestamps: event.target.checked,
                        }))
                      }
                      disabled={busy}
                    />
                    <span>
                      Timestamps por palabra
                      {engine.word_resolution_ms
                        ? ` (resolución ${engine.word_resolution_ms} ms)`
                        : null}
                    </span>
                  </label>
                ) : null}
              </div>
            </Card>
          </div>

          <Card
            className="summary-panel"
            title="Resumen"
            hint="Revisa las opciones antes de enviar el trabajo."
          >
            <div className="stack">
              <dl className="kv">
                <dt>Motor</dt>
                <dd className="mono">{engine.id}</dd>
                <dt>Modelo</dt>
                <dd className="mono">{active.model || "—"}</dd>
                <dt>Idioma</dt>
                <dd>
                  {engine.languages.length > 0
                    ? languageLabel(active.language)
                    : "Predeterminado del motor"}
                </dd>
                <dt>Modo</dt>
                <dd>
                  {engine.transcript_modes.length > 0
                    ? modeLabel(active.mode)
                    : "Predeterminado del motor"}
                </dd>
                <dt>Timestamps</dt>
                <dd>
                  {engine.word_timestamps && active.wordTimestamps
                    ? "Por palabra"
                    : engine.segment_timestamps
                      ? "Solo por segmento"
                      : "Sin timestamps"}
                </dd>
                <dt>Fichero</dt>
                <dd>{file ? `${file.name} (${formatBytes(file.size)})` : "Sin seleccionar"}</dd>
              </dl>

              <div className="banner banner-info" role="note">
                <div>
                  <div className="banner-title">Privacidad</div>
                  <div className="small">
                    El audio se envía solo a este backend y permanece en la instalación.
                    No se contacta con servicios externos.
                  </div>
                </div>
              </div>

              {uploading ? (
                <div className="stack-sm" role="status" aria-live="polite">
                  {progress == null ? (
                    <Spinner label="Subiendo" />
                  ) : (
                    <>
                      <div className="row-between small">
                        <span>Subiendo</span>
                        <span className="mono">{Math.round(progress * 100)} %</span>
                      </div>
                      <progress
                        max={100}
                        value={Math.round(progress * 100)}
                        aria-label="Progreso de subida"
                        style={{ width: "100%" }}
                      />
                    </>
                  )}
                  <Button
                    variant="danger"
                    onClick={abortUpload}
                    disabled={aborting}
                    aria-live="polite"
                  >
                    {aborting ? "Cancelando…" : "Cancelar subida"}
                  </Button>
                </div>
              ) : null}

              {phase === "queued" ? <Spinner label="En cola" /> : null}

              <div className="stack-sm">
                <Button
                  type="submit"
                  variant="primary"
                  loading={busy}
                  disabled={Boolean(blockedReason)}
                  aria-describedby={blockedReason ? "transcription-submit-reason" : undefined}
                >
                  {uploading ? "Subiendo" : phase === "queued" ? "En cola" : "Iniciar transcripción"}
                </Button>
                {blockedReason ? (
                  <p className="small muted no-margin" id="transcription-submit-reason">
                    {blockedReason}
                  </p>
                ) : (
                  <p className="small muted no-margin">
                    El trabajo se pondrá en cola y podrás seguirlo desde su página.
                  </p>
                )}
              </div>
            </div>
          </Card>
        </div>
      </form>
    </>
  );
}
