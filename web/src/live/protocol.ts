import type { LiveSegment, LiveSubSegment } from "../lib/audio";

export type LiveStatus =
  | "idle"
  | "requesting"
  | "connecting"
  | "active"
  | "paused"
  | "stopping"
  | "completed"
  | "error"
  | "disconnected";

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
      frames_rejected: number;
      audio_received_s: number;
      audio_processed_s: number;
      buffer_s: number;
      segment_queue: number;
      partials: number;
      rtf_sustained: number | null;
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
      frames_rejected: number;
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
  framesRejected: number;
  audioReceived: number;
  bufferSeconds: number;
  rtfSustained: number | null;
  completedText: string;
  clientDropped: number;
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
  framesRejected: 0,
  audioReceived: 0,
  bufferSeconds: 0,
  rtfSustained: null,
  completedText: "",
  clientDropped: 0,
};

export type LiveAction =
  | { type: "reset" }
  | { type: "status"; status: LiveStatus }
  | { type: "notice"; code: string; message: string; severity?: "warning" | "error" }
  | { type: "client_dropped" }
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
        status: event.state === "paused" ? "paused" : event.state === "stopping" ? "stopping" : "active",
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
      return {
        ...state,
        status: "completed",
        partials: {},
        finals,
        audioClock: event.duration_s,
        completedText: event.text,
        framesReceived: event.frames_received,
        framesRejected: event.frames_rejected,
      };
    }
    case "stats":
      return {
        ...state,
        audioClock: event.audio_clock_s,
        framesReceived: event.frames_received,
        framesRejected: event.frames_rejected,
        audioReceived: event.audio_received_s,
        bufferSeconds: event.buffer_s,
        rtfSustained: event.rtf_sustained,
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
