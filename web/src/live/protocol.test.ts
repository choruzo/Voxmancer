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
