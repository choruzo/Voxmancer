// @ts-check
/**
 * Voxmancer — asistente web temporal del instalador Docker.
 *
 * JS nativo sin dependencias ni build. Solo se guarda el token del asistente en
 * sessionStorage; la clave de administración vive únicamente en memoria.
 */

const TOKEN_STORAGE_KEY = "voxmancer.installer.token";
const POLL_INTERVAL_MS = 1000;
const POLL_MAX_BACKOFF_MS = 5000;

/** @typedef {"idle" | "running" | "error" | "done"} Phase */
/** @typedef {"check" | "engine" | "model" | "build" | "database" | "start" | "key"} Step */
/** @typedef {"q4_k" | "q8_0"} Model */
/** @typedef {"Windows" | "Linux"} Platform */

/**
 * @typedef {object} Status
 * @property {Phase} phase
 * @property {Step | ""} step
 * @property {number} progress
 * @property {string} error
 * @property {Platform} platform
 * @property {string} version
 * @property {number} port
 * @property {number} threads
 * @property {Model} model
 * @property {boolean} keyAvailable
 */

/**
 * @typedef {object} Settings
 * @property {number} port
 * @property {number} threads
 * @property {Model} model
 */

/** @typedef {"loading" | "auth" | "offline" | "config" | "confirm" | "progress" | "done" | "closed"} View */

/** @type {readonly Step[]} */
const STEPS = ["check", "engine", "model", "build", "database", "key", "start"];

/** @type {Record<Model, { label: string, size: string }>} */
const MODELS = {
  q4_k: { label: "Q4_K", size: "284 MB" },
  q8_0: { label: "Q8_0", size: "504 MB" },
};

/** @type {Record<Step, string>} */
const STEP_TITLES = {
  check: "Comprobar el sistema",
  engine: "Descargar el motor",
  model: "Descargar el modelo",
  build: "Construir la imagen Docker",
  database: "Preparar la base de datos",
  start: "Arrancar Voxmancer",
  key: "Crear la clave de administración",
};

/**
 * @param {Step} step
 * @param {Settings | null} settings
 * @returns {string}
 */
function stepDetail(step, settings) {
  switch (step) {
    case "check":
      return "Docker, Docker Compose, plataforma y puerto";
    case "engine":
      return "CrispASR 0.8.57 · 46 MB";
    case "model": {
      const model = settings ? MODELS[settings.model] : null;
      return model
        ? `Cohere Transcribe 2 Nano ${model.label} · ${model.size}`
        : "Cohere Transcribe 2 Nano";
    }
    case "build":
      return "Imagen local de Voxmancer";
    case "database":
      return "Base de datos local";
    case "start":
      return settings ? `Servicio en 127.0.0.1:${settings.port}` : "Servicio local";
    case "key":
      return "Clave con permisos de administración";
  }
}

// ---------------------------------------------------------------------------
// Errores

/**
 * @typedef {object} ErrorText
 * @property {string} title
 * @property {string} detail
 */

/**
 * @param {string} code
 * @param {{ platform: Platform | null, port: number | null }} context
 * @returns {ErrorText}
 */
function describeError(code, context) {
  const windows = context.platform === "Windows";
  switch (code) {
    case "docker_unavailable":
      return {
        title: "Docker no está disponible",
        detail: windows
          ? "Abre Docker Desktop, espera a que indique que está en ejecución y reintenta."
          : "Comprueba que el servicio de Docker está en marcha y que tu usuario puede usarlo, y reintenta.",
      };
    case "compose_unavailable":
      return {
        title: "Falta Docker Compose",
        detail: windows
          ? "Actualiza Docker Desktop para disponer de «docker compose» y reintenta."
          : "Instala el complemento Docker Compose 2.24 o posterior («docker compose») y reintenta.",
      };
    case "unsupported_platform":
      return {
        title: "Plataforma no compatible",
        detail: windows
          ? "Voxmancer necesita una CPU con AVX2 y contenedores Linux amd64. Activa los contenedores Linux en Docker Desktop."
          : "Voxmancer necesita una CPU con AVX2 y Docker con contenedores Linux amd64.",
      };
    case "port_busy":
      return {
        title: "El puerto está ocupado",
        detail:
          context.port !== null
            ? `Otro programa usa el puerto ${context.port}. Elige otro puerto en los ajustes.`
            : "Otro programa usa ese puerto. Elige otro puerto en los ajustes.",
      };
    case "download_failed":
      return {
        title: "Falló una descarga",
        detail: "Comprueba la conexión a Internet y reintenta.",
      };
    case "checksum_mismatch":
      return {
        title: "La descarga no supera la verificación",
        detail:
          "El fichero descargado no coincide con la suma de verificación esperada y se ha descartado. Si el problema persiste, detén la instalación.",
      };
    case "build_failed":
      return {
        title: "No se pudo construir la imagen Docker",
        detail: "Comprueba que Docker funciona y que hay espacio libre en disco, y reintenta.",
      };
    case "database_failed":
      return {
        title: "No se pudo preparar la base de datos",
        detail: "Comprueba el espacio libre en disco y los permisos, y reintenta.",
      };
    case "start_failed":
      return {
        title: "Voxmancer no pudo arrancar",
        detail: "El contenedor no llegó a estar disponible. Prueba con otro puerto si el problema persiste.",
      };
    case "key_failed":
      return {
        title: "No se pudo crear la clave",
        detail: "La instalación no terminó de crear la clave de administración. Reintenta.",
      };
    case "invalid_settings":
      return {
        title: "Ajustes no válidos",
        detail: "Revisa el puerto (1024–65535), los hilos (1–8) y el modelo.",
      };
    case "already_installed":
      return {
        title: "Voxmancer ya está instalado",
        detail: "Ya existe una instalación en este equipo. No se genera otra clave.",
      };
    case "install_busy":
      return {
        title: "Ya hay una instalación en curso",
        detail: "Espera a que termine. El progreso se muestra en esta página.",
      };
    case "io_error":
      return {
        title: "Error de lectura o escritura",
        detail: "Comprueba el espacio libre en disco y los permisos, y reintenta.",
      };
    case "unauthorized":
      return {
        title: "Sesión no válida",
        detail: "Abre de nuevo el enlace que muestra el instalador.",
      };
    case "key_unavailable":
      return {
        title: "La clave ya no está disponible",
        detail: "Se entregó antes o la instalación ya existía.",
      };
    case "network":
      return {
        title: "Sin conexión con el instalador",
        detail: "El instalador no responde. Comprueba que sigue abierto y reintenta.",
      };
    default:
      return {
        title: "Error inesperado",
        detail: "El instalador devolvió un error no reconocido. Reintenta.",
      };
  }
}

class ApiError extends Error {
  /**
   * @param {string} code
   * @param {number} httpStatus
   */
  constructor(code, httpStatus) {
    super(code);
    this.name = "ApiError";
    this.code = code;
    this.httpStatus = httpStatus;
  }
}

/**
 * @param {unknown} error
 * @returns {string}
 */
function errorCode(error) {
  return error instanceof ApiError ? error.code : "unknown";
}

// ---------------------------------------------------------------------------
// DOM

/**
 * @template {HTMLElement} T
 * @param {string} id
 * @param {new (...args: any[]) => T} type
 * @returns {T}
 */
function el(id, type) {
  const node = document.getElementById(id);
  if (!(node instanceof type)) throw new Error(`Missing element #${id}`);
  return node;
}

/**
 * @param {string} id
 * @returns {HTMLElement}
 */
function $(id) {
  return el(id, HTMLElement);
}

/**
 * @param {string} id
 * @returns {Element}
 */
function svgUse(id) {
  const node = document.getElementById(id);
  if (!node) throw new Error(`Missing element #${id}`);
  return node;
}

/**
 * @param {string} icon
 * @param {string} [className]
 * @returns {SVGSVGElement}
 */
function icon(icon, className = "icon") {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", className);
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", `#${icon}`);
  svg.append(use);
  return svg;
}

/** @type {Record<View, string>} */
const VIEW_IDS = {
  loading: "view-loading",
  auth: "view-auth",
  offline: "view-offline",
  config: "view-config",
  confirm: "view-confirm",
  progress: "view-progress",
  done: "view-done",
  closed: "view-closed",
};

/** @type {Record<View, "config" | "install" | "finish" | null>} */
const VIEW_STAGES = {
  loading: null,
  auth: null,
  offline: null,
  config: "config",
  confirm: "config",
  progress: "install",
  done: "finish",
  closed: null,
};

// ---------------------------------------------------------------------------
// Estado

/** @type {string} */
let token = "";
/** @type {View} */
let currentView = "loading";
/** @type {Status | null} */
let lastStatus = null;
/** @type {Settings | null} */
let settings = null;
/** @type {string | null} Clave solo en memoria; nunca se persiste. */
let adminKey = null;
let keyRequestInFlight = false;
let keySaved = false;
let closing = false;
let formPrefilled = false;
/** true entre un POST /api/install aceptado y el primer estado que no sea idle. */
let installStarted = false;
/** @type {number | null} */
let pollTimer = null;
let pollFailures = 0;
let lastAnnounced = "";

// ---------------------------------------------------------------------------
// Token

/** @returns {string} */
function readToken() {
  const fragment = window.location.hash.replace(/^#/, "");
  if (fragment !== "") {
    history.replaceState(null, "", window.location.pathname + window.location.search);
    if (/^[0-9a-f]+$/i.test(fragment)) {
      try {
        sessionStorage.setItem(TOKEN_STORAGE_KEY, fragment);
      } catch {
        // Sin sessionStorage el asistente funciona, pero no sobrevive a recargas.
      }
      return fragment;
    }
  }
  try {
    const stored = sessionStorage.getItem(TOKEN_STORAGE_KEY);
    if (stored && /^[0-9a-f]+$/i.test(stored)) return stored;
  } catch {
    // Ignorado: se trata como ausencia de token.
  }
  return "";
}

function forgetToken() {
  try {
    sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // Nada que limpiar.
  }
}

// ---------------------------------------------------------------------------
// API

/**
 * @param {"GET" | "POST"} method
 * @param {string} path
 * @param {Record<string, unknown>} [body]
 * @returns {Promise<unknown>}
 */
async function api(method, path, body) {
  /** @type {Record<string, string>} */
  const headers = {
    "X-Installer-Token": token,
    Accept: "application/json",
  };
  /** @type {RequestInit} */
  const init = { method, headers, cache: "no-store", credentials: "same-origin" };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  /** @type {Response} */
  let response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new ApiError("network", 0);
  }
  /** @type {unknown} */
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) {
    const code =
      isRecord(data) && typeof data.error === "string" && data.error !== ""
        ? data.error
        : response.status === 401 || response.status === 403
          ? "unauthorized"
          : "unknown";
    throw new ApiError(code, response.status);
  }
  return data;
}

/**
 * @param {unknown} value
 * @returns {value is Record<string, unknown>}
 */
function isRecord(value) {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * @param {unknown} value
 * @returns {value is Step}
 */
function isStep(value) {
  return typeof value === "string" && /** @type {readonly string[]} */ (STEPS).includes(value);
}

/**
 * @param {unknown} value
 * @returns {value is Model}
 */
function isModel(value) {
  return value === "q4_k" || value === "q8_0";
}

/**
 * @param {unknown} data
 * @returns {Status}
 */
function parseStatus(data) {
  if (!isRecord(data)) throw new ApiError("unknown", 200);
  const phase = data.phase;
  if (phase !== "idle" && phase !== "running" && phase !== "error" && phase !== "done") {
    throw new ApiError("unknown", 200);
  }
  const progress = typeof data.progress === "number" && Number.isFinite(data.progress) ? data.progress : 0;
  return {
    phase,
    step: isStep(data.step) ? data.step : "",
    progress: Math.min(100, Math.max(0, progress)),
    error: typeof data.error === "string" ? data.error : "",
    platform: data.platform === "Windows" ? "Windows" : "Linux",
    version: typeof data.version === "string" ? data.version : "",
    port: typeof data.port === "number" ? data.port : 0,
    threads: typeof data.threads === "number" ? data.threads : 0,
    model: isModel(data.model) ? data.model : "q4_k",
    keyAvailable: data.keyAvailable === true,
  };
}

/** @returns {Promise<Status>} */
async function fetchStatus() {
  return parseStatus(await api("GET", "/api/status"));
}

// ---------------------------------------------------------------------------
// Vistas

/**
 * @param {View} view
 * @param {{ focus?: boolean }} [options]
 */
function showView(view, options = {}) {
  const changed = view !== currentView;
  currentView = view;
  for (const [name, id] of Object.entries(VIEW_IDS)) {
    $(id).hidden = name !== view;
  }
  renderStages(VIEW_STAGES[view]);
  $("global-error").hidden = true;
  if (changed && options.focus !== false) {
    const heading = $(VIEW_IDS[view]).querySelector("h1");
    if (heading instanceof HTMLElement) {
      heading.setAttribute("tabindex", "-1");
      heading.focus();
    }
  }
}

/** @param {"config" | "install" | "finish" | null} stage */
function renderStages(stage) {
  const list = $("wizard-steps");
  list.hidden = stage === null;
  const order = ["config", "install", "finish"];
  const index = stage === null ? -1 : order.indexOf(stage);
  for (const item of list.querySelectorAll("li")) {
    const itemIndex = order.indexOf(item.dataset.stage ?? "");
    if (itemIndex === index) item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
    item.classList.toggle("is-complete", itemIndex < index);
  }
}

/**
 * @param {string} prefix
 * @param {string} code
 */
function showErrorBanner(prefix, code) {
  const text = describeError(code, errorContext());
  $(`${prefix}-title`).textContent = text.title;
  $(`${prefix}-detail`).textContent = text.detail;
  $(prefix).hidden = false;
}

/** @returns {{ platform: Platform | null, port: number | null }} */
function errorContext() {
  return {
    platform: lastStatus ? lastStatus.platform : null,
    port: settings ? settings.port : lastStatus && lastStatus.port > 0 ? lastStatus.port : null,
  };
}

/**
 * Atiende un error que invalida la sesión entera.
 * @param {unknown} error
 * @returns {boolean} true si se ha gestionado
 */
function handleFatal(error) {
  if (errorCode(error) === "unauthorized") {
    stopPolling();
    forgetToken();
    adminKey = null;
    showView("auth");
    return true;
  }
  return false;
}

/** @param {Status} status */
function renderMeta(status) {
  const badge = $("version-badge");
  if (status.version !== "") {
    badge.textContent = `v${status.version.replace(/a(\d+)$/, "-alpha.$1")}`;
    badge.hidden = false;
  } else {
    badge.hidden = true;
  }
  $("fact-platform").textContent =
    status.platform === "Windows" ? "Windows con Docker Desktop" : "Linux con Docker";
}

/**
 * Elige la vista según el estado del servidor.
 * @param {Status} status
 */
function route(status) {
  lastStatus = status;
  renderMeta(status);
  if (status.port >= 1024 && status.threads >= 1) {
    settings = { port: status.port, threads: status.threads, model: status.model };
  }
  if (status.phase !== "idle") installStarted = false;
  switch (status.phase) {
    case "idle":
      if (installStarted) {
        // El proceso acaba de aceptarse y aún no publica su primer paso.
        schedulePoll(POLL_INTERVAL_MS);
        break;
      }
      stopPolling();
      if (currentView !== "config" && currentView !== "confirm") {
        prefillForm(status);
        showView("config");
      }
      break;
    case "running":
      renderProgress(status);
      if (currentView !== "progress") showView("progress");
      schedulePoll(POLL_INTERVAL_MS);
      break;
    case "error":
      stopPolling();
      renderProgress(status);
      if (currentView !== "progress") showView("progress");
      break;
    case "done":
      stopPolling();
      renderDone(status);
      if (currentView !== "done") showView("done");
      break;
  }
}

// ---------------------------------------------------------------------------
// Configuración

/** @param {Status} status */
function prefillForm(status) {
  if (formPrefilled) return;
  formPrefilled = true;
  const port = el("port", HTMLInputElement);
  const threads = el("threads", HTMLInputElement);
  if (status.port >= 1024 && status.port <= 65535) port.value = String(status.port);
  if (status.threads >= 1 && status.threads <= 8) threads.value = String(status.threads);
  for (const radio of modelRadios()) radio.checked = radio.value === status.model;
  updatePortPreview();
}

/** @returns {HTMLInputElement[]} */
function modelRadios() {
  return Array.from(document.querySelectorAll('input[name="model"]')).filter(
    /** @returns {node is HTMLInputElement} */ (node) => node instanceof HTMLInputElement,
  );
}

function updatePortPreview() {
  const value = el("port", HTMLInputElement).value.trim();
  $("port-preview").textContent = /^\d+$/.test(value) ? value : "—";
}

/**
 * @param {string} field
 * @param {string} message
 */
function setFieldError(field, message) {
  const input = el(field, HTMLInputElement);
  const error = $(`${field}-error`);
  if (message === "") {
    input.removeAttribute("aria-invalid");
    error.textContent = "";
    error.hidden = true;
  } else {
    input.setAttribute("aria-invalid", "true");
    error.textContent = message;
    error.hidden = false;
  }
}

/**
 * @param {string} raw
 * @param {number} min
 * @param {number} max
 * @returns {number | null}
 */
function parseIntInRange(raw, min, max) {
  if (!/^\d+$/.test(raw.trim())) return null;
  const value = Number(raw.trim());
  return Number.isInteger(value) && value >= min && value <= max ? value : null;
}

/** @returns {Settings | null} */
function readForm() {
  const port = parseIntInRange(el("port", HTMLInputElement).value, 1024, 65535);
  const threads = parseIntInRange(el("threads", HTMLInputElement).value, 1, 8);
  const selected = modelRadios().find((radio) => radio.checked);
  const model = selected && isModel(selected.value) ? selected.value : null;

  setFieldError("port", port === null ? "Introduce un número entero entre 1024 y 65535." : "");
  setFieldError("threads", threads === null ? "Introduce un número entero entre 1 y 8." : "");

  if (port === null) {
    el("port", HTMLInputElement).focus();
    return null;
  }
  if (threads === null) {
    el("threads", HTMLInputElement).focus();
    return null;
  }
  if (model === null) {
    modelRadios()[0]?.focus();
    return null;
  }
  return { port, threads, model };
}

/** @param {Settings} next */
function showConfirm(next) {
  settings = next;
  const model = MODELS[next.model];
  $("confirm-model").textContent = model.label;
  $("confirm-model-size").textContent = model.size;
  $("confirm-url").textContent = appUrl(next.port);
  $("confirm-threads").textContent = String(next.threads);
  $("confirm-error").hidden = true;
  setBusy(el("confirm-install", HTMLButtonElement), false);
  showView("confirm");
}

/**
 * @param {number} port
 * @returns {string}
 */
function appUrl(port) {
  return `http://127.0.0.1:${port}/`;
}

/**
 * @param {HTMLButtonElement} button
 * @param {boolean} busy
 */
function setBusy(button, busy) {
  button.disabled = busy;
  if (busy) button.setAttribute("aria-busy", "true");
  else button.removeAttribute("aria-busy");
  const spinner = button.querySelector(".spinner");
  if (busy && !spinner) {
    const node = document.createElement("span");
    node.className = "spinner";
    node.setAttribute("aria-hidden", "true");
    button.prepend(node);
  } else if (!busy && spinner) {
    spinner.remove();
  }
}

// ---------------------------------------------------------------------------
// Instalación

/**
 * @param {Settings} next
 * @param {HTMLButtonElement} button
 * @param {(code: string) => void} onError
 */
async function startInstall(next, button, onError) {
  setBusy(button, true);
  try {
    await api("POST", "/api/install", { port: next.port, threads: next.threads, model: next.model });
    settings = next;
    installStarted = true;
    pollFailures = 0;
    lastAnnounced = "";
    if (lastStatus) renderProgress({ ...lastStatus, phase: "running", step: "", progress: 0, error: "" });
    showView("progress");
    await refresh();
  } catch (error) {
    if (handleFatal(error)) return;
    const code = errorCode(error);
    if (code === "install_busy" || code === "already_installed") {
      // El servidor ya tiene un estado más actual: se muestra en lugar del error.
      await refresh();
      if (currentView === "progress" || currentView === "done") return;
    }
    onError(code);
  } finally {
    setBusy(button, false);
  }
}

/** @param {Status} status */
function renderProgress(status) {
  const stepSettings = settings ?? (status.port > 0 ? { port: status.port, threads: status.threads, model: status.model } : null);
  const index = status.step === "" ? -1 : STEPS.indexOf(status.step);
  const failed = status.phase === "error";
  const list = $("phase-list");
  list.replaceChildren();

  STEPS.forEach((step, i) => {
    /** @type {"pending" | "active" | "done" | "error"} */
    let state = "pending";
    if (i < index) state = "done";
    else if (i === index) state = failed ? "error" : "active";

    const item = document.createElement("li");
    item.className = `phase is-${state}`;
    if (state === "active") item.setAttribute("aria-current", "step");

    const marker = document.createElement("span");
    marker.className = "phase-marker";
    marker.setAttribute("aria-hidden", "true");
    if (state === "done") marker.append(icon("i-check"));
    else if (state === "error") marker.append(icon("i-x"));
    else if (state === "active") {
      const spinner = document.createElement("span");
      spinner.className = "spinner";
      marker.append(spinner);
    } else marker.textContent = String(i + 1);

    const body = document.createElement("span");
    body.className = "phase-body";
    const title = document.createElement("span");
    title.className = "phase-title";
    title.textContent = STEP_TITLES[step];
    const detail = document.createElement("span");
    detail.className = "phase-detail";
    detail.textContent = stepDetail(step, stepSettings);
    body.append(title, detail);

    const stateLabel = document.createElement("span");
    stateLabel.className = "phase-state";
    if (state === "done") stateLabel.textContent = "Completado";
    else if (state === "error") stateLabel.textContent = "Error";
    else if (state === "active") {
      stateLabel.textContent = status.progress > 0 ? `${Math.round(status.progress)} %` : "En curso";
    } else stateLabel.textContent = "Pendiente";

    item.append(marker, body, stateLabel);
    list.append(item);
  });

  const bar = el("step-progress", HTMLProgressElement);
  bar.classList.toggle("is-error", failed);
  bar.classList.remove("is-done");
  const label = $("step-current-label");
  const counter = $("step-counter");
  const current = index >= 0 ? STEPS[index] : undefined;

  if (current === undefined) {
    label.textContent = failed ? "La instalación se detuvo" : "Preparando la instalación…";
    counter.textContent = "";
    if (failed) bar.value = 0;
    else bar.removeAttribute("value");
  } else {
    label.textContent = STEP_TITLES[current];
    counter.textContent = `Paso ${index + 1} de ${STEPS.length}`;
    if (status.progress > 0) bar.value = status.progress;
    else if (failed) bar.value = 0;
    else bar.removeAttribute("value");
  }
  if (status.progress > 0) bar.setAttribute("aria-valuetext", `${Math.round(status.progress)} %`);
  else bar.removeAttribute("aria-valuetext");

  $("progress-title").textContent = failed ? "La instalación no se completó" : "Instalando Voxmancer";
  $("progress-subtitle").textContent = failed
    ? "Corrige el problema y vuelve a intentarlo desde esta pestaña."
    : "Deja esta pestaña abierta para ver el progreso.";

  const errorBox = $("install-error");
  const actions = $("error-actions");
  if (failed) {
    const code = status.error !== "" ? status.error : "unknown";
    const text = describeError(code, errorContext());
    $("install-error-title").textContent = text.title;
    $("install-error-detail").textContent = text.detail;
    $("install-error-code").textContent = status.error !== "" ? `Código: ${status.error}` : "";
    errorBox.hidden = false;
    actions.hidden = false;
    $("poll-warning").hidden = true;
  } else {
    errorBox.hidden = true;
    actions.hidden = true;
  }

  const announcement = failed
    ? `Error: ${describeError(status.error, errorContext()).title}`
    : current
      ? `Paso ${index + 1} de ${STEPS.length}: ${STEP_TITLES[current]}`
      : "";
  if (announcement !== lastAnnounced) {
    lastAnnounced = announcement;
    $("progress-live").textContent = announcement;
  }
}

// ---------------------------------------------------------------------------
// Polling

/** @param {number} delay */
function schedulePoll(delay) {
  stopPolling();
  pollTimer = window.setTimeout(() => {
    pollTimer = null;
    void poll();
  }, delay);
}

function stopPolling() {
  if (pollTimer !== null) {
    window.clearTimeout(pollTimer);
    pollTimer = null;
  }
}

async function poll() {
  try {
    const status = await fetchStatus();
    pollFailures = 0;
    $("poll-warning").hidden = true;
    route(status);
  } catch (error) {
    if (handleFatal(error) || closing) return;
    pollFailures += 1;
    $("poll-warning").hidden = false;
    schedulePoll(Math.min(POLL_INTERVAL_MS * 2 ** pollFailures, POLL_MAX_BACKOFF_MS));
  }
}

/** Lee el estado una vez y enruta; muestra la vista de error de conexión si falla. */
async function refresh() {
  try {
    route(await fetchStatus());
  } catch (error) {
    if (handleFatal(error)) return;
    const text = describeError(errorCode(error), errorContext());
    $("offline-title").textContent = text.title;
    $("offline-detail").textContent = text.detail;
    showView("offline");
  }
}

// ---------------------------------------------------------------------------
// Final y clave

/** @param {Status} status */
function renderDone(status) {
  const port = status.port > 0 ? status.port : settings ? settings.port : 0;
  const url = port > 0 ? appUrl(port) : "";
  $("done-url-text").textContent = url !== "" ? url : "—";
  for (const id of ["open-app", "closed-open-app"]) {
    const link = el(id, HTMLAnchorElement);
    if (url !== "") {
      link.href = url;
      link.removeAttribute("aria-disabled");
    } else {
      link.removeAttribute("href");
      link.setAttribute("aria-disabled", "true");
    }
  }
  renderKey(status.keyAvailable);
}

/** @param {boolean} keyAvailable */
function renderKey(keyAvailable) {
  const hasKey = adminKey !== null;
  $("key-shown").hidden = !hasKey;
  $("key-request").hidden = hasKey || !keyAvailable;
  $("key-none").hidden = hasKey || keyAvailable;
  if (hasKey) el("key-value", HTMLInputElement).value = adminKey ?? "";
  updateFinishState();
}

function updateFinishState() {
  const blocked = !$("key-request").hidden || (adminKey !== null && !keySaved);
  el("finish", HTMLButtonElement).disabled = blocked;
  $("finish-hint").hidden = !blocked;
  $("finish-hint").textContent = adminKey === null
    ? "Obtén y guarda la clave antes de terminar."
    : "Marca que has guardado la clave para terminar.";
}

async function requestKey() {
  if (keyRequestInFlight || adminKey !== null) return;
  keyRequestInFlight = true;
  const button = el("key-reveal", HTMLButtonElement);
  setBusy(button, true);
  $("key-error").hidden = true;
  try {
    const data = await api("POST", "/api/key", {});
    if (!isRecord(data) || typeof data.key !== "string" || data.key === "") {
      throw new ApiError("key_failed", 200);
    }
    adminKey = data.key;
    keySaved = false;
    el("key-saved", HTMLInputElement).checked = false;
    renderKey(false);
    el("key-copy", HTMLButtonElement).focus();
  } catch (error) {
    if (handleFatal(error)) return;
    const code = errorCode(error);
    if (code === "key_unavailable") {
      renderKey(false);
      $("key-none").focus();
    } else {
      showErrorBanner("key-error", code);
    }
  } finally {
    keyRequestInFlight = false;
    setBusy(button, false);
  }
}

function toggleKeyVisibility() {
  const input = el("key-value", HTMLInputElement);
  const button = el("key-toggle", HTMLButtonElement);
  const reveal = input.type === "password";
  input.type = reveal ? "text" : "password";
  button.setAttribute("aria-pressed", String(reveal));
  button.setAttribute("aria-label", reveal ? "Ocultar clave" : "Mostrar clave");
  $("key-toggle-text").textContent = reveal ? "Ocultar" : "Mostrar";
  svgUse("key-toggle-icon").setAttribute("href", reveal ? "#i-eye-off" : "#i-eye");
}

async function copyKey() {
  if (adminKey === null) return;
  const status = $("key-copy-status");
  status.classList.remove("is-ok", "is-error");
  let copied = false;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(adminKey);
      copied = true;
    }
  } catch {
    copied = false;
  }
  if (!copied) copied = legacyCopy();
  if (copied) {
    status.textContent = "Clave copiada al portapapeles.";
    status.classList.add("is-ok");
  } else {
    status.textContent = "No se pudo copiar. Pulsa «Mostrar», selecciona la clave y cópiala a mano.";
    status.classList.add("is-error");
  }
}

/** @returns {boolean} */
function legacyCopy() {
  const input = el("key-value", HTMLInputElement);
  const previousType = input.type;
  try {
    input.type = "text";
    input.select();
    // execCommand está obsoleto, pero es el único recurso sin contexto seguro.
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    input.type = previousType;
    input.setSelectionRange(0, 0);
    window.getSelection()?.removeAllRanges();
  }
}

// ---------------------------------------------------------------------------
// Cierre

/** @param {HTMLButtonElement} button */
async function closeWizard(button) {
  if (closing) return;
  closing = true;
  stopPolling();
  setBusy(button, true);
  const wasDone = lastStatus?.phase === "done";
  try {
    await api("POST", "/api/close", {});
  } catch (error) {
    closing = false;
    setBusy(button, false);
    if (handleFatal(error)) return;
    showErrorBanner("global-error", errorCode(error));
    if (lastStatus?.phase === "running") schedulePoll(POLL_INTERVAL_MS);
    return;
  }
  adminKey = null;
  el("key-value", HTMLInputElement).value = "";
  forgetToken();
  $("closed-detail").textContent = wasDone
    ? "Voxmancer sigue funcionando en segundo plano. Ya puedes cerrar esta pestaña."
    : "Se ha cerrado el asistente. Ya puedes cerrar esta pestaña.";
  $("closed-actions").hidden = !wasDone;
  showView("closed");
}

// ---------------------------------------------------------------------------
// Tema (sin persistencia: solo vive en esta pestaña)

/** @param {"dark" | "light"} theme */
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const button = el("theme-toggle", HTMLButtonElement);
  const next = theme === "dark" ? "claro" : "oscuro";
  button.setAttribute("aria-label", `Activar tema ${next}`);
  button.title = `Tema ${next}`;
  svgUse("theme-icon").setAttribute("href", theme === "dark" ? "#i-sun" : "#i-moon");
}

// ---------------------------------------------------------------------------
// Arranque

function bindEvents() {
  el("theme-toggle", HTMLButtonElement).addEventListener("click", () => {
    applyTheme(document.documentElement.dataset.theme === "light" ? "dark" : "light");
  });

  el("port", HTMLInputElement).addEventListener("input", () => {
    updatePortPreview();
    setFieldError("port", "");
  });
  el("threads", HTMLInputElement).addEventListener("input", () => setFieldError("threads", ""));

  el("config-form", HTMLFormElement).addEventListener("submit", (event) => {
    event.preventDefault();
    const next = readForm();
    if (next) showConfirm(next);
  });

  el("confirm-back", HTMLButtonElement).addEventListener("click", () => showView("config"));

  el("confirm-install", HTMLButtonElement).addEventListener("click", (event) => {
    const button = event.currentTarget;
    if (!(button instanceof HTMLButtonElement) || !settings) return;
    void startInstall(settings, button, (code) => {
      showErrorBanner("confirm-error", code);
      if (code === "port_busy") setFieldError("port", describeError(code, errorContext()).detail);
      $("confirm-error").focus();
    });
  });

  el("error-retry", HTMLButtonElement).addEventListener("click", (event) => {
    const button = event.currentTarget;
    if (!(button instanceof HTMLButtonElement) || !settings) return;
    const retrySettings = settings;
    void startInstall(retrySettings, button, (code) => {
      const text = describeError(code, errorContext());
      $("install-error-title").textContent = text.title;
      $("install-error-detail").textContent = text.detail;
      $("install-error-code").textContent = `Código: ${code}`;
      $("install-error").hidden = false;
    });
  });

  el("error-edit", HTMLButtonElement).addEventListener("click", () => {
    if (settings) {
      el("port", HTMLInputElement).value = String(settings.port);
      el("threads", HTMLInputElement).value = String(settings.threads);
      const model = settings.model;
      for (const radio of modelRadios()) radio.checked = radio.value === model;
      updatePortPreview();
    }
    formPrefilled = true;
    if (lastStatus?.error === "port_busy") {
      setFieldError("port", describeError("port_busy", errorContext()).detail);
    }
    showView("config");
  });

  el("offline-retry", HTMLButtonElement).addEventListener("click", () => {
    showView("loading", { focus: false });
    void refresh();
  });

  el("key-reveal", HTMLButtonElement).addEventListener("click", () => void requestKey());
  el("key-toggle", HTMLButtonElement).addEventListener("click", toggleKeyVisibility);
  el("key-copy", HTMLButtonElement).addEventListener("click", () => void copyKey());
  el("key-saved", HTMLInputElement).addEventListener("change", (event) => {
    const target = event.currentTarget;
    keySaved = target instanceof HTMLInputElement && target.checked;
    updateFinishState();
  });

  for (const node of document.querySelectorAll('[data-action="close"]')) {
    if (!(node instanceof HTMLButtonElement)) continue;
    node.addEventListener("click", () => void closeWizard(node));
  }

  for (const id of ["open-app", "closed-open-app"]) {
    el(id, HTMLAnchorElement).addEventListener("click", (event) => {
      if (event.currentTarget instanceof HTMLAnchorElement && !event.currentTarget.hasAttribute("href")) {
        event.preventDefault();
      }
    });
  }

  window.addEventListener("beforeunload", (event) => {
    if (adminKey !== null && !keySaved && !closing) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
}

function init() {
  const prefersLight = window.matchMedia?.("(prefers-color-scheme: light)").matches ?? false;
  applyTheme(prefersLight ? "light" : "dark");
  for (const id of ["confirm-error", "install-error", "key-error", "key-none", "global-error"]) {
    $(id).setAttribute("tabindex", "-1");
  }
  bindEvents();

  token = readToken();
  if (token === "") {
    showView("auth");
    return;
  }
  void refresh();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", init, { once: true });
} else {
  init();
}
