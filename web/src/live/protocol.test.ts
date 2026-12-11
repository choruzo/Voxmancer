import { describe, expect, it } from "vitest";

import { initialLiveState, liveReducer, type ServerEvent } from "./protocol";

const partial = (revision: number, text: string): ServerEvent => ({
  type: "partial",
  segment_id: 4,
  revision,
  text,
  start_s: 1,
  end_s: 3,
  segments: [],
});

const final = (revision: number, text: string): ServerEvent => ({
  type: "final",
  segment_id: 4,
  revision,
  text,
  start_s: 1,
  end_s: 3,
  segments: [],
});

describe("liveReducer", () => {
  it("marks the session active on ready", () => {
    const state = liveReducer(initialLiveState, {
      type: "server",
      event: {
        type: "ready",
        protocol: "voxmancer.live",
        version: 1,
        session_id: "abc",
        config: {},
        limits: {},
        vad: {},
      },
    });
    expect(state.status).toBe("active");
    expect(state.sessionId).toBe("abc");
  });

  it("replaces partials by revision", () => {
    let state = liveReducer(initialLiveState, { type: "server", event: partial(1, "hola") });
    state = liveReducer(state, { type: "server", event: partial(2, "hola mundo") });
    state = liveReducer(state, { type: "server", event: partial(1, "viejo") });
    expect(state.partials[4].text).toBe("hola mundo");
    expect(state.partials[4].revision).toBe(2);
  });

  it("final replaces the partial and is immutable", () => {
    let state = liveReducer(initialLiveState, { type: "server", event: partial(2, "hola") });
    state = liveReducer(state, { type: "server", event: final(3, "hola mundo") });
    expect(state.partials[4]).toBeUndefined();
    expect(state.finals).toHaveLength(1);
    expect(state.finals[0].text).toBe("hola mundo");
    state = liveReducer(state, { type: "server", event: final(2, "viejo") });
    expect(state.finals[0].text).toBe("hola mundo");
  });

  it("ignores partials after a final", () => {
    let state = liveReducer(initialLiveState, { type: "server", event: final(1, "cerrado") });
    state = liveReducer(state, { type: "server", event: partial(2, "tarde") });
    expect(state.partials[4]).toBeUndefined();
  });

  it("merges completed segments and text", () => {
    const state = liveReducer(initialLiveState, {
      type: "server",
      event: {
        type: "completed",
        session_id: "abc",
        text: "hola mundo",
        segments: [
          { segment_id: 4, revision: 1, text: "hola mundo", start_s: 1, end_s: 3, segments: [] },
        ],
        duration_s: 3,
        frames_received: 30,
        frames_rejected: 0,
      },
    });
    expect(state.status).toBe("completed");
    expect(state.finals).toHaveLength(1);
    expect(state.completedText).toBe("hola mundo");
    expect(state.framesReceived).toBe(30);
  });

  it("drops the stale partial when a definitive segment is lost", () => {
    let state = liveReducer(initialLiveState, { type: "server", event: partial(2, "hola") });
    state = liveReducer(state, {
      type: "server",
      event: { type: "segment_dropped", segment_id: 4, reason: "timeout", recoverable: false },
    });
    expect(state.partials[4]).toBeUndefined();
    expect(state.notices.at(-1)?.code).toBe("segment_dropped");
  });

  it("marks a completed event with losses as incomplete", () => {
    const state = liveReducer(initialLiveState, {
      type: "server",
      event: {
        type: "completed",
        session_id: "abc",
        text: "hola",
        segments: [],
        duration_s: 2,
        frames_received: 20,
        frames_rejected: 0,
        complete: false,
        result_status: "incomplete",
        integrity: {
          status: "incomplete",
          complete: false,
          expected_segments: 2,
          completed_segments: 1,
          empty_segments: 0,
          failed_segments: 1,
          missing_segments: 0,
          pending_segments: 0,
          frames_received: 20,
          frames_accepted: 20,
          frames_processed: 20,
          frames_rejected: 0,
          frames_duplicate: 0,
          frames_lost: 0,
          lost_audio_s: 0,
          paused_audio_s: 0,
          unknown_intervals: [],
          unknown_interval_count: 0,
          failures: [{ segment_id: 2, reason: "timeout" }],
        },
      },
    });
    expect(state.status).toBe("incomplete");
    expect(state.integrity?.failed_segments).toBe(1);
  });

  it("counts captured, sent and locally dropped frames", () => {
    let state = liveReducer(initialLiveState, { type: "frame_captured" });
    state = liveReducer(state, { type: "frame_captured" });
    state = liveReducer(state, { type: "frame_sent" });
    state = liveReducer(state, { type: "client_dropped" });
    expect(state.framesCaptured).toBe(2);
    expect(state.framesSent).toBe(1);
    expect(state.clientDropped).toBe(1);
  });

  it("records warnings and fatal errors", () => {
    let state = liveReducer(initialLiveState, {
      type: "server",
      event: { type: "warning", code: "sequence_gap", message: "gap" },
    });
    expect(state.notices[0].severity).toBe("warning");
    state = liveReducer(state, {
      type: "server",
      event: { type: "error", code: "overloaded", message: "too slow", fatal: true },
    });
    expect(state.status).toBe("error");
    expect(state.notices.at(-1)?.severity).toBe("error");
  });

  it("updates stats", () => {
    const state = liveReducer(initialLiveState, {
      type: "server",
      event: {
        type: "stats",
        audio_clock_s: 12,
        frames_received: 120,
        frames_rejected: 3,
        audio_received_s: 12,
        audio_processed_s: 11.8,
        buffer_s: 0.2,
        segment_queue: 1,
        partials: 4,
        rtf_sustained: 0.25,
      },
    });
    expect(state.framesReceived).toBe(120);
    expect(state.framesRejected).toBe(3);
    expect(state.rtfSustained).toBe(0.25);
  });
});
