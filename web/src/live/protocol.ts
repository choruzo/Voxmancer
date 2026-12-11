import type { LiveSegment, LiveSubSegment } from "../lib/audio";

export type LiveStatus =
  | "idle"
  | "requesting"
  | "connecting"
  | "active"
  | "paused"
  | "stopping"
  | "completed"
  | "incomplete"
  | "error"
  | "disconnected";

export type LiveIntegrity = {
  status: "complete" | "incomplete";
  complete: boolean;
  expected_segments: number;
  completed_segments: number;
  empty_segments: number;
  failed_segments: number;
  missing_segments: number;
  pending_segments: number;
  frames_received: number;
  frames_accepted: number;
  frames_processed: number;
  frames_rejected: number;
  frames_duplicate: number;
  frames_lost: number;
  lost_audio_s: number;
  paused_audio_s: number;
  unknown_intervals: Array<{
    start_s: number;
    end_s: number;
    duration_s: number;
    reason: string;
  }>;
  unknown_interval_count: number;
  failures: Array<{ segment_id: number; reason: string }>;
};

export type LiveMetrics = {
  wall_s: number;
  inference_s: number;
  unique_audio_s: number;
  inferred_audio_s: number;
  reprocessed_audio_s: number;
  speech_audio_s: number;
  work_amplification: number | null;
  work_amplification_vs_speech: number | null;
  engine_rtf: number | null;
  rtf_unique: number | null;
  segment_lag_s: number;
  queue_latency_s: number;
  queue_latency_max_s: number;
  final_latency_s: number;
  final_latency_max_s: number;
  first_partial_from_session_s: number | null;
  first_partial_from_voice_s: number | null;
  inference_start_delay_s: number;
  inference_start_delay_max_s: number;
  inference_local_delay_s: number;
  inference_local_delay_max_s: number;
};

export type ServerEvent =
  | {
      type: "ready";
      protocol: string;
      version: number;
      session_id: string;
      config: Record<string, unknown>;
      limits: Record<string, unknown>;
      vad: Record<string, unknown>;
    }
  | {
      type: "state";
      state: string;
      vad: boolean;
      audio_clock_s: number;
      session_id: string;
    }
  | {
      type: "partial" | "final";
      segment_id: number;
      revision: number;
      text: string;
      start_s: number;
      end_s: number;
      segments: LiveSubSegment[];
    }
  | {
      type: "warning";
      code: string;
      message: string;
      details?: Record<string, unknown>;
    }
  | { type: "error"; code: string; message: string; fatal: boolean }
  | {
      type: "stats";
      audio_clock_s: number;
      frames_received: number;
      frames_accepted?: number;
      frames_processed?: number;
      frames_rejected: number;
      frames_duplicate?: number;
      frames_lost?: number;
      audio_received_s: number;
      audio_processed_s: number;
      buffer_s: number;
      segment_queue: number;
      partials: number;
      rtf_sustained: number | null;
      engine_rtf?: number | null;
      rtf_unique?: number | null;
      work_amplification?: number | null;
      wall_s?: number;
      inference_s?: number;
      unique_audio_s?: number;
      inferred_audio_s?: number;
      reprocessed_audio_s?: number;
      speech_audio_s?: number;
      work_amplification_vs_speech?: number | null;
      segment_lag_s?: number;
      queue_latency_s?: number;
      queue_latency_max_s?: number;
      final_latency_s?: number;
      final_latency_max_s?: number;
      first_partial_from_session_s?: number | null;
      first_partial_from_voice_s?: number | null;
      inference_start_delay_s?: number;
      inference_start_delay_max_s?: number;
      inference_local_delay_s?: number;
      inference_local_delay_max_s?: number;
    }
  | {
      type: "segment_dropped";
      segment_id: number;
      reason: string;
      recoverable: boolean;
    }
  | {
      type: "completed";
      session_id: string;
      text: string;
      segments: Array<{
        segment_id: number;
        revision: number;
        text: string;
        start_s: number;
        end_s: number;
        segments: LiveSubSegment[];
      }>;
      duration_s: number;
      frames_received: number;
      frames_accepted?: number;
      frames_processed?: number;
      frames_rejected: number;
      frames_duplicate?: number;
      frames_lost?: number;
      result_status?: "complete" | "incomplete";
      complete?: boolean;
      integrity?: LiveIntegrity;
      metrics?: LiveMetrics;
    }
  | { type: "pong"; id: number };

export type Notice = {
  code: string;
  message: string;
  at: number;
  severity: "warning" | "error";
};

export type LiveViewState = {
  status: LiveStatus;
  sessionId: string | null;
  vad: boolean;
  audioClock: number;
  partials: Record<number, LiveSegment>;
  finals: LiveSegment[];
  notices: Notice[];
  framesReceived: number;
  framesAccepted: number;
  framesProcessed: number;
  framesRejected: number;
  framesDuplicate: number;
  framesLost: number;
  audioReceived: number;
  bufferSeconds: number;
  rtfSustained: number | null;
  completedText: string;
  clientDropped: number;
  framesCaptured: number;
  framesSent: number;
  integrity: LiveIntegrity | null;
  metrics: LiveMetrics | null;
};

export const initialLiveState: LiveViewState = {
  status: "idle",
  sessionId: null,
  vad: false,
  audioClock: 0,
  partials: {},
  finals: [],
  notices: [],
  framesReceived: 0,
  framesAccepted: 0,
  framesProcessed: 0,
  framesRejected: 0,
  framesDuplicate: 0,
  framesLost: 0,
  audioReceived: 0,
  bufferSeconds: 0,
  rtfSustained: null,
  completedText: "",
  clientDropped: 0,
  framesCaptured: 0,
  framesSent: 0,
  integrity: null,
  metrics: null,
};

export type LiveAction =
  | { type: "reset" }
  | { type: "status"; status: LiveStatus }
  | { type: "notice"; code: string; message: string; severity?: "warning" | "error" }
  | { type: "client_dropped" }
  | { type: "frame_captured" }
  | { type: "frame_sent" }
  | { type: "server"; event: ServerEvent };

function toSegment(event: Extract<ServerEvent, { type: "partial" | "final" }>): LiveSegment {
  return {
    segmentId: event.segment_id,
    revision: event.revision,
    text: event.text,
    start: event.start_s,
    end: event.end_s,
    provisional: event.type === "partial",
    segments: event.segments ?? [],
  };
}

function upsertFinal(finals: LiveSegment[], segment: LiveSegment): LiveSegment[] {
  const existing = finals.findIndex((item) => item.segmentId === segment.segmentId);
  if (existing >= 0) {
    if (finals[existing].revision > segment.revision) return finals;
    const copy = finals.slice();
    copy[existing] = segment;
    return copy.sort((a, b) => a.start - b.start || a.segmentId - b.segmentId);
  }
  return [...finals, segment].sort((a, b) => a.start - b.start || a.segmentId - b.segmentId);
}

export function liveReducer(state: LiveViewState, action: LiveAction): LiveViewState {
  if (action.type === "reset") return initialLiveState;
  if (action.type === "status") return { ...state, status: action.status };
  if (action.type === "client_dropped") {
    return { ...state, clientDropped: state.clientDropped + 1 };
  }
  if (action.type === "frame_captured") {
    return { ...state, framesCaptured: state.framesCaptured + 1 };
  }
  if (action.type === "frame_sent") {
    return { ...state, framesSent: state.framesSent + 1 };
  }
  if (action.type === "notice") {
    const notice: Notice = {
      code: action.code,
      message: action.message,
      at: Date.now(),
      severity: action.severity ?? "warning",
    };
    return { ...state, notices: [...state.notices.slice(-9), notice] };
  }

  const event = action.event;
  switch (event.type) {
    case "ready":
      return { ...state, status: "active", sessionId: event.session_id };
    case "state":
      return {
        ...state,
        status:
          event.state === "paused"
            ? "paused"
            : event.state === "stopping"
              ? "stopping"
              : event.state === "failed"
                ? "error"
                : event.state === "cancelled"
                  ? "disconnected"
                  : event.state === "completed_incomplete"
                    ? "incomplete"
                    : "active",
        vad: event.vad,
        audioClock: event.audio_clock_s,
      };
    case "partial": {
      if (state.finals.some((item) => item.segmentId === event.segment_id)) return state;
      const current = state.partials[event.segment_id];
      if (current && current.revision >= event.revision) return state;
      return {
        ...state,
        partials: { ...state.partials, [event.segment_id]: toSegment(event) },
      };
    }
    case "final": {
      const partials = { ...state.partials };
      delete partials[event.segment_id];
      return { ...state, partials, finals: upsertFinal(state.finals, toSegment(event)) };
    }
    case "segment_dropped": {
      const partials = { ...state.partials };
      delete partials[event.segment_id];
      const notice: Notice = {
        code: "segment_dropped",
        message: `Segmento ${event.segment_id} perdido (${event.reason}); su texto provisional se ha retirado.`,
        at: Date.now(),
        severity: "warning",
      };
      return { ...state, partials, notices: [...state.notices.slice(-9), notice] };
    }
    case "completed": {
      let finals = state.finals;
      for (const item of event.segments) {
        finals = upsertFinal(finals, {
          segmentId: item.segment_id,
          revision: item.revision,
          text: item.text,
          start: item.start_s,
          end: item.end_s,
          provisional: false,
          segments: item.segments ?? [],
        });
      }
      const incomplete =
        event.complete === false ||
        event.result_status === "incomplete" ||
        event.integrity?.status === "incomplete";
      return {
        ...state,
        status: incomplete ? "incomplete" : "completed",
        partials: {},
        finals,
        audioClock: event.duration_s,
        completedText: event.text,
        framesReceived: event.frames_received,
        framesAccepted: event.frames_accepted ?? event.frames_received,
        framesRejected: event.frames_rejected,
        framesDuplicate: event.frames_duplicate ?? 0,
        framesLost: event.frames_lost ?? 0,
        integrity: event.integrity ?? null,
        metrics: event.metrics ?? null,
      };
    }
    case "stats":
      return {
        ...state,
        audioClock: event.audio_clock_s,
        framesReceived: event.frames_received,
        framesAccepted: event.frames_accepted ?? event.frames_received,
        framesProcessed: event.frames_processed ?? event.frames_received,
        framesRejected: event.frames_rejected,
        framesDuplicate: event.frames_duplicate ?? 0,
        framesLost: event.frames_lost ?? 0,
        audioReceived: event.audio_received_s,
        bufferSeconds: event.buffer_s,
        rtfSustained: event.rtf_sustained,
        metrics: {
          wall_s: event.wall_s ?? 0,
          inference_s: event.inference_s ?? 0,
          unique_audio_s: event.unique_audio_s ?? 0,
          inferred_audio_s: event.inferred_audio_s ?? 0,
          reprocessed_audio_s: event.reprocessed_audio_s ?? 0,
          speech_audio_s: event.speech_audio_s ?? 0,
          work_amplification: event.work_amplification ?? null,
          work_amplification_vs_speech: event.work_amplification_vs_speech ?? null,
          engine_rtf: event.engine_rtf ?? event.rtf_sustained,
          rtf_unique: event.rtf_unique ?? null,
          segment_lag_s: event.segment_lag_s ?? 0,
          queue_latency_s: event.queue_latency_s ?? 0,
          queue_latency_max_s: event.queue_latency_max_s ?? 0,
          final_latency_s: event.final_latency_s ?? 0,
          final_latency_max_s: event.final_latency_max_s ?? 0,
          first_partial_from_session_s: event.first_partial_from_session_s ?? null,
          first_partial_from_voice_s: event.first_partial_from_voice_s ?? null,
          inference_start_delay_s: event.inference_start_delay_s ?? 0,
          inference_start_delay_max_s: event.inference_start_delay_max_s ?? 0,
          inference_local_delay_s: event.inference_local_delay_s ?? 0,
          inference_local_delay_max_s: event.inference_local_delay_max_s ?? 0,
        },
      };
    case "warning": {
      const notice: Notice = {
        code: event.code,
        message: event.message,
        at: Date.now(),
        severity: "warning",
      };
      return { ...state, notices: [...state.notices.slice(-9), notice] };
    }
    case "error": {
      const notice: Notice = {
        code: event.code,
        message: event.message,
        at: Date.now(),
        severity: "error",
      };
      return {
        ...state,
        status: event.fatal && state.status !== "completed" ? "error" : state.status,
        notices: [...state.notices.slice(-9), notice],
      };
    }
    case "pong":
      return state;
    default:
      return state;
  }
}
