import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";

import type { LiveConfigResponse } from "../api/client";
import { liveSocketUrl } from "../api/client";
import { useApi, useConnection } from "../app/context";
import { Button, Card, Field, PageHeader } from "../components/ui";
import {
  MAX_LOCAL_RECORDING_BYTES,
  MAX_LOCAL_RECORDING_SECONDS,
  PcmCapture,
  encodeFrame,
  encodeWav,
  formatClock,
  segmentsToSrt,
  segmentsToTxt,
  type LiveSegment,
} from "../lib/audio";
import {
  initialLiveState,
  liveReducer,
  type ServerEvent,
  type LiveStatus,
} from "../live/protocol";

const STATUS_LABEL: Record<LiveStatus, string> = {
  idle: "Listo",
  requesting: "Solicitando permiso",
  connecting: "Conectando",
  active: "En directo",
  paused: "En pausa",
  stopping: "Cerrando",
  completed: "Completado",
  incomplete: "Completado con pérdidas",
  error: "Error",
  disconnected: "Desconectado",
};

function statusTone(status: LiveStatus): string {
  if (status === "active") return "badge-completed";
  if (status === "paused" || status === "stopping") return "badge-active";
  if (status === "completed") return "badge-completed";
  if (status === "incomplete") return "badge-active";
  if (status === "error") return "badge-failed";
  if (status === "disconnected") return "badge-cancelled";
  return "badge-active";
}

function download(filename: string, blob: Blob): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function LivePage() {
  const api = useApi();
  const { baseUrl } = useConnection();
  const [view, dispatch] = useReducer(liveReducer, initialLiveState);
  const [config, setConfig] = useState<LiveConfigResponse | null>(null);
  const [configError, setConfigError] = useState<string | null>(null);
  const [source, setSource] = useState<"microphone" | "system">("microphone");
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [deviceId, setDeviceId] = useState("");
  const [engineId, setEngineId] = useState("");
  const [model, setModel] = useState("");
  const [language, setLanguage] = useState("es");
  const [partials, setPartials] = useState(false);
  const [persist, setPersist] = useState(false);
  const [recording, setRecording] = useState(false);
  const [recordingUrl, setRecordingUrl] = useState<string | null>(null);
  const [level, setLevel] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const partialsTouchedRef = useRef(false);

  const wsRef = useRef<WebSocket | null>(null);
  const captureRef = useRef<PcmCapture | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const sequenceRef = useRef(0);
  const sendingRef = useRef(false);
  const completedRef = useRef(false);
  const recordingRef = useRef(false);
  const recordingChunksRef = useRef<Int16Array[]>([]);
  const recordingBytesRef = useRef(0);
  const recordingFramesRef = useRef(0);
  const recordingUrlRef = useRef<string | null>(null);
  const stopTimerRef = useRef<number | null>(null);

  useEffect(() => {
    recordingRef.current = recording;
  }, [recording]);

  useEffect(() => {
    recordingUrlRef.current = recordingUrl;
  }, [recordingUrl]);

  useEffect(() => {
    let cancelled = false;
    api
      .getLiveConfig()
      .then((payload) => {
        if (cancelled) return;
        setConfig(payload);
        const firstEngine = payload.engines[0];
        if (firstEngine) {
          setEngineId((current) => current || firstEngine.id);
          setModel((current) => current || firstEngine.models[0] || "");
          setLanguage((current) =>
            firstEngine.languages.includes(current) ? current : firstEngine.languages[0] ?? "es",
          );
        }
        if (!partialsTouchedRef.current) setPartials(payload.partials_default);
      })
      .catch((reason: unknown) => {
        if (!cancelled) {
          setConfigError(reason instanceof Error ? reason.message : "No se pudo leer la configuración.");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [api]);

  const refreshDevices = useCallback(async () => {
    if (!navigator.mediaDevices?.enumerateDevices) return;
    try {
      const all = await navigator.mediaDevices.enumerateDevices();
      const inputs = all.filter((device) => device.kind === "audioinput");
      setDevices(inputs);
      // Keep the system default ("") unless the selected device disappeared.
      setDeviceId((current) =>
        inputs.some((device) => device.deviceId === current) ? current : "",
      );
    } catch {
      // Device labels require permission; the list may be empty.
    }
  }, []);

  const requestDeviceLabels = useCallback(async () => {
    if (!navigator.mediaDevices?.getUserMedia) {
      setError("Este navegador no expone captura de audio.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      stream.getTracks().forEach((track) => track.stop());
      await refreshDevices();
    } catch (reason) {
      setError(
        reason instanceof Error
          ? `No se pudo acceder al micrófono: ${reason.message}`
          : "No se pudo acceder al micrófono.",
      );
    }
  }, [refreshDevices]);

  useEffect(() => {
    void refreshDevices();
    const handler = () => void refreshDevices();
    navigator.mediaDevices?.addEventListener?.("devicechange", handler);
    return () => navigator.mediaDevices?.removeEventListener?.("devicechange", handler);
  }, [refreshDevices]);

  const selectedEngine = useMemo(
    () => config?.engines.find((engine) => engine.id === engineId) ?? config?.engines[0],
    [config, engineId],
  );

  useEffect(() => {
    if (!selectedEngine) return;
    if (!selectedEngine.models.includes(model)) setModel(selectedEngine.models[0] ?? "");
    if (!selectedEngine.languages.includes(language)) {
      setLanguage(selectedEngine.languages.includes("es") ? "es" : selectedEngine.languages[0] ?? "es");
    }
  }, [selectedEngine, model, language]);

  const cleanupMedia = useCallback(() => {
    sendingRef.current = false;
    captureRef.current?.stop();
    captureRef.current = null;
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    setLevel(0);
  }, []);

  const closeSocket = useCallback(() => {
    const socket = wsRef.current;
    wsRef.current = null;
    if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) {
      try {
        socket.close();
      } catch {
        // Already closing.
      }
    }
  }, []);

  const discardRecording = useCallback(() => {
    recordingChunksRef.current = [];
    recordingBytesRef.current = 0;
    recordingFramesRef.current = 0;
    setRecordingUrl((previous) => {
      if (previous) URL.revokeObjectURL(previous);
      return null;
    });
  }, []);

  const cleanupAll = useCallback(() => {
    if (stopTimerRef.current != null) {
      window.clearTimeout(stopTimerRef.current);
      stopTimerRef.current = null;
    }
    cleanupMedia();
    closeSocket();
    discardRecording();
  }, [cleanupMedia, closeSocket, discardRecording]);

  useEffect(() => {
    return () => {
      cleanupAll();
      if (recordingUrlRef.current) URL.revokeObjectURL(recordingUrlRef.current);
    };
  }, [cleanupAll]);

  const finalizeRecording = useCallback(() => {
    // Finalise whatever was captured, even if recording hit its local cap.
    if (recordingChunksRef.current.length === 0) return;
    const blob = encodeWav(recordingChunksRef.current);
    const url = URL.createObjectURL(blob);
    setRecordingUrl((previous) => {
      if (previous) URL.revokeObjectURL(previous);
      return url;
    });
    recordingChunksRef.current = [];
    recordingBytesRef.current = 0;
    recordingFramesRef.current = 0;
  }, []);

  const handleEvent = useCallback(
    (event: ServerEvent) => {
      dispatch({ type: "server", event });
      if (event.type === "completed") {
        completedRef.current = true;
        if (stopTimerRef.current != null) {
          window.clearTimeout(stopTimerRef.current);
          stopTimerRef.current = null;
        }
        cleanupMedia();
        finalizeRecording();
      }
      if (event.type === "error" && event.fatal) {
        setError(`${event.code}: ${event.message}`);
        cleanupMedia();
      }
    },
    [cleanupMedia, finalizeRecording],
  );

  const startCapture = useCallback(
    async (stream: MediaStream) => {
      const capture = new PcmCapture({
        frameMs: 100,
        onFrame: (pcm) => {
          // Sequence follows captured frames, not only frames that made it to
          // the socket. Paused/backpressure gaps are therefore visible to the
          // server instead of silently compressing the timeline.
          const sequence = sequenceRef.current;
          sequenceRef.current += 1;
          dispatch({ type: "frame_captured" });
          if (recordingRef.current) {
            const nextBytes = recordingBytesRef.current + pcm.length * 2;
            const nextSeconds = (recordingFramesRef.current + 1) * 0.1;
            if (
              nextBytes > MAX_LOCAL_RECORDING_BYTES ||
              nextSeconds > MAX_LOCAL_RECORDING_SECONDS
            ) {
              recordingRef.current = false;
              setRecording(false);
              dispatch({
                type: "notice",
                code: "recording_limit",
                message: "La grabación local alcanzó su límite y se ha detenido.",
              });
            } else {
              recordingChunksRef.current.push(pcm.slice());
              recordingBytesRef.current = nextBytes;
              recordingFramesRef.current += 1;
            }
          }
          if (!sendingRef.current) return;
          const socket = wsRef.current;
          if (!socket || socket.readyState !== WebSocket.OPEN) {
            dispatch({ type: "client_dropped" });
            return;
          }
          if (socket.bufferedAmount > 512 * 1024) {
            dispatch({ type: "client_dropped" });
            return;
          }
          try {
            socket.send(encodeFrame(sequence, pcm));
          } catch {
            sendingRef.current = false;
            dispatch({ type: "client_dropped" });
            return;
          }
          dispatch({ type: "frame_sent" });
        },
        onLevel: setLevel,
        onError: (reason) => setError(reason.message),
      });
      captureRef.current = capture;
      // Send from the first captured frame: waiting for start() would drop the
      // first ~100 ms, which may contain the first syllable.
      sendingRef.current = true;
      await capture.start(stream);
    },
    [],
  );

  const start = useCallback(async () => {
    if (busy) return;
    if (!config) {
      setError("La configuración de Live aún no está disponible.");
      return;
    }
    if (!model) {
      setError("Selecciona un modelo antes de iniciar.");
      return;
    }
    setBusy(true);
    setError(null);
    setConfigError(null);
    dispatch({ type: "reset" });
    completedRef.current = false;
    sequenceRef.current = 0;
    recordingChunksRef.current = [];
    recordingBytesRef.current = 0;
    recordingFramesRef.current = 0;
    setRecordingUrl((previous) => {
      if (previous) URL.revokeObjectURL(previous);
      return null;
    });

    try {
      dispatch({ type: "status", status: "requesting" });
      if (!navigator.mediaDevices) throw new Error("Este navegador no expone captura de audio.");
      let stream: MediaStream;
      if (source === "system") {
        const getDisplayMedia = navigator.mediaDevices.getDisplayMedia?.bind(navigator.mediaDevices);
        if (!getDisplayMedia) throw new Error("Este navegador no permite capturar audio de pantalla.");
        stream = await getDisplayMedia({ audio: true, video: true });
        stream.getVideoTracks().forEach((track) => track.stop());
        if (stream.getAudioTracks().length === 0) {
          stream.getTracks().forEach((track) => track.stop());
          throw new Error(
            "La fuente elegida no incluyó audio. En Linux, comparte una pestaña con audio o usa el micrófono.",
          );
        }
      } else {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: {
            ...(deviceId ? { deviceId: { exact: deviceId } } : {}),
            channelCount: 1,
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
        });
        await refreshDevices();
      }
      streamRef.current = stream;
      const track = stream.getAudioTracks()[0];
      if (track) {
        track.onended = () => {
          setError("El dispositivo de audio se desconectó. La sesión se cerrará.");
          cleanupMedia();
          if (wsRef.current?.readyState === WebSocket.OPEN) {
            wsRef.current.send(JSON.stringify({ type: "stop" }));
          }
        };
      }

      const ticket = await api.createLiveTicket();
      const socket = new WebSocket(liveSocketUrl(baseUrl));
      socket.binaryType = "arraybuffer";
      wsRef.current = socket;
      dispatch({ type: "status", status: "connecting" });
      socket.onmessage = (message) => {
        if (typeof message.data !== "string") return;
        let event: ServerEvent;
        try {
          event = JSON.parse(message.data) as ServerEvent;
        } catch {
          return;
        }
        handleEvent(event);
        if (event.type === "ready" && streamRef.current && !captureRef.current) {
          void startCapture(streamRef.current).catch((reason: unknown) => {
            setError(reason instanceof Error ? reason.message : "No se pudo iniciar la captura.");
            socket.send(JSON.stringify({ type: "stop" }));
          });
        }
      };

      await new Promise<void>((resolve, reject) => {
        const timeout = window.setTimeout(() => reject(new Error("El servidor no respondió.")), 10_000);
        socket.onopen = () => {
          window.clearTimeout(timeout);
          socket.send(
            JSON.stringify({
              type: "hello",
              protocol: config.protocol,
              version: config.version,
              ticket: ticket.ticket,
              config: {
                engine: engineId || undefined,
                model,
                language: language || undefined,
                partials,
                persist,
                frame_ms: 100,
              },
            }),
          );
          resolve();
        };
        socket.onerror = () => {
          window.clearTimeout(timeout);
          reject(new Error("No se pudo abrir el WebSocket."));
        };
        socket.onclose = () => {
          window.clearTimeout(timeout);
        };
      });

      socket.onerror = () => {
        setError("La conexión en directo falló.");
        dispatch({ type: "status", status: "error" });
        cleanupAll();
      };
      socket.onclose = () => {
        if (stopTimerRef.current != null) {
          window.clearTimeout(stopTimerRef.current);
          stopTimerRef.current = null;
        }
        cleanupMedia();
        if (!completedRef.current) {
          dispatch({ type: "status", status: "disconnected" });
          setError((current) => current ?? "La sesión se desconectó. El audio en vuelo se perdió.");
        }
      };
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : "No se pudo iniciar la sesión.";
      setError(message);
      dispatch({ type: "status", status: "error" });
      cleanupAll();
    } finally {
      setBusy(false);
    }
  }, [
    api,
    baseUrl,
    busy,
    cleanupAll,
    config,
    deviceId,
    engineId,
    handleEvent,
    language,
    model,
    partials,
    persist,
    refreshDevices,
    source,
    startCapture,
  ]);

  const stop = useCallback(() => {
    if (view.status !== "active" && view.status !== "paused") return;
    dispatch({ type: "status", status: "stopping" });
    // Flush the last partial frame, then tell the server to close the segment.
    captureRef.current?.stop();
    captureRef.current = null;
    sendingRef.current = false;
    const socket = wsRef.current;
    if (socket?.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({ type: "stop" }));
      stopTimerRef.current = window.setTimeout(() => {
        if (!completedRef.current) {
          socket.close();
          cleanupAll();
          setError("El servidor no confirmó el cierre; se cerró la conexión.");
        }
      }, 30_000);
    } else {
      cleanupAll();
    }
  }, [cleanupAll, view.status]);

  const pause = useCallback(() => {
    if (view.status !== "active") return;
    sendingRef.current = false;
    wsRef.current?.send(JSON.stringify({ type: "pause" }));
  }, [view.status]);

  const resume = useCallback(() => {
    if (view.status !== "paused") return;
    sendingRef.current = true;
    wsRef.current?.send(JSON.stringify({ type: "resume" }));
  }, [view.status]);

  const finalText = useMemo(
    () => view.finals.map((segment) => segment.text).join(" ").trim(),
    [view.finals],
  );
  const partialSegments = useMemo(
    () =>
      Object.values(view.partials).sort(
        (left, right) => left.start - right.start || left.segmentId - right.segmentId,
      ),
    [view.partials],
  );
  const running = ["requesting", "connecting", "active", "paused", "stopping"].includes(view.status);

  const copyText = useCallback(async () => {
    if (!finalText) return;
    try {
      await navigator.clipboard.writeText(finalText);
    } catch {
      setError("El navegador no permitió copiar al portapapeles.");
    }
  }, [finalText]);

  const exportText = useCallback(
    (format: "txt" | "srt" | "json") => {
      if (view.finals.length === 0) return;
      if (format === "txt") {
        download(
          "voxmancer-live.txt",
          new Blob([segmentsToTxt(view.finals, view.integrity)], { type: "text/plain" }),
        );
      } else if (format === "srt") {
        download(
          "voxmancer-live.srt",
          new Blob([segmentsToSrt(view.finals, view.integrity)], { type: "text/plain" }),
        );
      } else {
        download(
          "voxmancer-live.json",
          new Blob(
            [
              JSON.stringify(
                {
                  text: finalText,
                  segments: view.finals,
                  complete: view.integrity ? view.integrity.complete : true,
                  integrity: view.integrity,
                  metrics: view.metrics,
                },
                null,
                2,
              ),
            ],
            { type: "application/json" },
          ),
        );
      }
    },
    [finalText, view.finals, view.integrity, view.metrics],
  );

  return (
    <>
      <PageHeader
        title="Voxmancer Live"
        subtitle="Transcripción incremental segmentada. Cohere no tiene streaming nativo: VAD cierra segmentos y el motor los transcribe."
      />

      {configError ? (
        <div className="banner banner-warning" role="status">
          <div>
            <div className="banner-title">Configuración no disponible</div>
            <div className="small">{configError}</div>
          </div>
        </div>
      ) : null}
      {error ? (
        <div className="banner banner-error" role="alert">
          <div>
            <div className="banner-title">No se pudo continuar</div>
            <div className="small">{error}</div>
          </div>
        </div>
      ) : null}
      {view.status === "incomplete" && view.integrity ? (
        <div className="banner banner-warning" role="alert">
          <div>
            <div className="banner-title">Transcripción incompleta</div>
            <div className="small">
              {view.integrity.completed_segments}/{view.integrity.expected_segments} segmentos
              completados, {view.integrity.failed_segments} fallidos,{" "}
              {view.integrity.empty_segments} vacíos, {view.integrity.missing_segments} ausentes,{" "}
              {view.integrity.frames_lost} frames perdidos. Las exportaciones incluyen esta
              advertencia; no se presenta como transcripción íntegra.
            </div>
          </div>
        </div>
      ) : null}

      <div className="grid-2" style={{ alignItems: "start" }}>
        <Card title="Sesión" hint="El audio se envía por WebSocket y no se guarda en el servidor.">
          <div className="stack">
            <Field label="Fuente de audio" htmlFor="live-source" hint="El audio de pestaña o pantalla es experimental y depende del navegador.">
              <select
                id="live-source"
                className="select"
                value={source}
                onChange={(event) => setSource(event.target.value as "microphone" | "system")}
                disabled={running}
              >
                <option value="microphone">Micrófono</option>
                <option value="system">Audio de pestaña o pantalla (experimental)</option>
              </select>
            </Field>

            {source === "microphone" ? (
              <Field label="Dispositivo" htmlFor="live-device" hint="Pulsa «Buscar micrófonos» para ver los nombres. El predeterminado del sistema ya está seleccionado.">
                <div className="stack-sm">
                  <select
                    id="live-device"
                    className="select"
                    value={deviceId}
                    onChange={(event) => setDeviceId(event.target.value)}
                    disabled={running}
                  >
                    <option value="">Micrófono predeterminado del sistema</option>
                    {devices.map((device, index) => (
                      <option key={device.deviceId || index} value={device.deviceId}>
                        {device.label || `Micrófono ${index + 1}`}
                      </option>
                    ))}
                  </select>
                  <Button size="sm" onClick={() => void requestDeviceLabels()} disabled={running}>
                    Buscar micrófonos
                  </Button>
                </div>
              </Field>
            ) : null}

            <div className="grid-2">
              <Field label="Motor" htmlFor="live-engine">
                <select
                  id="live-engine"
                  className="select"
                  value={engineId}
                  onChange={(event) => setEngineId(event.target.value)}
                  disabled={running || !config}
                >
                  {config?.engines.map((engine) => (
                    <option key={engine.id} value={engine.id}>
                      {engine.id}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label="Modelo" htmlFor="live-model">
                <select
                  id="live-model"
                  className="select"
                  value={model}
                  onChange={(event) => setModel(event.target.value)}
                  disabled={running || !selectedEngine}
                >
                  {selectedEngine?.models.map((name) => (
                    <option key={name} value={name}>
                      {name}
                    </option>
                  ))}
                </select>
              </Field>
            </div>

            <Field label="Idioma" htmlFor="live-language">
              <select
                id="live-language"
                className="select"
                value={language}
                onChange={(event) => setLanguage(event.target.value)}
                disabled={running || !selectedEngine}
              >
                {selectedEngine?.languages.map((code) => (
                  <option key={code} value={code}>
                    {code}
                  </option>
                ))}
              </select>
            </Field>

            <label className="checkbox">
              <input
                type="checkbox"
                checked={partials}
                onChange={(event) => {
                  partialsTouchedRef.current = true;
                  setPartials(event.target.checked);
                }}
                disabled={running}
              />
              Resultados provisionales (experimental; pueden cambiar)
            </label>

            <label className="checkbox">
              <input
                type="checkbox"
                checked={persist}
                onChange={(event) => setPersist(event.target.checked)}
                disabled={running}
              />
              Guardar esta sesión al terminar (texto e integridad; nunca el audio)
            </label>

            <label className="checkbox">
              <input
                type="checkbox"
                checked={recording}
                onChange={(event) => {
                  const enabled = event.target.checked;
                  recordingRef.current = enabled;
                  setRecording(enabled);
                  if (!enabled) {
                    recordingChunksRef.current = [];
                    recordingBytesRef.current = 0;
                    recordingFramesRef.current = 0;
                  }
                }}
                disabled={running}
              />
              Grabar localmente (desactivado por defecto; no se sube al servidor)
            </label>

            <div className="row">
              {!running ? (
                <Button variant="primary" onClick={() => void start()} loading={busy} disabled={!config}>
                  Iniciar
                </Button>
              ) : null}
              {view.status === "active" ? (
                <Button onClick={pause}>Pausar</Button>
              ) : null}
              {view.status === "paused" ? (
                <Button onClick={resume}>Reanudar</Button>
              ) : null}
              {view.status === "active" || view.status === "paused" ? (
                <Button variant="danger" onClick={stop}>
                  Detener
                </Button>
              ) : null}
            </div>
          </div>
        </Card>

        <Card title="Estado" hint="Solo refleja eventos del servidor y PCM real.">
          <div className="stack">
            <div className="row-between">
              <span className={`badge ${statusTone(view.status)}`} role="status">
                {STATUS_LABEL[view.status]}
              </span>
              <span className="mono small">{formatClock(view.audioClock)}</span>
            </div>
            <div className="row-between">
              <span className={`live-vad${view.vad ? " is-speech" : ""}`}>
                <span className="live-vad-dot" aria-hidden="true" />
                {view.vad ? "Voz detectada" : "Sin voz"}
              </span>
              <span className="small muted">
                {view.framesSent}/{view.framesCaptured} enviados ·{" "}
                {view.framesRejected + view.clientDropped} descartados
              </span>
            </div>
            <div
              className="level-meter"
              role="meter"
              aria-label="Nivel de audio"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(level * 100)}
            >
              <div className="level-meter-fill" style={{ width: `${Math.round(level * 100)}%` }} />
            </div>
            <div className="row small muted">
              <span>Buffer {view.bufferSeconds.toFixed(1)} s</span>
              <span>
                RTF motor {view.rtfSustained == null ? "—" : view.rtfSustained.toFixed(3)}
              </span>
              <span>
                RTF audio único{" "}
                {view.metrics?.rtf_unique == null ? "—" : view.metrics.rtf_unique.toFixed(3)}
              </span>
              <span>
                Amplificación{" "}
                {view.metrics?.work_amplification == null
                  ? "—"
                  : view.metrics.work_amplification.toFixed(2)}
              </span>
              <span>{view.sessionId ? `Sesión ${view.sessionId.slice(0, 8)}` : "Sin sesión"}</span>
            </div>
            <div className="row small muted">
              <span>
                1er parcial: sesión{" "}
                {view.metrics?.first_partial_from_session_s == null
                  ? "—"
                  : `${view.metrics.first_partial_from_session_s.toFixed(2)} s`}{" "}
                / voz{" "}
                {view.metrics?.first_partial_from_voice_s == null
                  ? "—"
                  : `${view.metrics.first_partial_from_voice_s.toFixed(2)} s`}
              </span>
              <span>
                Inicio inferencia{" "}
                {view.metrics == null
                  ? "—"
                  : `${view.metrics.inference_start_delay_s.toFixed(2)} s`}{" "}
                (local{" "}
                {view.metrics == null
                  ? "—"
                  : `${view.metrics.inference_local_delay_s.toFixed(2)} s`})
              </span>
              <span>
                Cola{" "}
                {view.metrics == null ? "—" : `${view.metrics.queue_latency_s.toFixed(2)} s`}
              </span>
              <span>
                Cierre→final{" "}
                {view.metrics == null ? "—" : `${view.metrics.final_latency_s.toFixed(2)} s`}
              </span>
            </div>
            {view.status === "completed" && recordingUrl ? (
              <div className="stack-sm">
                <div className="small muted">
                  Grabación local (no se ha subido al servidor). Contiene audio capturado, no
                  solo el audio enviado ({view.framesCaptured} capturados / {view.framesSent}{" "}
                  enviados).
                </div>
                <audio controls src={recordingUrl} style={{ width: "100%" }} />
                <Button size="sm" onClick={() => recordingUrl && fetch(recordingUrl).then((r) => r.blob()).then((b) => download("voxmancer-live.wav", b))}>
                  Descargar WAV
                </Button>
              </div>
            ) : null}
          </div>
        </Card>
      </div>

      <Card
        title="Transcripción"
        hint="Los definitivos son inmutables; los provisionales se reemplazan por segmento."
        actions={
          <div className="row">
            <Button size="sm" onClick={() => void copyText()} disabled={!finalText}>
              Copiar
            </Button>
            <Button size="sm" onClick={() => exportText("txt")} disabled={view.finals.length === 0}>
              TXT
            </Button>
            <Button size="sm" onClick={() => exportText("srt")} disabled={view.finals.length === 0}>
              SRT
            </Button>
            <Button size="sm" onClick={() => exportText("json")} disabled={view.finals.length === 0}>
              JSON
            </Button>
          </div>
        }
      >
        <div className="live-transcript" aria-live="polite">
          {view.finals.length === 0 && partialSegments.length === 0 ? (
            <p className="muted small">
              Inicia una sesión y habla. El texto definitivo aparecerá aquí; si activas los
              provisionales, se mostrarán aparte y se reemplazarán al cerrar el segmento.
            </p>
          ) : null}
          {view.finals.map((segment: LiveSegment) => (
            <article key={segment.segmentId} className="live-segment">
              <time className="live-time" dateTime={`PT${segment.start}S`}>
                {formatClock(segment.start)}–{formatClock(segment.end)}
              </time>
              <p>{segment.text}</p>
            </article>
          ))}
          {partialSegments.length > 0 ? (
            <div className="live-partial" aria-live="polite">
              <span className="badge badge-active">Provisional</span>
              {partialSegments.map((segment) => (
                <p key={segment.segmentId} className="live-partial-text">
                  {segment.text}
                </p>
              ))}
            </div>
          ) : null}
        </div>
      </Card>

      {view.notices.length > 0 ? (
        <Card title="Avisos" hint="Errores de protocolo, sobrecarga o advertencias del servidor.">
          <div className="stack-sm">
            {view.notices.slice(-5).map((notice, index) => (
              <div
                key={`${notice.at}-${notice.code}-${index}`}
                className={`banner ${notice.severity === "error" ? "banner-error" : "banner-warning"}`}
                role="status"
              >
                <div>
                  <div className="banner-title mono small">{notice.code}</div>
                  <div className="small">{notice.message}</div>
                </div>
              </div>
            ))}
          </div>
        </Card>
      ) : null}
    </>
  );
}
