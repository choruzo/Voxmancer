import { useState, type FormEvent } from "react";

import { Button, Card, Field, PageHeader, TextInput } from "../components/ui";
import { useAuth, useBackend, useConnection, useTheme } from "../app/context";
import { formatBytes, formatDuration } from "../lib/format";

export function SettingsPage() {
  const { baseUrl, setBaseUrl } = useConnection();
  const { apiKey, setApiKey, clearApiKey } = useAuth();
  const { system, refresh, error } = useBackend();
  const { theme, setTheme } = useTheme();
  const [backend, setBackend] = useState(baseUrl);
  const [key, setKey] = useState("");
  const [saved, setSaved] = useState(false);

  const saveBackend = (event: FormEvent) => {
    event.preventDefault();
    setBaseUrl(backend);
    setSaved(true);
    window.setTimeout(() => setSaved(false), 2500);
    void refresh();
  };

  const saveKey = (event: FormEvent) => {
    event.preventDefault();
    setApiKey(key);
    setKey("");
    void refresh();
  };

  return (
    <>
      <PageHeader
        title="Ajustes"
        subtitle="Conexión, autenticación, tema y límites reales del backend. Nada de esta página sale de tu instalación."
      />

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
              ? "El backend exige una clave API."
              : "El backend no exige clave en loopback; puedes añadir una si lo expones en red."
          }
        >
          <div className="stack">
            <dl className="kv">
              <dt>Estado</dt>
              <dd>{apiKey ? "Clave configurada en esta pestaña" : "Sin clave"}</dd>
              <dt>Persistencia</dt>
              <dd>sessionStorage: se borra al cerrar la pestaña.</dd>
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
              <div className="row">
                <Button type="submit" disabled={!key.trim()}>
                  Guardar clave
                </Button>
                {apiKey ? (
                  <Button variant="ghost" onClick={clearApiKey}>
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

      <p className="small muted" style={{ marginTop: "1rem" }}>
        Documentación del contrato:{" "}
        <a href="/docs" target="_blank" rel="noreferrer">
          /docs
        </a>
        . Las claves se gestionan con la CLI o la API de administración; esta interfaz no
        incluye todavía un gestor de claves.
      </p>
    </>
  );
}
