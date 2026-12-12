import { useState, type FormEvent } from "react";
import { NavLink, Outlet } from "react-router-dom";

import { Button, Card, Field, TextInput } from "../components/ui";
import {
  DashboardIcon,
  ListIcon,
  LiveIcon,
  MoonIcon,
  PlusIcon,
  SearchIcon,
  SettingsIcon,
  SunIcon,
  WaveIcon,
} from "../components/icons";
import { useAuth, useBackend, useConnection, useTheme, type BackendStatus } from "./context";

const NAV = [
  { to: "/", label: "Panel", icon: DashboardIcon, end: true },
  { to: "/new", label: "Nueva transcripción", icon: PlusIcon },
  { to: "/live", label: "Voxmancer Live", icon: LiveIcon },
  { to: "/jobs", label: "Trabajos", icon: ListIcon },
  { to: "/search", label: "Buscar", icon: SearchIcon },
  { to: "/settings", label: "Ajustes", icon: SettingsIcon },
];

const STATUS_TEXT: Record<BackendStatus, string> = {
  checking: "Comprobando",
  online: "Servicio disponible",
  degraded: "Servicio degradado",
  offline: "Sin conexión",
  auth: "Clave requerida",
};

function StatusPill() {
  const { status } = useBackend();
  const dot =
    status === "online"
      ? "ok"
      : status === "checking"
        ? "pending"
        : status === "degraded"
          ? "pending"
          : "bad";
  return (
    <span className="row small" aria-live="polite" title={STATUS_TEXT[status]}>
      <span className={`status-dot ${dot}`} aria-hidden="true" />
      <span className="muted">{STATUS_TEXT[status]}</span>
    </span>
  );
}

function ThemeToggle() {
  const { theme, toggle } = useTheme();
  return (
    <Button
      variant="ghost"
      size="sm"
      onClick={toggle}
      aria-label={theme === "dark" ? "Activar tema claro" : "Activar tema oscuro"}
      title={theme === "dark" ? "Tema claro" : "Tema oscuro"}
    >
      {theme === "dark" ? <SunIcon /> : <MoonIcon />}
    </Button>
  );
}

function KeyGate() {
  const { setApiKey } = useAuth();
  const { baseUrl, setBaseUrl } = useConnection();
  const { status } = useBackend();
  const [value, setValue] = useState("");
  const [backend, setBackend] = useState(baseUrl);
  const [attempted, setAttempted] = useState(false);
  const [remember, setRemember] = useState(false);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    setAttempted(true);
    setBaseUrl(backend);
    setApiKey(value, remember);
    // The API provider recreates the client with the new key; its effect
    // performs the revalidation. Calling refresh() here would use the stale,
    // key-less client and its 401 would clear the key we just stored.
  };

  return (
    <div className="app-shell" style={{ gridTemplateColumns: "1fr" }}>
      <main className="main" id="main">
        <div className="main-inner" style={{ maxWidth: 520, marginTop: "8vh" }}>
          <div className="row" style={{ marginBottom: "1.25rem" }}>
            <span className="brand-mark" aria-hidden="true">
              V
            </span>
            <div>
              <div className="brand-name">Voxmancer</div>
              <div className="brand-tag">Summon words from sound.</div>
            </div>
          </div>
          <Card
            title="Conectar con el backend"
            hint="Este servidor exige una clave API. Por defecto la clave vive solo en memoria."
          >
            <form className="stack" onSubmit={submit}>
              <Field
                label="Clave API"
                htmlFor="api-key"
                hint="Se envía como Bearer en cada petición y no se incluye en el bundle."
              >
                <TextInput
                  id="api-key"
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  value={value}
                  onChange={(event) => setValue(event.target.value)}
                  required
                  autoFocus
                />
              </Field>
              <label className="checkbox">
                <input
                  type="checkbox"
                  checked={remember}
                  onChange={(event) => setRemember(event.target.checked)}
                />
                Recordar en esta pestaña (sessionStorage, se borra al cerrarla)
              </label>
              <Field
                label="Backend"
                htmlFor="backend-url"
                hint="Vacío para el mismo origen. En desarrollo, el proxy de Vite apunta a 127.0.0.1:8080."
              >
                <TextInput
                  id="backend-url"
                  type="url"
                  inputMode="url"
                  placeholder="https://voxmancer.local"
                  value={backend}
                  onChange={(event) => setBackend(event.target.value)}
                />
              </Field>
              {attempted && status === "auth" ? (
                <div className="banner banner-error" role="alert">
                  <div>
                    <div className="banner-title">Clave no válida</div>
                    <div className="small">
                      Comprueba la clave y que el backend esté accesible desde este navegador.
                    </div>
                  </div>
                </div>
              ) : null}
              <Button type="submit" variant="primary">
                Conectar
              </Button>
            </form>
          </Card>
        </div>
      </main>
    </div>
  );
}

export function AppShell() {
  const { needsKey } = useAuth();
  const { system, status } = useBackend();

  if (needsKey) return <KeyGate />;

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main">
        Saltar al contenido
      </a>
      <aside className="sidebar">
        <NavLink to="/" className="brand">
          <span className="brand-mark" aria-hidden="true">
            V
          </span>
          <span>
            <span className="brand-name">Voxmancer</span>
            <span className="brand-tag">Summon words from sound.</span>
          </span>
        </NavLink>
        <nav className="nav" aria-label="Navegación principal">
          {NAV.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) => `nav-link${isActive ? " is-active" : ""}`}
              >
                <Icon className="nav-icon" />
                {item.label}
              </NavLink>
            );
          })}
        </nav>
        <div className="sidebar-footer">
          <StatusPill />
          <span className="mono small">v{system?.version ?? "—"}</span>
          <div className="row">
            <ThemeToggle />
            <span className="small">{system?.host ?? "backend local"}</span>
          </div>
        </div>
      </aside>
      <main className="main" id="main">
        <div className="main-inner">
          <div className="topbar">
            <span className="row small muted">
              <WaveIcon className="nav-icon" />
              {system?.engines?.length
                ? `${system.engines.length} motor${system.engines.length === 1 ? "" : "es"}`
                : "Sin motores declarados"}
            </span>
            <div className="row">
              <StatusPill />
              <ThemeToggle />
            </div>
          </div>
          {status === "offline" ? (
            <div className="banner banner-warning" role="status" style={{ marginBottom: "1rem" }}>
              <div>
                <div className="banner-title">Backend no disponible</div>
                <div className="small">
                  Revisa que el servicio esté arrancado y la URL de conexión en Ajustes.
                </div>
              </div>
            </div>
          ) : null}
          <Outlet />
        </div>
      </main>
    </div>
  );
}
