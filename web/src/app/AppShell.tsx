import { Fragment, useEffect, useState, type FormEvent } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";

import { Button, Card, Field, TextInput } from "../components/ui";
import {
  CloseIcon,
  DashboardIcon,
  MenuIcon,
  ListIcon,
  MoonIcon,
  PlusIcon,
  SettingsIcon,
  SunIcon,
} from "../components/icons";
import { useAuth, useBackend, useConnection, useTheme, type BackendStatus } from "./context";

const NAV_GROUPS = [
  { label: "Trabajo", items: [{ to: "/jobs", label: "Trabajos", icon: ListIcon, end: false }] },
  {
    label: "Sistema",
    items: [
      { to: "/", label: "Panel", icon: DashboardIcon, end: true },
      { to: "/settings", label: "Ajustes", icon: SettingsIcon, end: false },
    ],
  },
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

function ThemeToggle({ withLabel = false }: { withLabel?: boolean }) {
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
      {withLabel ? (theme === "dark" ? "Tema claro" : "Tema oscuro") : null}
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
    <div className="app-shell" style={{ gridTemplateColumns: "1fr", background: "var(--bg)" }}>
      <main className="main" id="main">
        <div className="main-inner" style={{ maxWidth: 520, marginTop: "8vh" }}>
          <div className="row" style={{ marginBottom: "1.25rem" }}>
              <span className="brand-mark" aria-hidden="true" />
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
  const { pathname } = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);

  // Close the mobile menu after navigating and on Escape.
  useEffect(() => {
    setMenuOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!menuOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [menuOpen]);

  if (needsKey) return <KeyGate />;

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main">
        Saltar al contenido
      </a>
      <aside className={menuOpen ? "sidebar is-open" : "sidebar"}>
        <div className="sidebar-head">
          <NavLink to="/" className="brand">
            <span className="brand-mark" aria-hidden="true" />
            <span className="brand-name">Voxmancer</span>
          </NavLink>
          <button
            type="button"
            className="btn btn-sm menu-toggle"
            aria-expanded={menuOpen}
            aria-controls="main-menu"
            onClick={() => setMenuOpen((open) => !open)}
          >
            <span className={`status-dot ${status === "online" ? "ok" : status === "offline" || status === "auth" ? "bad" : "pending"}`} aria-hidden="true" />
            {menuOpen ? <CloseIcon className="nav-icon" /> : <MenuIcon className="nav-icon" />}
            {menuOpen ? "Cerrar" : "Menú"}
          </button>
        </div>
        <nav className="nav" id="main-menu" aria-label="Navegación principal">
          <NavLink to="/new" className="nav-primary">
            <PlusIcon className="nav-icon" />
            Nueva transcripción
          </NavLink>
          {NAV_GROUPS.map((group) => (
            <Fragment key={group.label}>
              <span className="nav-group">{group.label}</span>
              {group.items.map((item) => {
                const Icon = item.icon;
                return (
                  <NavLink key={item.to} to={item.to} end={item.end} className="nav-link">
                    <Icon className="nav-icon" />
                    {item.label}
                  </NavLink>
                );
              })}
            </Fragment>
          ))}
        </nav>
        <div className="sidebar-footer">
          <StatusPill />
          <span className="mono">
            v{system?.version ?? "—"} · {system?.host ?? "backend local"}
          </span>
          <div>
            <ThemeToggle withLabel />
          </div>
        </div>
      </aside>
      <main className="main" id="main">
        <div className="main-inner">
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
