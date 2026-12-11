import { describe, expect, it } from "vitest";

import {
  FRAME_HEADER_BYTES,
  StreamingResampler,
  encodeFrame,
  encodeWav,
  floatToInt16,
  formatClock,
  formatTimestamp,
  rmsLevel,
  segmentsToSrt,
  segmentsToTxt,
  type LiveSegment,
} from "./audio";

function sine(seconds: number, rate: number, frequency = 440): Float32Array {
  const output = new Float32Array(Math.floor(seconds * rate));
  for (let index = 0; index < output.length; index += 1) {
    output[index] = 0.2 * Math.sin((2 * Math.PI * frequency * index) / rate);
  }
  return output;
}

describe("StreamingResampler", () => {
  it("resamples 48 kHz to 16 kHz with the right length", () => {
    const resampler = new StreamingResampler();
    const output = resampler.process(sine(1, 48_000), 48_000);
    expect(output.length).toBeGreaterThanOrEqual(15_999);
    expect(output.length).toBeLessThanOrEqual(16_001);
    expect(Math.max(...output)).toBeGreaterThan(0.1);
  });

  it("keeps 16 kHz input unchanged", () => {
    const input = sine(0.1, 16_000);
    const output = new StreamingResampler().process(input, 16_000);
    expect(output.length).toBe(input.length);
    expect(output[100]).toBeCloseTo(input[100], 5);
  });

  it("continues phase across chunks", () => {
    const resampler = new StreamingResampler();
    const first = sine(0.5, 44_100);
    const second = sine(0.5, 44_100);
    const total = resampler.process(first, 44_100).length + resampler.process(second, 44_100).length;
    expect(total).toBeGreaterThanOrEqual(15_990);
    expect(total).toBeLessThanOrEqual(16_010);
  });
});

describe("PCM conversion", () => {
  it("clamps to int16", () => {
    const input = Float32Array.from([-2, -1, 0, 1, 2]);
    const output = floatToInt16(input);
    expect(Array.from(output)).toEqual([-32767, -32767, 0, 32767, 32767]);
  });

  it("encodes a little-endian header", () => {
    const pcm = Int16Array.from([1, -2, 300]);
    const buffer = encodeFrame(7, pcm);
    const view = new DataView(buffer);
    expect(buffer.byteLength).toBe(FRAME_HEADER_BYTES + pcm.length * 2);
    expect(view.getUint32(0, true)).toBe(7);
    expect(view.getUint32(4, true)).toBe(0);
    expect(view.getInt16(8, true)).toBe(1);
    expect(view.getInt16(10, true)).toBe(-2);
    expect(view.getInt16(12, true)).toBe(300);
  });

  it("measures silence and tone", () => {
    expect(rmsLevel(new Int16Array(320))).toBe(0);
    expect(rmsLevel(floatToInt16(sine(0.02, 16_000)))).toBeGreaterThan(0);
  });
});

describe("exports", () => {
  const segments: LiveSegment[] = [
    {
      segmentId: 1,
      revision: 2,
      text: "hola mundo",
      start: 1.25,
      end: 3.5,
      provisional: false,
      segments: [
        {
          index: 0,
          start: 1.25,
          end: 3.5,
          text: "hola mundo",
          words: [],
        },
      ],
    },
  ];

  it("formats clocks and timestamps", () => {
    expect(formatClock(65)).toBe("01:05");
    expect(formatTimestamp(1.25, ".")).toBe("00:00:01.250");
  });

  it("builds SRT and TXT", () => {
    const srt = segmentsToSrt(segments);
    expect(srt).toContain("00:00:01,250 --> 00:00:03,500");
    expect(srt).toContain("hola mundo");
    expect(segmentsToTxt(segments)).toContain("[00:01] hola mundo");
  });

  it("marks incomplete exports explicitly", () => {
    const integrity = {
      status: "incomplete" as const,
      expected_segments: 2,
      completed_segments: 1,
      empty_segments: 0,
      failed_segments: 1,
      missing_segments: 0,
      frames_rejected: 0,
      frames_lost: 3,
      lost_audio_s: 0.3,
    };
    expect(segmentsToTxt(segments, integrity)).toContain("INCOMPLETE TRANSCRIPT");
    expect(segmentsToSrt(segments, integrity)).toContain("INCOMPLETE TRANSCRIPT");
    expect(segmentsToTxt(segments, null)).not.toContain("INCOMPLETE");
  });

  it("writes a WAV header", async () => {
    const blob = encodeWav([Int16Array.from([0, 1, -1])]);
    const bytes = new Uint8Array(await blob.arrayBuffer());
    expect(new TextDecoder().decode(bytes.slice(0, 4))).toBe("RIFF");
    expect(new TextDecoder().decode(bytes.slice(8, 12))).toBe("WAVE");
    expect(bytes.length).toBe(44 + 6);
  });
});
