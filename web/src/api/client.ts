import createClient from "openapi-fetch";

import type { components, paths } from "./schema";

export type Job = components["schemas"]["JobOut"];
export type JobCreated = components["schemas"]["JobCreated"];
export type JobList = components["schemas"]["JobList"];
export type Result = components["schemas"]["ResultOut"];
export type Segment = components["schemas"]["SegmentOut"];
export type Word = components["schemas"]["WordOut"];
export type Capabilities = components["schemas"]["CapabilitiesOut"];
export type Stats = components["schemas"]["StatsOut"];
export type KeyCreated = components["schemas"]["KeyCreated"];
export type KeyInfo = components["schemas"]["KeyOut"];
export type ResidentSettings = components["schemas"]["ResidentSettingsOut"];

export type DataDirBytes = {
  audio: number;
  artifacts: number;
  work: number;
  database: number;
  wal: number;
  total: number;
};

export type GpuMetrics = {
  memory_used_bytes: number | null;
  memory_total_bytes: number | null;
  utilization_ratio: number | null;
  temperature_celsius: number | null;
  power_watts: number | null;
  source: string | null;
};

export type GpuInfo = {
  vendor: string;
  device: number;
  available: boolean;
  reason: string | null;
  detail: string | null;
  metrics: GpuMetrics | null;
};

/** Resource probe from `GET /api/v1/system`. `null` means "could not be read". */
export type Resources = {
  cpu_utilization: number | null;
  process_rss_bytes: number | null;
  inference_rss_bytes: number | null;
  memory: { total_bytes: number | null; available_bytes: number | null };
  disk: { utilization: number | null; data_dir_bytes: DataDirBytes | null };
  temperature_celsius: Array<{ sensor: string; celsius: number }>;
  energy_joules: number | null;
  gpu: GpuInfo[];
  available: Record<string, boolean>;
  unavailable_reason: Record<string, string>;
};

export type MetricsInfo = {
  prometheus: string;
  availability: Record<string, boolean>;
};

export type ProviderDraft = components["schemas"]["ProviderDraft"];
export type ProviderId = ProviderDraft["provider"];
export type ProviderInfo = {
  id: ProviderId | "environment";
  host: string;
  model: string;
  revision: string;
  enabled: boolean;
  remote: boolean;
  has_key: boolean;
  uses_environment_key?: boolean;
  base_url: string | null;
};
export type LlmInfo = {
  available: boolean;
  model?: string;
  host?: string;
  reason?: string;
  providers?: ProviderInfo[];
  default?: string;
  editable?: boolean;
  allow_remote?: boolean;
  nan_key_available?: boolean;
};

export type SystemInfo = {
  version: string;
  host: string;
  auth_required: boolean;
  engines: string[];
  resident?: ResidentSettings | null;
  queue_depth: number;
  resources?: Resources;
  metrics?: MetricsInfo;
  analysis?: {
    queued: number;
    running: number;
    llm_available: number;
    diarization_available: number;
  };
  llm?: LlmInfo;
  diarization?: { available: boolean; id?: string; reason?: string };
  search?: { mode: string };
  limits: {
    max_upload_bytes: number;
    max_multipart_overhead_bytes: number;
    max_body_bytes: number;
    max_duration_s: number;
    max_pending_jobs: number;
    max_concurrent_jobs: number;
    inference_timeout_s: number;
    request_timeout_s: number;
  };
  retention: {
    audio_s: number;
    transcript_s: number;
    artifact_s: number;
    sweep_s: number;
  };
};

export type Health = { status: string };
export type Ready = {
  ready: boolean;
  engines: Array<{ id: string; health: Record<string, unknown> }>;
};

export type ExportFormat = "txt" | "json" | "srt" | "vtt" | "md" | "html";

export type AnalysisItem = {
  completed_tasks?: number[];
  id: string;
  job_id: string;
  kind: "diarization" | "llm";
  profile: string | null;
  status: string;
  progress: number;
  priority?: number;
  stale?: boolean;
  source_revision?: string | null;
  error_code: string | null;
  error_message: string | null;
  result: {
    result?: {
      title?: string | null;
      overview?: string;
      topics?: Array<{ title: string; summary: string; segment_ids: number[] }>;
      decisions?: Array<{ text: string; segment_ids: number[] }>;
      action_items?: Array<{
        task: string;
        owner: string | null;
        due_date: string | null;
        due_text?: string | null;
        segment_ids: number[];
      }>;
      open_questions?: Array<{ text: string; segment_ids: number[] }>;
      warnings?: string[];
    };
    question?: string;
    previous_id?: string | null;
    provenance?: Record<string, unknown> & {
      usage?: { input_tokens: number; output_tokens: number };
    };
    warnings?: string[];
    speaker_count?: number;
  } | null;
};

export type DiarizationResponse = {
  analysis_id: string;
  speaker_count: number;
  turns: Array<{ start: number; end: number; speaker: string; confidence: number | null }>;
  segments: Array<{
    index: number;
    start_s: number;
    end_s: number;
    text: string;
    speaker: string | null;
  }>;
  warnings: string[];
  synthetic?: boolean;
};

export type SearchHit = {
  job_id: string;
  segment_index: number;
  start_s: number;
  end_s: number;
  snippet: string;
  rank: number | null;
  edited: boolean;
  matched_field?: "raw" | "edited" | "both";
};

export type SearchPage = { items: SearchHit[]; total: number; mode: string };

export type BatchInfo = {
  id: string;
  name: string | null;
  status: string;
  priority: number;
  total_jobs: number;
  queued_jobs: number;
  running_jobs: number;
  completed_jobs: number;
  failed_jobs: number;
  cancelled_jobs: number;
  created_at: string;
  finished_at: string | null;
};

export type LiveTicket = {
  ticket: string;
  expires_at: string;
  protocol_version: number;
};

export type LiveConfigResponse = {
  protocol: string;
  version: number;
  sample_rate: number;
  channels: number;
  format: string;
  frame_ms_min: number;
  frame_ms_max: number;
  partials_default: boolean;
  limits: {
    max_sessions: number;
    max_session_s: number;
    max_frame_ms: number;
    max_frame_bytes: number;
    buffer_s: number;
    max_segment_queue: number;
    max_pending_tickets: number;
    max_tickets_per_principal: number;
    max_consumed_tickets: number;
    max_pending_connections: number;
    send_timeout_s: number;
  };
  vad: {
    kind: string;
    threshold: number;
    min_speech_ms: number;
    min_silence_ms: number;
    pre_roll_ms: number;
    post_roll_ms: number;
    max_segment_s: number;
  };
  engines: Capabilities[];
};

export function liveSocketUrl(baseUrl: string): string {
  const base = baseUrl ? new URL(baseUrl, window.location.href) : new URL(window.location.origin);
  const protocol = base.protocol === "https:" ? "wss:" : "ws:";
  const prefix = baseUrl ? base.pathname.replace(/\/+$/, "") : "";
  return `${protocol}//${base.host}${prefix}/api/v1/live`;
}

export type UploadFields = {
  engine_id?: string;
  model?: string;
  language?: string;
  transcript_mode?: string;
  word_timestamps?: boolean;
};

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly param?: string;

  constructor(status: number, code: string, message: string, param?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.param = param;
  }
}

type ErrorPayload = {
  error?: { code?: string; message?: string; param?: string };
  detail?: string;
};

export function normalizeBaseUrl(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) return "";
  return trimmed.replace(/\/+$/, "");
}

function endpoint(baseUrl: string, path: string): string {
  return `${normalizeBaseUrl(baseUrl)}${path}`;
}

export function errorFromPayload(status: number, payload: unknown): ApiError {
  const body = (payload ?? {}) as ErrorPayload;
  if (body.error) {
    return new ApiError(
      status,
      body.error.code ?? "request_failed",
      body.error.message ?? "The request failed",
      body.error.param,
    );
  }
  return new ApiError(status, "request_failed", body.detail ?? `Request failed (${status})`);
}

async function errorFromResponse(response: Response): Promise<ApiError> {
  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  return errorFromPayload(response.status, payload);
}

export type ApiClient = ReturnType<typeof createClient<paths>>;

export function makeClient(baseUrl: string, apiKey: string | null): ApiClient {
  return createClient<paths>({
    baseUrl: normalizeBaseUrl(baseUrl) || window.location.origin,
    headers: apiKey ? { Authorization: `Bearer ${apiKey}` } : {},
  });
}

type ResultEnvelope<T> = {
  data?: T;
  error?: unknown;
  response: Response;
};

async function unwrap<T>(request: Promise<ResultEnvelope<T>>): Promise<T> {
  const { data, error, response } = await request;
  if (!response.ok || error !== undefined) {
    if (response.status === 401) {
      window.dispatchEvent(new CustomEvent("voxmancer:unauthorized"));
    }
    throw errorFromPayload(response.status, error);
  }
  return data as T;
}

async function raw(
  baseUrl: string,
  apiKey: string | null,
  path: string,
  init: RequestInit = {},
): Promise<Response> {
  const headers = new Headers(init.headers);
  if (apiKey) headers.set("Authorization", `Bearer ${apiKey}`);
  const response = await fetch(endpoint(baseUrl, path), { ...init, headers });
  if (!response.ok) {
    if (response.status === 401) {
      window.dispatchEvent(new CustomEvent("voxmancer:unauthorized"));
    }
    throw await errorFromResponse(response);
  }
  return response;
}

export type Api = ReturnType<typeof createApi>;

export function createApi(client: ApiClient, baseUrl: string, apiKey: string | null) {
  return {
    client,
    baseUrl,

    async health(): Promise<Health> {
      const response = await raw(baseUrl, null, "/health");
      return (await response.json()) as Health;
    },

    async ready(): Promise<Ready> {
      // /ready returns 503 when an engine is unhealthy but still carries the
      // structured payload the UI needs, so it must not throw on status.
      const response = await fetch(endpoint(baseUrl, "/ready"));
      return (await response.json()) as Ready;
    },

    getSystem: () =>
      unwrap(client.GET("/api/v1/system")) as Promise<unknown> as Promise<SystemInfo>,

    setResidentTimeout: (seconds: number | null) =>
      unwrap(client.PUT("/api/v1/settings/resident", { body: { idle_timeout_s: seconds } })),

    getStats: () => unwrap(client.GET("/api/v1/stats")),

    listEngines: () => unwrap(client.GET("/api/v1/engines")),

    listJobs: (params: { status?: string; limit?: number; offset?: number } = {}) =>
      unwrap(
        client.GET("/api/v1/jobs", {
          params: {
            query: {
              status: params.status || undefined,
              limit: params.limit ?? 50,
              offset: params.offset ?? 0,
            },
          },
        }),
      ),

    getJob: (jobId: string) =>
      unwrap(
        client.GET("/api/v1/jobs/{job_id}", {
          params: { path: { job_id: jobId } },
        }),
      ),

    getResult: (jobId: string) =>
      unwrap(
        client.GET("/api/v1/jobs/{job_id}/result", {
          params: { path: { job_id: jobId } },
        }),
      ),

    editResult: (jobId: string, segments: Array<{ index: number; text: string }>) =>
      unwrap(
        client.PATCH("/api/v1/jobs/{job_id}/result", {
          params: { path: { job_id: jobId } },
          body: { segments },
        }),
      ),

    cancelJob: (jobId: string) =>
      unwrap(
        client.POST("/api/v1/jobs/{job_id}/cancel", {
          params: { path: { job_id: jobId } },
        }),
      ),

    async deleteJob(jobId: string): Promise<void> {
      const { error, response } = await client.DELETE("/api/v1/jobs/{job_id}", {
        params: { path: { job_id: jobId } },
      });
      if (!response.ok || error !== undefined) {
        if (response.status === 401) {
          window.dispatchEvent(new CustomEvent("voxmancer:unauthorized"));
        }
        throw errorFromPayload(response.status, error);
      }
    },

    uploadJob: (
      file: File,
      fields: UploadFields,
      options: { onProgress?: (fraction: number | null) => void; signal?: AbortSignal } = {},
    ): Promise<JobCreated> => uploadJob(baseUrl, apiKey, file, fields, options),

    listKeys: () => unwrap(client.GET("/api/v1/keys")),

    createKey: (name: string, scopes: string[]) =>
      unwrap(client.POST("/api/v1/keys", { body: { name, scopes } })),

    rotateKey: (keyId: string) =>
      unwrap(
        client.POST("/api/v1/keys/{key_id}/rotate", {
          params: { path: { key_id: keyId } },
        }),
      ),

    async revokeKey(keyId: string): Promise<void> {
      const { error, response } = await client.DELETE("/api/v1/keys/{key_id}", {
        params: { path: { key_id: keyId } },
      });
      if (!response.ok || error !== undefined) {
        if (response.status === 401) {
          window.dispatchEvent(new CustomEvent("voxmancer:unauthorized"));
        }
        throw errorFromPayload(response.status, error);
      }
    },

    getAudioBlob: async (jobId: string): Promise<Blob> => {
      const response = await raw(baseUrl, apiKey, `/api/v1/jobs/${jobId}/audio`);
      return response.blob();
    },

    /**
     * M3-R01: a short-lived, single-job playback URL so `<audio>` can stream
     * with HTTP Range. The URL carries a scoped token, never the API key.
     */
    getAudioStream: async (jobId: string): Promise<{ url: string; expiresAt: string }> => {
      const response = await raw(baseUrl, apiKey, `/api/v1/jobs/${jobId}/audio-token`, {
        method: "POST",
      });
      const payload = (await response.json()) as { token: string; expires_at: string };
      const base = baseUrl.replace(/\/$/, "");
      const url =
        `${base}/api/v1/jobs/${encodeURIComponent(jobId)}/audio` +
        `?token=${encodeURIComponent(payload.token)}`;
      return { url, expiresAt: payload.expires_at };
    },

    createLiveTicket: async (): Promise<LiveTicket> => {
      const response = await raw(baseUrl, apiKey, "/api/v1/live/tickets", { method: "POST" });
      return (await response.json()) as LiveTicket;
    },

    getLiveConfig: async (): Promise<LiveConfigResponse> => {
      const response = await raw(baseUrl, apiKey, "/api/v1/live/config");
      return (await response.json()) as LiveConfigResponse;
    },

    downloadExport: async (
      jobId: string,
      format: ExportFormat,
      options: { template?: string; speakers?: boolean; start?: number; end?: number } = {},
    ) => {
      const params = new URLSearchParams();
      if (options.template) params.set("template", options.template);
      if (options.speakers) params.set("speakers", "true");
      if (options.start !== undefined) params.set("start", String(options.start));
      if (options.end !== undefined) params.set("end", String(options.end));
      const query = params.toString();
      const response = await raw(
        baseUrl,
        apiKey,
        `/api/v1/jobs/${jobId}/export/${format}${query ? `?${query}` : ""}`,
      );
      const disposition = response.headers.get("content-disposition") ?? "";
      const match = /filename="([^"]+)"/.exec(disposition);
      return {
        blob: await response.blob(),
        filename: match?.[1] ?? `${jobId}.${format}`,
      };
    },

    discoverModels: (body: ProviderDraft) =>
      unwrap(client.POST("/api/v1/llm/models", { body, redirect: "error" })),
    saveProvider: (body: ProviderDraft) =>
      unwrap(client.PUT("/api/v1/llm/providers", { body, redirect: "error" })),
    defaultProvider: (provider: ProviderInfo["id"]) =>
      unwrap(client.PUT("/api/v1/llm/default/{provider}", { params: { path: { provider } } })),
    removeProvider: (provider: ProviderId) =>
      unwrap(client.DELETE("/api/v1/llm/providers/{provider}", { params: { path: { provider } } })),

    listAnalysis: async (jobId: string): Promise<AnalysisItem[]> => {
      const response = await raw(baseUrl, apiKey, `/api/v1/jobs/${jobId}/analysis`);
      return (await response.json()) as AnalysisItem[];
    },

    createAnalysis: async (
      jobId: string,
      body: {
        kind: "diarization" | "llm";
        profile?: "summary" | "minutes" | "actions" | "custom" | "study" | "chat";
        provider?: string;
        provider_revision?: string;
        remote_consent?: boolean;
        previous_id?: string;
        instructions?: string;
        max_speakers?: number;
        num_speakers?: number;
      },
    ): Promise<AnalysisItem> => {
      const response = await raw(baseUrl, apiKey, `/api/v1/jobs/${jobId}/analysis`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      return (await response.json()) as AnalysisItem;
    },

    setTask: (analysisId: string, index: number, completed: boolean) =>
      unwrap(client.PATCH("/api/v1/analysis/{analysis_id}/tasks/{index}", {
        params: { path: { analysis_id: analysisId, index } }, body: { completed },
      })),

    cancelAnalysis: async (analysisId: string): Promise<AnalysisItem> => {
      const response = await raw(baseUrl, apiKey, `/api/v1/analysis/${analysisId}/cancel`, {
        method: "POST",
      });
      return (await response.json()) as AnalysisItem;
    },

    getDiarization: async (jobId: string): Promise<DiarizationResponse> => {
      const response = await raw(baseUrl, apiKey, `/api/v1/jobs/${jobId}/diarization`);
      return (await response.json()) as DiarizationResponse;
    },

    searchHistory: async (params: {
      q: string;
      model?: string;
      language?: string;
      status?: string;
      limit?: number;
      offset?: number;
    }): Promise<SearchPage> => {
      const query = new URLSearchParams({ q: params.q });
      if (params.model) query.set("model", params.model);
      if (params.language) query.set("language", params.language);
      if (params.status) query.set("status", params.status);
      if (params.limit !== undefined) query.set("limit", String(params.limit));
      if (params.offset !== undefined) query.set("offset", String(params.offset));
      const response = await raw(baseUrl, apiKey, `/api/v1/search?${query.toString()}`);
      return (await response.json()) as SearchPage;
    },

    createBatch: async (
      jobIds: string[],
      options: { name?: string; priority?: number } = {},
    ): Promise<BatchInfo> => {
      const response = await raw(baseUrl, apiKey, "/api/v1/batches", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          job_ids: jobIds,
          name: options.name,
          priority: options.priority ?? 0,
        }),
      });
      return (await response.json()) as BatchInfo;
    },

    getBatch: async (batchId: string): Promise<BatchInfo> => {
      const response = await raw(baseUrl, apiKey, `/api/v1/batches/${batchId}`);
      return (await response.json()) as BatchInfo;
    },
  };
}

function uploadJob(
  baseUrl: string,
  apiKey: string | null,
  file: File,
  fields: UploadFields,
  options: { onProgress?: (fraction: number | null) => void; signal?: AbortSignal },
): Promise<JobCreated> {
  return new Promise((resolve, reject) => {
    const body = new FormData();
    body.append("file", file, file.name);
    if (fields.engine_id) body.append("engine_id", fields.engine_id);
    if (fields.model) body.append("model", fields.model);
    if (fields.language) body.append("language", fields.language);
    if (fields.transcript_mode) body.append("transcript_mode", fields.transcript_mode);
    body.append("word_timestamps", String(fields.word_timestamps ?? true));

    const xhr = new XMLHttpRequest();
    xhr.open("POST", endpoint(baseUrl, "/api/v1/jobs"));
    if (apiKey) xhr.setRequestHeader("Authorization", `Bearer ${apiKey}`);
    xhr.responseType = "json";

    xhr.upload.onprogress = (event) => {
      if (!options.onProgress) return;
      options.onProgress(event.lengthComputable ? event.loaded / event.total : null);
    };
    xhr.onerror = () =>
      reject(new ApiError(0, "network_error", "No se pudo contactar con el backend"));
    xhr.onabort = () =>
      reject(new ApiError(0, "aborted", "La subida se canceló"));
    xhr.onload = () => {
      const payload = xhr.response as unknown;
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(payload as JobCreated);
        return;
      }
      reject(errorFromPayload(xhr.status, payload));
    };

    options.signal?.addEventListener("abort", () => xhr.abort(), { once: true });
    xhr.send(body);
  });
}
