import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import {
  ApiError,
  createApi,
  makeClient,
  type Api,
  type Health,
  type Ready,
  type SystemInfo,
} from "../api/client";

const BASE_KEY = "voxmancer.baseUrl";
const THEME_KEY = "voxmancer.theme";
const SECRET_KEY = "voxmancer.apiKey";
const REMEMBER_KEY = "voxmancer.rememberKey";

function readStorage(storage: Storage, key: string): string | null {
  try {
    return storage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(storage: Storage, key: string, value: string | null): void {
  try {
    if (value == null) storage.removeItem(key);
    else storage.setItem(key, value);
  } catch {
    // Storage can be disabled; the UI keeps working in memory.
  }
}

export type Theme = "dark" | "light";

type ThemeContextValue = {
  theme: Theme;
  setTheme: (theme: Theme) => void;
  toggle: () => void;
};

const ThemeContext = createContext<ThemeContextValue | null>(null);

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<Theme>(() => {
    const stored = readStorage(localStorage, THEME_KEY);
    return stored === "light" ? "light" : "dark";
  });

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    writeStorage(localStorage, THEME_KEY, theme);
  }, [theme]);

  const value = useMemo<ThemeContextValue>(
    () => ({
      theme,
      setTheme: setThemeState,
      toggle: () => setThemeState((current) => (current === "dark" ? "light" : "dark")),
    }),
    [theme],
  );
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeContextValue {
  const context = useContext(ThemeContext);
  if (!context) throw new Error("useTheme must be used inside ThemeProvider");
  return context;
}

type ConnectionContextValue = {
  baseUrl: string;
  setBaseUrl: (value: string) => void;
};

const ConnectionContext = createContext<ConnectionContextValue | null>(null);

export function ConnectionProvider({ children }: { children: ReactNode }) {
  const [baseUrl, setBaseUrlState] = useState(() => readStorage(localStorage, BASE_KEY) ?? "");
  const setBaseUrl = useCallback((value: string) => {
    const trimmed = value.trim().replace(/\/+$/, "");
    setBaseUrlState(trimmed);
    writeStorage(localStorage, BASE_KEY, trimmed || null);
  }, []);
  const value = useMemo(() => ({ baseUrl, setBaseUrl }), [baseUrl, setBaseUrl]);
  return <ConnectionContext.Provider value={value}>{children}</ConnectionContext.Provider>;
}

export function useConnection(): ConnectionContextValue {
  const context = useContext(ConnectionContext);
  if (!context) throw new Error("useConnection must be used inside ConnectionProvider");
  return context;
}

type AuthContextValue = {
  apiKey: string | null;
  needsKey: boolean;
  setApiKey: (value: string, remember?: boolean) => void;
  clearApiKey: () => void;
  requireKey: () => void;
  markAuthenticated: () => void;
};

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [apiKey, setApiKeyState] = useState<string | null>(() =>
    readStorage(sessionStorage, REMEMBER_KEY) === "1"
      ? readStorage(sessionStorage, SECRET_KEY)
      : null,
  );
  const [needsKey, setNeedsKey] = useState(false);

  const setApiKey = useCallback((value: string, remember = false) => {
    const trimmed = value.trim();
    if (!trimmed) {
      sessionStorage.removeItem(SECRET_KEY);
      sessionStorage.removeItem(REMEMBER_KEY);
      setApiKeyState(null);
      return;
    }
    setApiKeyState(trimmed);
    if (remember) {
      sessionStorage.setItem(SECRET_KEY, trimmed);
      sessionStorage.setItem(REMEMBER_KEY, "1");
    } else {
      // Default: memory only. The key disappears on reload.
      sessionStorage.removeItem(SECRET_KEY);
      sessionStorage.removeItem(REMEMBER_KEY);
    }
  }, []);

  const clearApiKey = useCallback(() => {
    sessionStorage.removeItem(SECRET_KEY);
    sessionStorage.removeItem(REMEMBER_KEY);
    setApiKeyState(null);
  }, []);

  const requireKey = useCallback(() => setNeedsKey(true), []);
  const markAuthenticated = useCallback(() => setNeedsKey(false), []);

  useEffect(() => {
    const onUnauthorized = () => {
      clearApiKey();
      setNeedsKey(true);
    };
    window.addEventListener("voxmancer:unauthorized", onUnauthorized);
    return () => window.removeEventListener("voxmancer:unauthorized", onUnauthorized);
  }, [clearApiKey]);

  const value = useMemo<AuthContextValue>(
    () => ({
      apiKey,
      needsKey,
      setApiKey,
      clearApiKey,
      requireKey,
      markAuthenticated,
    }),
    [apiKey, needsKey, setApiKey, clearApiKey, requireKey, markAuthenticated],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside AuthProvider");
  return context;
}

type ApiContextValue = {
  api: Api;
  baseUrl: string;
  apiKey: string | null;
};

const ApiContext = createContext<ApiContextValue | null>(null);

export function ApiProvider({ children }: { children: ReactNode }) {
  const { baseUrl } = useConnection();
  const { apiKey } = useAuth();
  const api = useMemo(() => {
    const client = makeClient(baseUrl, apiKey);
    return createApi(client, baseUrl, apiKey);
  }, [baseUrl, apiKey]);
  const value = useMemo(() => ({ api, baseUrl, apiKey }), [api, baseUrl, apiKey]);
  return <ApiContext.Provider value={value}>{children}</ApiContext.Provider>;
}

export function useApi(): Api {
  const context = useContext(ApiContext);
  if (!context) throw new Error("useApi must be used inside ApiProvider");
  return context.api;
}

export type BackendStatus = "checking" | "online" | "degraded" | "offline" | "auth";

type BackendContextValue = {
  status: BackendStatus;
  health: Health | null;
  ready: Ready | null;
  system: SystemInfo | null;
  error: unknown;
  refresh: () => Promise<void>;
};

const BackendContext = createContext<BackendContextValue | null>(null);

export function BackendProvider({ children }: { children: ReactNode }) {
  const api = useApi();
  const { requireKey, markAuthenticated } = useAuth();
  const [status, setStatus] = useState<BackendStatus>("checking");
  const [health, setHealth] = useState<Health | null>(null);
  const [ready, setReady] = useState<Ready | null>(null);
  const [system, setSystem] = useState<SystemInfo | null>(null);
  const [error, setError] = useState<unknown>(null);
  const busy = useRef(false);

  const refresh = useCallback(async () => {
    if (busy.current) return;
    busy.current = true;
    try {
      const [healthResult, readyResult] = await Promise.all([api.health(), api.ready()]);
      setHealth(healthResult);
      setReady(readyResult);
      try {
        const systemResult = await api.getSystem();
        setSystem(systemResult);
        setError(null);
        markAuthenticated();
        setStatus(
          readyResult.ready && healthResult.status === "ok" ? "online" : "degraded",
        );
      } catch (systemError) {
        if (systemError instanceof ApiError && systemError.status === 401) {
          setStatus("auth");
          setSystem(null);
          setError(null);
          requireKey();
          return;
        }
        throw systemError;
      }
    } catch (requestError) {
      setError(requestError);
      setStatus("offline");
    } finally {
      busy.current = false;
    }
  }, [api, requireKey, markAuthenticated]);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => {
      if (!document.hidden) void refresh();
    }, 15_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const value = useMemo<BackendContextValue>(
    () => ({ status, health, ready, system, error, refresh }),
    [status, health, ready, system, error, refresh],
  );
  return <BackendContext.Provider value={value}>{children}</BackendContext.Provider>;
}

export function useBackend(): BackendContextValue {
  const context = useContext(BackendContext);
  if (!context) throw new Error("useBackend must be used inside BackendProvider");
  return context;
}
