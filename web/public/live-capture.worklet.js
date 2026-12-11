/**
 * Batches the audio graph's 128-sample blocks into ~85 ms chunks so the main
 * thread does not receive 375 messages per second. The main thread resamples
 * to 16 kHz and builds the protocol frames.
 */
class LiveCaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    // ~80 ms at the context rate, so a 16 kHz context is not forced to wait
    // for 256 ms while a 48 kHz context still sends reasonably sized chunks.
    this.buffer = new Float32Array(Math.max(1024, Math.round(sampleRate * 0.08)));
    this.offset = 0;
  }

  process(inputs) {
    const channels = inputs[0];
    const left = channels && channels[0];
    if (!left) return true;
    const right = channels[1] || left;
    let read = 0;
    while (read < left.length) {
      const room = this.buffer.length - this.offset;
      const take = Math.min(room, left.length - read);
      for (let index = 0; index < take; index += 1) {
        // Downmix stereo sources instead of silently dropping the right channel.
        this.buffer[this.offset + index] = (left[read + index] + right[read + index]) * 0.5;
      }
      this.offset += take;
      read += take;
      if (this.offset === this.buffer.length) {
        const chunk = this.buffer.slice(0, this.offset);
        this.port.postMessage(chunk, [chunk.buffer]);
        this.offset = 0;
      }
    }
    return true;
  }
}

registerProcessor("live-capture", LiveCaptureProcessor);
