import { useState } from "react";
import type { LlmInfo, ProviderDraft, ProviderId, ProviderInfo } from "../api/client";
import { useApi, useBackend } from "../app/context";
import { Button, Card, ConfirmDialog, ErrorBanner, Field, TextInput } from "./ui";

export const providerNames = {
  nan: "NaN · Helmcode", ollama: "Ollama", lmstudio: "LM Studio",
  openai: "OpenAI", custom: "Personalizado", environment: "Servidor",
};
const presets: Record<ProviderId, string> = {
  nan: "https://api.nan.builders/v1", openai: "https://api.openai.com/v1",
  ollama: "http://127.0.0.1:11434/v1", lmstudio: "http://127.0.0.1:1234/v1", custom: "",
};

export function ProviderCard({ info }: { info: LlmInfo }) {
  const api = useApi();
  const { refresh } = useBackend();
  const [message, setMessage] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [id, setId] = useState<ProviderId>("nan");
  const saved = info.providers?.find((p) => p.id === id);
  return (
    <Card title="Proveedores de IA" hint="La configuración se aplica a todos los usuarios. Guardar no envía transcripciones.">
      <div className="stack">
        {info.providers && info.providers.length > 0 && (
          <Field label="Proveedor predeterminado" htmlFor="ai-default">
            <select id="ai-default" className="select" value={info.default}
              onChange={async (event) => {
                setError(null);
                setMessage("");
                try {
                  await api.defaultProvider(event.target.value as ProviderInfo["id"]);
                  await refresh();
                  setMessage("Proveedor predeterminado actualizado.");
                } catch (reason) { setError(reason); }
              }}>
              {info.providers.map((p) => <option value={p.id} key={p.id}>
                {providerNames[p.id]} · {p.model}{p.enabled ? "" : " · Desactivado"}
              </option>)}
            </select>
          </Field>
        )}
        {error ? <ErrorBanner error={error} /> : null}
        <ProviderForm key={id + (saved?.revision ?? "")} id={id} info={info}
          select={(next) => { setMessage(""); setId(next); }} notify={setMessage} />
        {message && <p role="status" className="small no-margin">{message}</p>}
      </div>
    </Card>
  );
}

function ProviderForm({ id, info, select, notify }: {
  notify: (message: string) => void;
  id: ProviderId; info: LlmInfo; select: (id: ProviderId) => void;
}) {
  const api = useApi();
  const { refresh } = useBackend();
  const saved = info.providers?.find((p) => p.id === id);
  const [url, setUrl] = useState(saved?.base_url ?? presets[id]);
  const [model, setModel] = useState(saved?.model ?? (id === "nan" ? "deepseek-v4-flash" : ""));
  const [key, setKey] = useState("");
  const [models, setModels] = useState<string[] | null>(null);
  const [primary, setPrimary] = useState(false);
  const [busy, setBusy] = useState(false);
  const [remove, setRemove] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const fromEnv = id === "nan" && info.nan_key_available && (!saved?.has_key || saved.uses_environment_key);
  const needsKey = !fromEnv && (id === "nan" || id === "openai") && !saved?.has_key;
  const remoteBlocked = !info.allow_remote && (id === "nan" || id === "openai");

  async function run(action: "save" | "test" | "remove") {
    setBusy(true);
    notify("");
    setError(null);
    const draft: ProviderDraft = { provider: id, base_url: url, model, api_key: key || null, make_default: !info.available || primary };
    try {
      if (action === "test") {
        setModels(null);
        setModels(await api.discoverModels(draft));
      } else {
        if (action === "remove") await api.removeProvider(id);
        else await api.saveProvider(draft);
        setKey("");
        await refresh();
        notify(action === "remove" ? "Proveedor eliminado." : "Proveedor guardado.");
      }
    } catch (reason) { setError(reason); }
    finally { setBusy(false); setRemove(false); }
  }

  return (
    <form className="stack" onSubmit={(e) => { e.preventDefault(); void run("save"); }}>
      <div className="grid-2">
        <Field label="Proveedor" htmlFor="ai-provider">
          <select className="select" id="ai-provider" value={id} disabled={busy}
            onChange={(e) => select(e.target.value as ProviderId)}>
            {(Object.keys(presets) as ProviderId[]).map((value) =>
              <option key={value} value={value}>{providerNames[value]}</option>)}
          </select>
        </Field>
        <Field label="URL base" htmlFor="ai-url" hint="Desde Docker, usa Personalizado para acceder al host.">
          <TextInput id="ai-url" type="url" required value={url} readOnly={id !== "custom"} disabled={busy}
            placeholder="https://…/v1" onChange={(e) => { setUrl(e.target.value); setKey(""); setModels(null); }} />
        </Field>
        <Field label="Clave del proveedor" htmlFor="ai-secret" hint={fromEnv && !key ? "Se usará la clave de entorno sin copiarla al disco." : "Se guarda en el servidor en un fichero privado."}>
          <TextInput id="ai-secret" type="password" autoComplete="new-password" value={key}
            disabled={busy} required={needsKey} maxLength={4096}
            placeholder={fromEnv ? "Detectada en el servidor" : saved?.has_key && (!saved.base_url || saved.base_url === url) ? "Guardada · escribe para reemplazar" : needsKey ? "Obligatoria" : "Opcional"}
            onChange={(e) => { setKey(e.target.value); setModels(null); }} />
        </Field>
        <Field label="Modelo" htmlFor="ai-model" hint="Escribe el identificador o elige uno tras probar la conexión.">
          <TextInput id="ai-model" required disabled={busy} value={model} maxLength={200}
            list="ai-models" onChange={(e) => setModel(e.target.value)} />
          <datalist id="ai-models">{models?.map((m) => <option value={m} key={m} />)}</datalist>
        </Field>
      </div>
      {models !== null && <div role="status" className="small">
        Conexión correcta · {models.length} modelos disponibles
        {models.length > 0 && <select className="select" aria-label="Modelos disponibles" value={models.includes(model) ? model : ""}
          onChange={(e) => setModel(e.target.value)}>
          <option value="" disabled>Elige un modelo</option>
          {models.map((m) => <option key={m}>{m}</option>)}
        </select>}
      </div>}
      {info.available && info.default !== id && <label className="small"><input type="checkbox" checked={primary} disabled={busy}
        onChange={(e) => setPrimary(e.target.checked)} /> Usar por defecto al guardar</label>}
      {!info.allow_remote && <p className="small muted no-margin">
        Solo se permiten conexiones locales. Para usar otros destinos, activa VOXMANCER_LLM_ALLOW_REMOTE=true en el servidor y reinicia.
      </p>}
      <div className="row">
        <Button type="button" disabled={busy || remoteBlocked || !url || (needsKey && !key.trim())}
          onClick={() => void run("test")}>Probar conexión y listar modelos</Button>
        <Button type="submit" variant="primary" disabled={busy || !model.trim()}>Guardar proveedor</Button>
        {saved && <Button type="button" variant="ghost" disabled={busy} onClick={() => setRemove(true)}>Eliminar proveedor</Button>}
      </div>
      <p className="small muted no-margin">La prueba consulta el catálogo con tu clave. No envía grabaciones ni genera respuestas.</p>
      {error ? <ErrorBanner error={error} /> : null}
      <ConfirmDialog open={remove} danger title="Eliminar proveedor" description="Se eliminarán la configuración y la clave guardada. Los análisis en cola para este proveedor fallarán."
        confirmLabel="Eliminar" busy={busy} onConfirm={() => void run("remove")} onCancel={() => setRemove(false)} />
    </form>
  );
}
