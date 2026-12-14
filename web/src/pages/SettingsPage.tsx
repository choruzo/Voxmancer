import { ProviderCard } from "../components/ProviderCard";
import { useCallback, useEffect, useState, type FormEvent } from "react";

import {
  Button,
  Card,
  ConfirmDialog,
  ErrorBanner,
  Field,
  PageHeader,
  TextInput,
} from "../components/ui";
import { CopyIcon } from "../components/icons";
import { useApi, useAuth, useBackend, useConnection, useTheme } from "../app/context";
import type { KeyCreated, KeyInfo, ResidentSettings } from "../api/client";
import { formatBytes, formatDuration, formatRelative } from "../lib/format";

function ResidentCard({ settings: snapshot }: { settings: ResidentSettings }) {
  const api = useApi();
  const { refresh } = useBackend();
  const [settings, setSettings] = useState(snapshot);
  useEffect(() => setSettings(snapshot), [snapshot]);
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const value = draft ?? String(settings.idle_timeout_s);
  const seconds = Number(value);
  const valid = Number.isInteger(seconds) && seconds >= 1 && seconds <= 86400;

  const save = async (timeout: number | null) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    setSaved(null);
    try {
      const updated = await api.setResidentTimeout(timeout);
      setSettings(updated);
      setDraft(null);
      setSaved(`Tiempo de inactividad guardado en el servidor (${updated.idle_timeout_s} s).`);
      await refresh();
    } catch (reason) {
      setError(reason);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card
      title="Modelo en memoria"
      hint="Cada copia se descarga de la RAM tras el tiempo indicado sin transcribir. La siguiente petición la vuelve a cargar."
      actions={
        <span className="badge badge-active">
          Copias en memoria · {settings.loaded_workers} de {settings.max_workers}
        </span>
      }
    >
      <form className="stack" onSubmit={(event) => {
        event.preventDefault();
        if (settings.editable && valid && seconds !== settings.idle_timeout_s) void save(seconds);
      }}>
        <div className="grid-2">
          <Field
            label="Tiempo de inactividad en segundos"
            htmlFor="resident-idle"
            hint="Entre 1 segundo y 24 horas. Se aplica a todos los usuarios sin reiniciar."
            error={valid ? null : "Introduce un número entero entre 1 y 86400."}
          >
            <TextInput id="resident-idle" type="number" min={1} max={86400} step={1} required
              value={value} disabled={busy || !settings.editable} aria-invalid={!valid}
              onChange={(event) => {
                setDraft(event.target.value);
                setSaved(null);
                setError(null);
              }}
            />
          </Field>
          <dl className="kv">
            <dt>Tiempo aplicado</dt>
            <dd>{formatDuration(settings.idle_timeout_s)}
              {settings.idle_timeout_s >= 3600 && settings.idle_timeout_s % 60 !== 0
                ? ` ${settings.idle_timeout_s % 60} s` : ""}
            </dd>
            <dt>Origen</dt>
            <dd>{settings.overridden ? "Ajustes web" : "Configuración del servidor"}</dd>
          </dl>
        </div>
        {settings.editable ? (
          <div className="row">
            <Button type="submit" variant="primary" loading={busy}
              disabled={!valid || seconds === settings.idle_timeout_s}>
              Guardar tiempo
            </Button>
            {settings.overridden ? (
              <Button variant="ghost" disabled={busy} onClick={() => void save(null)}>
                Restaurar valor del servidor ({settings.default_idle_timeout_s} s)
              </Button>
            ) : null}
          </div>
        ) : <p className="small muted">Solo un administrador puede cambiar este ajuste.</p>}
        {saved ? <p className="small" role="status">{saved}</p> : null}
        {error ? <ErrorBanner error={error} title="No se pudo guardar el tiempo de inactividad" /> : null}
      </form>
    </Card>
  );
}

export function SettingsPage() {
  const api = useApi();
  const { baseUrl, setBaseUrl } = useConnection();
  const { apiKey, setApiKey, clearApiKey } = useAuth();
  const { system, error } = useBackend();
  const { theme, setTheme } = useTheme();
  const [backend, setBackend] = useState(baseUrl);
  const [key, setKey] = useState("");
  const [remember, setRemember] = useState(() => {
    try {
      return sessionStorage.getItem("voxmancer.rememberKey") === "1";
    } catch {
      return false;
    }
  });
  const [saved, setSaved] = useState(false);
  const [keys, setKeys] = useState<KeyInfo[]>([]);
  const [keysError, setKeysError] = useState<unknown>(null);
  const [keyName, setKeyName] = useState("");
  const [scopes, setScopes] = useState<string[]>(["read", "write"]);
  const [created, setCreated] = useState<KeyCreated | null>(null);
  const [pending, setPending] = useState<{ type: "revoke" | "rotate"; key: KeyInfo } | null>(
    null,
  );
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);

  const loadKeys = useCallback(async () => {
    try {
      setKeysError(null);
      setKeys(await api.listKeys());
    } catch (loadError) {
      setKeysError(loadError);
    }
  }, [api]);

  useEffect(() => {
    void loadKeys();
  }, [loadKeys]);

  const toggleScope = (scope: string) => {
    setScopes((current) =>
      current.includes(scope) ? current.filter((item) => item !== scope) : [...current, scope],
    );
  };

  const createKey = async (event: FormEvent) => {
    event.preventDefault();
    if (!keyName.trim() || scopes.length === 0) return;
    setBusy(true);
    setKeysError(null);
    try {
      const response = await api.createKey(keyName.trim(), scopes);
      setCreated(response);
      setKeyName("");
      await loadKeys();
    } catch (createError) {
      setKeysError(createError);
    } finally {
      setBusy(false);
    }
  };

  const performPending = async () => {
    if (!pending) return;
    setBusy(true);
    setKeysError(null);
    try {
      if (pending.type === "revoke") {
        await api.revokeKey(pending.key.id);
      } else {
        setCreated(await api.rotateKey(pending.key.id));
      }
      setPending(null);
      await loadKeys();
    } catch (actionError) {
      setKeysError(actionError);
    } finally {
      setBusy(false);
    }
  };

  const copyCreated = async () => {
    if (!created) return;
    await navigator.clipboard.writeText(created.key);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  };

  const saveBackend = (event: FormEvent) => {
    event.preventDefault();
    setBaseUrl(backend);
    setSaved(true);
    window.setTimeout(() => setSaved(false), 2500);
  };

  const saveKey = (event: FormEvent) => {
    event.preventDefault();
    setApiKey(key, remember);
    setKey("");
  };

  return (
    <>
      <PageHeader
        title="Ajustes"
        subtitle="Conexión, autenticación, tema y límites reales del backend. La prueba de IA contacta con el proveedor elegido."
      />

      {system?.llm?.editable && (
        <div style={{ marginBottom: "1rem" }}>
          <ProviderCard key={baseUrl} info={system.llm} />
        </div>
      )}
      {system?.resident ? (
        <div style={{ marginBottom: "1rem" }}>
          <ResidentCard key={`${baseUrl}:${String(system.resident.editable)}`} settings={system.resident} />
        </div>
      ) : null}

      <div className="grid-2">
        <Card
          title="Conexión"
          hint="Vacío usa el mismo origen. En desarrollo, Vite hace proxy a 127.0.0.1:8080."
        >
          <form className="stack" onSubmit={saveBackend}>
            <Field
              label="URL del backend"
              htmlFor="backend"
              hint="Debe incluir el esquema (http:// o https://) si es otra máquina."
            >
              <TextInput
                id="backend"
                type="url"
                inputMode="url"
                placeholder="Mismo origen"
                value={backend}
                onChange={(event) => setBackend(event.target.value)}
              />
            </Field>
            <div className="row">
              <Button type="submit" variant="primary">
                Guardar conexión
              </Button>
              {saved ? (
                <span className="small muted" role="status">
                  Guardado. Comprobando de nuevo.
                </span>
              ) : null}
            </div>
          </form>
        </Card>

        <Card
          title="Autenticación"
          hint={
            system?.auth_required
              ? "El backend exige una clave API; por defecto se mantiene solo en memoria."
              : "El backend no exige clave en loopback; puedes añadir una si lo expones en red."
          }
        >
          <div className="stack">
            <dl className="kv">
              <dt>Estado</dt>
              <dd>{apiKey ? "Clave configurada en esta pestaña" : "Sin clave"}</dd>
              <dt>Persistencia</dt>
              <dd>
                {remember
                  ? "sessionStorage: se borra al cerrar la pestaña."
                  : "Solo en memoria: se pierde al recargar."}
              </dd>
            </dl>
            <form className="stack" onSubmit={saveKey}>
              <Field
                label="Nueva clave API"
                htmlFor="settings-key"
                hint="Se muestra una sola vez al crearla con `voxmancer keys create`."
              >
                <TextInput
                  id="settings-key"
                  type="password"
                  autoComplete="off"
                  value={key}
                  onChange={(event) => setKey(event.target.value)}
                  placeholder="vox_..."
                />
              </Field>
              <label className="checkbox">
                <input
                  type="checkbox"
                  checked={remember}
                  onChange={(event) => setRemember(event.target.checked)}
                />
                Recordar en esta pestaña (sessionStorage)
              </label>
              <div className="row">
                <Button type="submit" disabled={!key.trim()}>
                  Guardar clave
                </Button>
                {apiKey ? (
                  <Button
                    variant="ghost"
                    onClick={() => {
                      clearApiKey();
                      setRemember(false);
                    }}
                  >
                    Olvidar clave
                  </Button>
                ) : null}
              </div>
            </form>
            {error ? (
              <p className="small muted" role="status">
                No se pudo leer el estado del backend. Revisa la conexión.
              </p>
            ) : null}
          </div>
        </Card>

        <Card
          title="Claves API"
          hint="Requiere scope admin. La clave completa se muestra una sola vez."
        >
          <div className="stack">
            {keysError ? (
              <ErrorBanner
                error={keysError}
                title="No se pudieron gestionar las claves"
                onRetry={() => void loadKeys()}
              />
            ) : null}
            {created ? (
              <div className="banner banner-success" role="status">
                <div className="grow">
                  <div className="banner-title">Clave creada; guárdala ahora</div>
                  <div className="mono small" style={{ overflowWrap: "anywhere" }}>
                    {created.key}
                  </div>
                  <div className="small muted">
                    No se volverá a mostrar. Scopes: {created.scopes.join(", ")}.
                  </div>
                </div>
                <div className="stack-sm">
                  <Button size="sm" onClick={() => void copyCreated()}>
                    <CopyIcon /> {copied ? "Copiada" : "Copiar"}
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => setCreated(null)}>
                    Ocultar
                  </Button>
                </div>
              </div>
            ) : null}
            <form className="stack" onSubmit={(event) => void createKey(event)}>
              <Field label="Nombre" htmlFor="key-name">
                <TextInput
                  id="key-name"
                  value={keyName}
                  onChange={(event) => setKeyName(event.target.value)}
                  placeholder="integracion-litellm"
                />
              </Field>
              <fieldset className="field" style={{ border: 0, padding: 0, margin: 0 }}>
                <legend className="field-label">Permisos</legend>
                <div className="row">
                  {["read", "write", "admin"].map((scope) => (
                    <label className="checkbox" key={scope}>
                      <input
                        type="checkbox"
                        checked={scopes.includes(scope)}
                        onChange={() => toggleScope(scope)}
                      />
                      {scope}
                    </label>
                  ))}
                </div>
              </fieldset>
              <Button
                type="submit"
                variant="primary"
                disabled={!keyName.trim() || scopes.length === 0}
                loading={busy}
              >
                Crear clave
              </Button>
            </form>

            {keys.length ? (
              <div className="table-wrap">
                <table className="table-compact">
                  <thead>
                    <tr>
                      <th>Nombre</th>
                      <th>Scopes</th>
                      <th>Estado</th>
                      <th>Acciones</th>
                    </tr>
                  </thead>
                  <tbody>
                    {keys.map((item) => (
                      <tr key={item.id}>
                        <td>
                          <div>{item.name}</div>
                          <div className="small muted">
                            Creada {formatRelative(item.created_at)} · uso{" "}
                            {formatRelative(item.last_used_at)}
                          </div>
                        </td>
                        <td className="mono small">{item.scopes.join(", ")}</td>
                        <td>
                          {item.revoked_at ? (
                            <span className="badge badge-cancelled">Revocada</span>
                          ) : (
                            <span className="badge badge-completed">Activa</span>
                          )}
                        </td>
                        <td>
                          <div className="row">
                            <Button
                              size="sm"
                              disabled={Boolean(item.revoked_at)}
                              onClick={() => setPending({ type: "rotate", key: item })}
                            >
                              Rotar
                            </Button>
                            <Button
                              size="sm"
                              variant="danger"
                              disabled={Boolean(item.revoked_at)}
                              onClick={() => setPending({ type: "revoke", key: item })}
                            >
                              Revocar
                            </Button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="small muted">No hay claves visibles. Crea una arriba.</p>
            )}
          </div>
        </Card>

        <Card title="Tema" hint="Oscuro por defecto; la preferencia se guarda solo en este navegador.">
          <div className="row" role="radiogroup" aria-label="Tema">
            <Button
              variant={theme === "dark" ? "primary" : "default"}
              role="radio"
              aria-checked={theme === "dark"}
              onClick={() => setTheme("dark")}
            >
              Oscuro
            </Button>
            <Button
              variant={theme === "light" ? "primary" : "default"}
              role="radio"
              aria-checked={theme === "light"}
              onClick={() => setTheme("light")}
            >
              Claro
            </Button>
          </div>
        </Card>

        <Card title="Servicio" hint="Datos declarados por el backend, sin estimaciones.">
          <dl className="kv">
            <dt>Versión</dt>
            <dd className="mono">{system?.version ?? "—"}</dd>
            <dt>Host</dt>
            <dd className="mono">{system?.host ?? "—"}</dd>
            <dt>Motores</dt>
            <dd>{system?.engines.join(", ") || "—"}</dd>
            <dt>Cola</dt>
            <dd>{system?.queue_depth ?? "—"}</dd>
            <dt>Auth</dt>
            <dd>{system ? (system.auth_required ? "Obligatoria" : "Loopback") : "—"}</dd>
          </dl>
        </Card>
      </div>

      <div className="grid-2" style={{ marginTop: "1rem" }}>
        <Card title="Límites" hint="Aplicados por la API en cada petición.">
          <dl className="kv">
            <dt>Fichero</dt>
            <dd>{system ? formatBytes(system.limits.max_upload_bytes) : "—"}</dd>
            <dt>Cuerpo HTTP</dt>
            <dd>{system ? formatBytes(system.limits.max_body_bytes) : "—"}</dd>
            <dt>Duración</dt>
            <dd>{system ? formatDuration(system.limits.max_duration_s) : "—"}</dd>
            <dt>Cola</dt>
            <dd>{system ? `${system.limits.max_pending_jobs} trabajos` : "—"}</dd>
            <dt>Concurrencia</dt>
            <dd>{system ? `${system.limits.max_concurrent_jobs} global` : "—"}</dd>
            <dt>Timeout inferencia</dt>
            <dd>{system ? formatDuration(system.limits.inference_timeout_s) : "—"}</dd>
          </dl>
        </Card>
        <Card title="Retención" hint="Política configurada; los trabajos activos están exentos.">
          <dl className="kv">
            <dt>Audio</dt>
            <dd>{system ? formatDuration(system.retention.audio_s) : "—"}</dd>
            <dt>Transcripción</dt>
            <dd>{system ? formatDuration(system.retention.transcript_s) : "—"}</dd>
            <dt>Artefactos</dt>
            <dd>{system ? formatDuration(system.retention.artifact_s) : "—"}</dd>
            <dt>Barrido</dt>
            <dd>{system ? formatDuration(system.retention.sweep_s) : "—"}</dd>
          </dl>
        </Card>
      </div>

      <ConfirmDialog
        open={pending !== null}
        title={pending?.type === "rotate" ? "Rotar clave" : "Revocar clave"}
        description={
          pending?.type === "rotate"
            ? `Se revocará «${pending?.key.name}» y se creará una clave nueva. La anterior dejará de funcionar de inmediato.`
            : `La clave «${pending?.key.name}» dejará de funcionar de inmediato.`
        }
        confirmLabel={pending?.type === "rotate" ? "Rotar" : "Revocar"}
        danger={pending?.type === "revoke"}
        busy={busy}
        onConfirm={() => void performPending()}
        onCancel={() => setPending(null)}
      />

      <p className="small muted" style={{ marginTop: "1rem" }}>
        Documentación del contrato:{" "}
        <a href="/docs" target="_blank" rel="noreferrer">
          /docs
        </a>
        . Las claves se gestionan aquí o con la CLI; la clave completa se muestra una sola
        vez.
      </p>
    </>
  );
}
