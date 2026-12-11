/**
 * Audio helpers for Voxmancer Live.
 *
 * The wire format is 16 kHz mono signed 16-bit little-endian. A binary frame
 * is an 8-byte header (uint32 sequence, uint32 flags) followed by PCM.
 */

export const SAMPLE_RATE = 16_000;
export const FRAME_HEADER_BYTES = 8;
export const VAD_FRAME_SAMPLES = 320;
export const MAX_LOCAL_RECORDING_SECONDS = 600;
export const MAX_LOCAL_RECORDING_BYTES = 64 * 1024 * 1024;

export type ExportIntegrity = {
  status: "complete" | "incomplete";
  expected_segments: number;
  completed_segments: number;
  empty_segments: number;
  failed_segments: number;
  missing_segments: number;
  frames_rejected: number;
  frames_lost: number;
  lost_audio_s: number;
} | null;

export class StreamingResampler {
  private position = 0;
  private previous = 0;

  constructor(private readonly outputRate = SAMPLE_RATE) {}

  process(input: Float32Array, inputRate: number): Float32Array {
    if (input.length === 0) return new Float32Array(0);
    if (inputRate === this.outputRate) {
      this.previous = input[input.length - 1] ?? 0;
      this.position = 0;
      return input.slice();
    }
    const step = inputRate / this.outputRate;
    const output: number[] = [];
    let position = this.position;
    while (position < input.length) {
      const index = Math.floor(position);
      const fraction = position - index;
      const left = index < 0 ? this.previous : input[index];
      const right =
        index + 1 < input.length ? input[Math.max(0, index + 1)] : (input[index] ?? left);
      output.push(left + (right - left) * fraction);
      position += step;
    }
    this.position = position - input.length;
    this.previous = input[input.length - 1] ?? this.previous;
    return Float32Array.from(output);
  }

  reset(): void {
    this.position = 0;
    this.previous = 0;
  }
}

export function floatToInt16(input: Float32Array): Int16Array {
  const output = new Int16Array(input.length);
  for (let index = 0; index < input.length; index += 1) {
    const value = Math.max(-1, Math.min(1, input[index] ?? 0));
    output[index] = Math.round(value * 32767);
  }
  return output;
}

export function encodeFrame(sequence: number, pcm: Int16Array): ArrayBuffer {
  const buffer = new ArrayBuffer(FRAME_HEADER_BYTES + pcm.length * 2);
  const view = new DataView(buffer);
  view.setUint32(0, sequence >>> 0, true);
  view.setUint32(4, 0, true);
  for (let index = 0; index < pcm.length; index += 1) {
    view.setInt16(FRAME_HEADER_BYTES + index * 2, pcm[index] ?? 0, true);
  }
  return buffer;
}

export function rmsLevel(pcm: Int16Array): number {
  if (pcm.length === 0) return 0;
  let energy = 0;
  for (let index = 0; index < pcm.length; index += 1) {
    const sample = (pcm[index] ?? 0) / 32768;
    energy += sample * sample;
  }
  return Math.min(1, Math.sqrt(energy / pcm.length) * 4);
}

export function formatClock(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const minutes = Math.floor(total / 60);
  const rest = total % 60;
  return `${String(minutes).padStart(2, "0")}:${String(rest).padStart(2, "0")}`;
}

export function formatTimestamp(seconds: number, separator: "," | "." = ","): string {
  const total = Math.max(0, seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const whole = Math.floor(total % 60);
  const millis = Math.round((total - Math.floor(total)) * 1000);
  return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(
    whole,
  ).padStart(2, "0")}${separator}${String(millis).padStart(3, "0")}`;
}

export function encodeWav(chunks: Int16Array[]): Blob {
  const dataBytes = chunks.reduce((total, chunk) => total + chunk.length * 2, 0);
  const buffer = new ArrayBuffer(44 + dataBytes);
  const view = new DataView(buffer);
  const writeAscii = (offset: number, text: string) => {
    for (let index = 0; index < text.length; index += 1) {
      view.setUint8(offset + index, text.charCodeAt(index));
    }
  };
  writeAscii(0, "RIFF");
  view.setUint32(4, 36 + dataBytes, true);
  writeAscii(8, "WAVE");
  writeAscii(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, SAMPLE_RATE, true);
  view.setUint32(28, SAMPLE_RATE * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeAscii(36, "data");
  view.setUint32(40, dataBytes, true);
  let offset = 44;
  for (const chunk of chunks) {
    for (let index = 0; index < chunk.length; index += 1) {
      view.setInt16(offset, chunk[index] ?? 0, true);
      offset += 2;
    }
  }
  return new Blob([buffer], { type: "audio/wav" });
}

type CaptureOptions = {
  frameMs?: number;
  onFrame: (pcm: Int16Array) => void;
  onLevel: (level: number) => void;
  onError?: (error: Error) => void;
};

/**
 * Captures a MediaStream with an AudioWorklet, resamples to 16 kHz and emits
 * fixed-size int16 frames. The worklet is a static asset so it can be loaded
 * without a bundler-specific URL.
 */
export class PcmCapture {
  private context: AudioContext | null = null;
  private source: MediaStreamAudioSourceNode | null = null;
  private node: AudioWorkletNode | null = null;
  private readonly resampler = new StreamingResampler();
  private readonly frameSamples: number;
  private pending: number[] = [];
  private stopped = false;

  constructor(private readonly options: CaptureOptions) {
    this.frameSamples = (SAMPLE_RATE * (options.frameMs ?? 100)) / 1000;
  }

  async start(stream: MediaStream): Promise<void> {
    const AudioContextCtor =
      window.AudioContext ??
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioContextCtor) throw new Error("Este navegador no soporta AudioContext.");
    const context = new AudioContextCtor();
    this.context = context;
    if (!context.audioWorklet) {
      await context.close();
      throw new Error("Este navegador no soporta AudioWorklet; no se puede capturar en directo.");
    }
    const moduleUrl = `${import.meta.env.BASE_URL}live-capture.worklet.js`;
    await context.audioWorklet.addModule(moduleUrl);
    this.source = context.createMediaStreamSource(stream);
    this.node = new AudioWorkletNode(context, "live-capture", {
      numberOfInputs: 1,
      numberOfOutputs: 0,
      channelCount: 1,
    });
    this.node.port.onmessage = (event: MessageEvent<Float32Array>) => {
      this.handleChunk(event.data);
    };
    this.source.connect(this.node);
    await context.resume();
  }

  private handleChunk(chunk: Float32Array): void {
    if (this.stopped || !this.context) return;
    const resampled = this.resampler.process(chunk, this.context.sampleRate);
    for (let index = 0; index < resampled.length; index += 1) {
      this.pending.push(resampled[index] ?? 0);
    }
    this.options.onLevel(rmsLevel(floatToInt16(resampled)));
    while (this.pending.length >= this.frameSamples) {
      const slice = this.pending.slice(0, this.frameSamples);
      this.pending = this.pending.slice(this.frameSamples);
      const float = Float32Array.from(slice);
      this.options.onFrame(floatToInt16(float));
    }
  }

  stop(): void {
    if (this.stopped) return;
    this.stopped = true;
    // Pad the last partial frame with silence so no captured audio is lost.
    if (this.pending.length > 0 && this.pending.length < this.frameSamples) {
      const padded = new Array<number>(this.frameSamples).fill(0);
      for (let index = 0; index < this.pending.length; index += 1) {
        padded[index] = this.pending[index] ?? 0;
      }
      this.options.onFrame(floatToInt16(Float32Array.from(padded)));
    }
    this.pending = [];
    this.node?.port.close();
    this.node?.disconnect();
    this.source?.disconnect();
    void this.context?.close();
    this.node = null;
    this.source = null;
    this.context = null;
  }
}

export type LiveSubSegment = {
  index: number;
  start: number;
  end: number;
  text: string;
  words: Array<{ text: string; start: number; end: number }>;
};

export type LiveSegment = {
  segmentId: number;
  revision: number;
  text: string;
  start: number;
  end: number;
  provisional: boolean;
  segments: LiveSubSegment[];
};

function integrityHeader(integrity: ExportIntegrity): string {
  if (!integrity || integrity.status === "complete") return "";
  return (
    "INCOMPLETE TRANSCRIPT: " +
    `${integrity.completed_segments}/${integrity.expected_segments} segments, ` +
    `${integrity.failed_segments} failed, ${integrity.empty_segments} empty, ` +
    `${integrity.missing_segments} missing, ${integrity.frames_lost} lost frames, ` +
    `${integrity.lost_audio_s.toFixed(1)} s lost audio`
  );
}

export function segmentsToSrt(
  segments: LiveSegment[],
  integrity: ExportIntegrity = null,
): string {
  const body = segments
    .map((segment, index) => {
      const lines = segment.segments.length
        ? segment.segments.map((sub) => sub.text.trim()).filter(Boolean)
        : [segment.text.trim()];
      return `${index + 1}\n${formatTimestamp(segment.start)} --> ${formatTimestamp(
        segment.end,
      )}\n${lines.join(" ")}\n`;
    })
    .join("\n");
  const header = integrityHeader(integrity);
  return header ? `NOTE ${header}\n\n${body}` : body;
}

export function segmentsToTxt(
  segments: LiveSegment[],
  integrity: ExportIntegrity = null,
): string {
  const body = segments
    .map((segment) => `[${formatClock(segment.start)}] ${segment.text.trim()}`)
    .join("\n");
  const header = integrityHeader(integrity);
  return header ? `# ${header}\n\n${body}` : body;
}
