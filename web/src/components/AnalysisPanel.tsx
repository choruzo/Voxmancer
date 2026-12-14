import { useCallback, useEffect, useState } from "react";

import { useApi } from "../app/context";
import { providerNames } from "./ProviderCard";
import type { AnalysisItem, DiarizationResponse, SystemInfo } from "../api/client";
import { Button, Card, ErrorBanner, Spinner, StatusBadge } from "./ui";
import { errorMessage } from "../lib/errors";

const ACTIVE = new Set(["queued", "running"]);

type Profile = "summary" | "minutes" | "actions" | "study" | "custom" | "chat";

const PROFILE_LABELS: Record<Profile, string> = {
  summary: "Resumen ejecutivo",
  study: "Apuntes de estudio",
  custom: "Personalizado",
  chat: "Chat con la grabación",
  minutes: "Acta",
  actions: "Solo tareas",
};

export function AnalysisPanel({
  jobId,
  onSpeakers,
}: {
  jobId: string;
  onSpeakers?: (map: Record<number, string>) => void;
}) {
  const api = useApi();
  const [items, setItems] = useState<AnalysisItem[]>([]);
  const [system, setSystem] = useState<SystemInfo | null>(null);
  const [choice, setChoice] = useState("");
  const [consent, setConsent] = useState("");
  const [question, setQuestion] = useState("");
  const [custom, setCustom] = useState("");
  const [followUp, setFollowUp] = useState(false);
  const [selected, setSelected] = useState("");
  const [profile, setProfile] = useState<Profile>("summary");
  const [busy, setBusy] = useState<"diarization" | "llm" | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [diarization, setDiarization] = useState<DiarizationResponse | null>(null);

  const load = useCallback(async () => {
    try {
      const [next, sys] = await Promise.all([
        api.listAnalysis(jobId),
        api.getSystem(),
      ]);
      setItems(next);
      setSystem(sys);
      setError(null);
    } catch (err) {
      setError(err);
    }
  }, [api, jobId]);

  useEffect(() => {
    void load();
  }, [load]);

  const running = items.some((item) => ACTIVE.has(item.status));
  useEffect(() => {
    if (!running) return;
    const timer = window.setInterval(() => void load(), 1500);
    return () => window.clearInterval(timer);
  }, [running, load]);

  const diarizationItem = [...items].reverse().find((item) => item.kind === "diarization");
  const analyses = items.filter((item) => item.kind === "llm");
  const llmItem = analyses.find((item) => item.id === selected) ?? analyses[0];
  const providers = system?.llm?.providers ?? [];
  const destination = providers.find((p) => p.id === (choice || system?.llm?.default));
  const instructions = profile === "custom" ? custom : profile === "chat" ? question : undefined;
  const previous = profile === "chat" && llmItem?.profile === "chat" && !llmItem.stale
    && llmItem.status === "succeeded" && llmItem.result?.provenance?.provider_revision === destination?.revision
    ? llmItem.id : undefined;
  const usage = llmItem?.result?.provenance?.usage;
  const allowed = destination?.enabled && (!destination.remote || consent === destination.revision)
    && (instructions === undefined || instructions.trim().length > 0);


  useEffect(() => {
    if (diarizationItem?.status !== "succeeded") {
      setDiarization(null);
      return;
    }
    let cancelled = false;
    void api
      .getDiarization(jobId)
      .then((payload) => {
        if (cancelled) return;
        setDiarization(payload);
        if (onSpeakers) {
          const map: Record<number, string> = {};
          for (const segment of payload.segments) {
            if (segment.speaker) map[segment.index] = segment.speaker;
          }
          onSpeakers(map);
        }
      })
      .catch(() => {
        if (!cancelled) setDiarization(null);
      });
    return () => {
      cancelled = true;
    };
  }, [api, diarizationItem?.status, jobId, onSpeakers]);

  const run = async (kind: "diarization" | "llm") => {
    setBusy(kind);
    setError(null);
    try {
      const created = await api.createAnalysis(
        jobId,
        kind === "llm" ? {
          kind, profile, instructions,
          provider: destination?.id,
          provider_revision: destination?.revision,
          remote_consent: destination?.remote && consent === destination.revision,
          previous_id: followUp ? previous : undefined,
        } : { kind },
      );
      if (kind === "llm") {
        setSelected(created.id);
        setConsent("");
        if (profile === "chat") { setQuestion(""); setFollowUp(true); }
      }
      await load();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(null);
    }
  };

  const cancel = async (item: AnalysisItem) => {
    setError(null);
    try {
      await api.cancelAnalysis(item.id);
      await load();
    } catch (err) {
      setError(err);
    }
  };

  const llmResult = llmItem?.result?.result;
  const llmWarnings = llmItem?.result?.warnings ?? [];

  return (
    <div className="stack">
      <Card
        title="Hablantes (diarización)"
        hint="Etiquetas de clúster S1..Sn, no identidades. Es un dato derivado y puede fallar."
        actions={
          <Button
            size="sm"
            loading={busy === "diarization"}
            disabled={!system?.diarization?.available || busy !== null}
            onClick={() => void run("diarization")}
          >
            Diarizar
          </Button>
        }
      >
        {!system?.diarization?.available ? (
          <p className="small muted no-margin">
            {system?.diarization?.reason ??
              "La diarización no está configurada en este servidor."}
          </p>
        ) : diarizationItem ? (
          <div className="stack-sm">
            <div className="row">
              <StatusBadge status={diarizationItem.status} />
              {ACTIVE.has(diarizationItem.status) ? (
                <Button size="sm" variant="ghost" onClick={() => void cancel(diarizationItem)}>
                  Cancelar
                </Button>
              ) : null}
            </div>
            {diarizationItem.status === "succeeded" && diarization ? (
              <>
                <p className="small no-margin">
                  {diarization.speaker_count} hablante(s) detectado(s) ·{" "}
                  {diarization.turns.length} turnos
                </p>
                {diarization.synthetic ? (
                  <p className="small muted no-margin">
                    Resultado sintético de pruebas; no es diarización real.
                  </p>
                ) : null}
                {diarization.warnings.length > 0 ? (
                  <p className="small muted no-margin">{diarization.warnings.join(", ")}</p>
                ) : null}
              </>
            ) : null}
            {diarizationItem.error_message ? (
              <p className="small muted no-margin">{diarizationItem.error_message}</p>
            ) : null}
          </div>
        ) : (
          <p className="small muted no-margin">
            Aún no hay diarización. El audio original y el texto del ASR no se modifican.
          </p>
        )}
      </Card>

      <Card
        title="Análisis con LLM"
        hint="Revisa las citas antes de usar el resultado. El audio permanece en Voxmancer."
      >
        <div className="stack">
          {providers.length ? (
            <form className="stack-sm" onSubmit={(event) => {
              event.preventDefault();
              if (allowed && busy === null) void run("llm");
            }}>
              <div className="grid-2">
                <label className="small">Proveedor y modelo
                  <select className="select" aria-label="Proveedor y modelo" value={destination?.id ?? ""}
                    disabled={busy !== null} onChange={(e) => {
                      setChoice(e.target.value); setConsent(""); setFollowUp(false);
                    }}>
                    {!destination && <option value="" disabled>Selecciona un proveedor</option>}
                    {providers.map((p) => <option key={p.id} value={p.id}>
                      {providerNames[p.id]} · {p.model} · {p.remote ? "Remoto" : "Local"}
                    </option>)}
                  </select>
                </label>
                <label className="small">Tipo de análisis
                  <select className="select" aria-label="Perfil de análisis" value={profile}
                    disabled={busy !== null} onChange={(e) => { setProfile(e.target.value as Profile); setConsent(""); }}>
                    {Object.entries(PROFILE_LABELS).map(([value, label]) => (
                      <option key={value} value={value}>{label}</option>
                    ))}
                  </select>
                </label>
              </div>
              {instructions !== undefined && (
                <textarea className="textarea" required maxLength={4000} disabled={busy !== null}
                  aria-label={profile === "chat" ? "Pregunta" : "Instrucciones"}
                  placeholder={profile === "chat" ? "¿Qué se acordó sobre la entrega?" : "Indica qué quieres extraer de esta grabación"}
                  value={instructions} onChange={(e) => (profile === "chat" ? setQuestion : setCustom)(e.target.value)} />
              )}
              {previous && <label className="small">
                <input type="checkbox" checked={followUp} onChange={(e) => { setFollowUp(e.target.checked); setConsent(""); }} />
                Incluir la pregunta y la respuesta seleccionadas como contexto
              </label>}
              {destination && !destination.enabled ? (
                <p className="small muted no-margin">El servidor tiene desactivadas las conexiones remotas.</p>
              ) : destination?.remote ? (
                <label className="small">
                  <input type="checkbox" checked={consent === destination.revision}
                    onChange={(e) => setConsent(e.target.checked ? destination.revision : "")} />
                  Autorizo enviar la transcripción, las instrucciones y el contexto elegido a <strong>{destination.host}</strong> para este análisis. Puede consumir créditos.
                </label>
              ) : null}
              <div className="row">
                <Button type="submit" variant="primary" loading={busy === "llm"} disabled={!allowed || busy !== null}>
                  {profile === "chat" ? "Preguntar" : "Generar"}
                </Button>
              </div>
            </form>
          ) : <p className="small muted no-margin">Configura un proveedor de IA en Ajustes para analizar la transcripción.</p>}
          {analyses.length > 1 && <label className="small">Historial de análisis
            <select className="select" aria-label="Historial de análisis" value={llmItem?.id}
              onChange={(e) => { setSelected(e.target.value); setConsent(""); }}>
              {analyses.map((item, index) => <option key={item.id} value={item.id}>
                {analyses.length - index} · {item.result?.question ?? PROFILE_LABELS[item.profile as Profile]} · {item.status}
              </option>)}
            </select>
          </label>}
          {llmItem ? (
            <div className="stack-sm">
              <div className="row">
                <StatusBadge status={llmItem.status} />
                {usage && <span className="small muted">{usage.input_tokens || usage.output_tokens
                  ? `Tokens · ${usage.input_tokens} de entrada · ${usage.output_tokens} de salida`
                  : "Consumo no informado"}</span>}
                {llmItem.stale ? <span className="badge badge-active">Desactualizado</span> : null}
                {llmItem.result?.provenance?.model_returned ||
                llmItem.result?.provenance?.model_requested ? (
                  <span className="small muted">
                    {String(
                      llmItem.result?.provenance?.model_returned ??
                        llmItem.result?.provenance?.model_requested,
                    )}
                  </span>
                ) : null}
                {ACTIVE.has(llmItem.status) ? (
                  <Button size="sm" variant="ghost" onClick={() => void cancel(llmItem)}>
                    Cancelar
                  </Button>
                ) : null}
              </div>
              {llmItem.status === "succeeded" && llmResult ? (
                <div className="stack-sm">
                  {llmItem.result?.question && <strong>{llmItem.result.question}</strong>}
                  {llmResult.title ? <strong>{llmResult.title}</strong> : null}
                  {llmResult.overview && (llmItem.profile !== "chat" || !llmResult.topics?.length) ? <p className="no-margin">{llmResult.overview}</p> : null}
                  {llmResult.topics?.map((topic, index) => (
                    <div key={index}><strong>{topic.title}</strong>
                      <p className="no-margin">{topic.summary} <span className="mono small">[{topic.segment_ids.join(", ")}]</span></p>
                    </div>
                  ))}
                  {llmResult.open_questions?.map((q, index) => (
                    <p key={index} className="no-margin">{q.text} <span className="mono small">[{q.segment_ids.join(", ")}]</span></p>
                  ))}
                  {llmResult.decisions && llmResult.decisions.length > 0 ? (
                    <div>
                      <div className="small muted">Decisiones</div>
                      <ul className="stack-sm small" style={{ paddingLeft: "1.1rem" }}>
                        {llmResult.decisions.map((decision, index) => (
                          <li key={index}>
                            {decision.text}{" "}
                            <span className="mono small">[{decision.segment_ids.join(", ")}]</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                  {llmResult.action_items && llmResult.action_items.length > 0 ? (
                    <div>
                      <div className="small muted">Tareas</div>
                      <ul className="stack-sm small" style={{ paddingLeft: "1.1rem" }}>
                        {llmResult.action_items.map((action, index) => (
                          <li key={index}>
                            {action.task} — {action.owner ?? "sin responsable declarado"};{" "}
                            {action.due_date ?? "sin fecha declarada"}{" "}
                            <span className="mono small">[{action.segment_ids.join(", ")}]</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  ) : null}
                  {llmWarnings.length > 0 ? (
                    <p className="small muted no-margin">{llmWarnings.join(", ")}</p>
                  ) : null}
                </div>
              ) : llmItem.status === "failed" ? (
                <p className="small muted no-margin">
                  {llmItem.error_message ?? llmItem.error_code ?? "El análisis falló."}
                </p>
              ) : ACTIVE.has(llmItem.status) ? (
                <Spinner label="Analizando transcripción" />
              ) : null}
            </div>
          ) : null}
        </div>
        {error ? (
          <div style={{ marginTop: "0.6rem" }}>
            <ErrorBanner error={error} title={errorMessage(error)} />
          </div>
        ) : null}
      </Card>
    </div>
  );
}
