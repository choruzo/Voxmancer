"""VAD-driven segmentation with bounded, explicit buffers.

The segmenter consumes 20 ms frames and emits closed speech segments. It keeps
a short pre-roll so onset confirmation does not lose the first syllables, a
post-roll so the last syllable is not cut, and a hard maximum segment length to
respect the model's input chunk limit.
"""

from __future__ import annotations

import math
import time
from collections import deque
from dataclasses import dataclass, field

from voxmancer.live.pcm import SAMPLE_RATE, VAD_FRAME_MS
from voxmancer.live.vad import Vad


@dataclass(frozen=True)
class SegmenterConfig:
    frame_ms: int = VAD_FRAME_MS
    pre_roll_ms: int = 300
    post_roll_ms: int = 300
    min_speech_ms: int = 120
    min_silence_ms: int = 500
    max_segment_s: float = 25.0

    def __post_init__(self) -> None:
        if self.frame_ms <= 0 or self.frame_ms % VAD_FRAME_MS:
            raise ValueError("frame_ms must be a positive multiple of 20")
        if self.pre_roll_ms < 0 or self.post_roll_ms < 0:
            raise ValueError("pre/post roll must be >= 0")
        if self.min_speech_ms <= 0 or self.min_silence_ms <= 0:
            raise ValueError("speech/silence minima must be positive")
        if self.max_segment_s <= 0:
            raise ValueError("max_segment_s must be positive")

    @property
    def frame_samples(self) -> int:
        return SAMPLE_RATE * self.frame_ms // 1000

    @property
    def frame_bytes(self) -> int:
        return self.frame_samples * 2

    @property
    def pre_roll_frames(self) -> int:
        return max(0, math.ceil(self.pre_roll_ms / self.frame_ms))

    @property
    def post_roll_frames(self) -> int:
        return max(0, math.ceil(self.post_roll_ms / self.frame_ms))

    @property
    def min_speech_frames(self) -> int:
        return max(1, math.ceil(self.min_speech_ms / self.frame_ms))

    @property
    def min_silence_frames(self) -> int:
        return max(1, math.ceil(self.min_silence_ms / self.frame_ms))

    @property
    def max_segment_frames(self) -> int:
        return max(1, math.floor(self.max_segment_s * 1000 / self.frame_ms))


@dataclass(frozen=True)
class SegmentAudio:
    segment_id: int
    start_sample: int
    pcm: bytes
    closed_at: float = 0.0

    @property
    def start_s(self) -> float:
        return self.start_sample / SAMPLE_RATE

    @property
    def duration_s(self) -> float:
        return (len(self.pcm) // 2) / SAMPLE_RATE

    @property
    def end_s(self) -> float:
        return self.start_s + self.duration_s


@dataclass(frozen=True)
class VadChanged:
    speech: bool


@dataclass(frozen=True)
class SegmentClosed:
    audio: SegmentAudio


SegmenterEvent = VadChanged | SegmentClosed


@dataclass
class _Frame:
    start_sample: int
    pcm: bytes


@dataclass
class Segmenter:
    config: SegmenterConfig
    vad: Vad
    _pre: deque[bytes] = field(init=False)
    _run: list[bytes] = field(init=False, default_factory=list)
    _run_start: int = field(init=False, default=0)
    _in_speech: bool = field(init=False, default=False)
    _continuation: bool = field(init=False, default=False)
    _seg: list[_Frame] = field(init=False, default_factory=list)
    _last_speech_end: int = field(init=False, default=0)
    _silence_frames: int = field(init=False, default=0)
    _pos: int = field(init=False, default=0)
    _pending: bytes = field(init=False, default=b"")
    _next_segment_id: int = field(init=False, default=1)

    def __post_init__(self) -> None:
        self._pre = deque(maxlen=self.config.pre_roll_frames)

    @property
    def in_speech(self) -> bool:
        return self._in_speech

    @property
    def audio_clock_s(self) -> float:
        return self._pos / SAMPLE_RATE

    @property
    def pending_frames(self) -> int:
        return len(self._seg)

    def feed(self, pcm: bytes, *, closed_at: float | None = None) -> list[SegmenterEvent]:
        """Consume PCM and return VAD/segment events.

        ``pcm`` may contain any number of whole 20 ms frames. A trailing partial
        frame is buffered until the next call; the protocol never sends one, but
        tests and future adapters might.
        """
        events: list[SegmenterEvent] = []
        data = self._pending + pcm
        frame_bytes = self.config.frame_bytes
        offset = 0
        while len(data) - offset >= frame_bytes:
            frame = data[offset : offset + frame_bytes]
            offset += frame_bytes
            self._process_frame(frame, closed_at=closed_at, events=events)
        self._pending = data[offset:]
        return events

    def _process_frame(
        self,
        frame: bytes,
        *,
        closed_at: float | None,
        events: list[SegmenterEvent],
    ) -> None:
        start = self._pos
        end = start + self.config.frame_samples
        self._pos = end
        decision = self.vad.decide(frame)

        if not self._in_speech:
            if decision.speech:
                if self._continuation:
                    self._start_segment(start, [frame], events=events, continuation=True)
                    return
                if not self._run:
                    self._run_start = start
                self._run.append(frame)
                if len(self._run) >= self.config.min_speech_frames:
                    self._start_segment(
                        start,
                        list(self._pre) + self._run,
                        events=events,
                        continuation=False,
                    )
                return
            self._run.clear()
            self._continuation = False
            self._append_pre(frame)
            return

        self._seg.append(_Frame(start_sample=start, pcm=frame))
        if decision.speech:
            self._last_speech_end = end
            self._silence_frames = 0
        else:
            self._silence_frames += 1

        if self._silence_frames >= self.config.min_silence_frames:
            close_end = min(
                self._last_speech_end + self.config.post_roll_frames * self.config.frame_samples,
                end,
            )
            self._close_segment(close_end, closed_at=closed_at, events=events, emit_vad=False)
            events.append(VadChanged(False))
            return

        if (
            end - self._seg_start_sample()
            >= self.config.max_segment_frames * self.config.frame_samples
        ):
            self._close_segment(end, closed_at=closed_at, events=events, emit_vad=False)
            if decision.speech:
                self._continuation = True
            else:
                events.append(VadChanged(False))

    def _seg_start_sample(self) -> int:
        return self._seg[0].start_sample if self._seg else self._pos

    def _start_segment(
        self,
        current_start: int,
        frames: list[bytes],
        *,
        events: list[SegmenterEvent],
        continuation: bool,
    ) -> None:
        if not frames:
            return
        frames = frames[-max(1, len(frames)) :]
        seg_start = current_start - (len(frames) - 1) * self.config.frame_samples
        self._seg = [
            _Frame(start_sample=seg_start + index * self.config.frame_samples, pcm=frame)
            for index, frame in enumerate(frames)
        ]
        self._in_speech = True
        self._continuation = False
        self._run.clear()
        self._pre.clear()
        self._last_speech_end = current_start + self.config.frame_samples
        self._silence_frames = 0
        if not continuation:
            events.append(VadChanged(True))

    def _close_segment(
        self,
        end_sample: int,
        *,
        closed_at: float | None,
        events: list[SegmenterEvent],
        emit_vad: bool,
    ) -> None:
        if not self._seg:
            self._reset_segment()
            return
        end_sample = max(end_sample, self._seg[0].start_sample + self.config.frame_samples)
        kept = [frame for frame in self._seg if frame.start_sample < end_sample]
        extra = [frame for frame in self._seg if frame.start_sample >= end_sample]
        if kept:
            start_sample = kept[0].start_sample
            pcm = b"".join(frame.pcm for frame in kept)
            events.append(
                SegmentClosed(
                    SegmentAudio(
                        segment_id=self._next_segment_id,
                        start_sample=start_sample,
                        pcm=pcm,
                        closed_at=time.monotonic() if closed_at is None else closed_at,
                    )
                )
            )
            self._next_segment_id += 1
        self._reset_segment()
        for frame in extra:
            self._append_pre(frame.pcm)
        if emit_vad:
            events.append(VadChanged(False))

    def flush(self, *, closed_at: float | None = None) -> list[SegmenterEvent]:
        """Close the active segment, if any, without waiting for silence."""
        events: list[SegmenterEvent] = []
        if self._in_speech and self._seg:
            end = self._seg[-1].start_sample + self.config.frame_samples
            self._close_segment(end, closed_at=closed_at, events=events, emit_vad=True)
        else:
            self._reset_segment()
        self._run.clear()
        self._pending = b""
        return events

    def advance(self, samples: int) -> None:
        """Move the audio clock forward over audio that was not received.

        Used for sequence gaps and for audio intentionally not sent while the
        session is paused. The caller flushes/closes the active segment first;
        after advancing, pre-roll and partial frames are discarded so audio
        across the unknown interval is never concatenated.
        """
        if samples <= 0:
            return
        self._pos += samples
        self._pending = b""
        self._pre.clear()
        self._run.clear()
        if self._in_speech:
            self._reset_segment()

    def current_audio(self) -> SegmentAudio | None:
        """Snapshot of the active segment for a partial decode."""
        if not self._in_speech or not self._seg:
            return None
        pcm = b"".join(frame.pcm for frame in self._seg)
        return SegmentAudio(
            segment_id=self._next_segment_id,
            start_sample=self._seg[0].start_sample,
            pcm=pcm,
            closed_at=time.monotonic(),
        )

    def reset(self) -> None:
        self.vad.reset()
        self._pre.clear()
        self._run.clear()
        self._seg.clear()
        self._in_speech = False
        self._continuation = False
        self._silence_frames = 0
        self._last_speech_end = 0
        self._pos = 0
        self._pending = b""
        self._next_segment_id = 1

    def _reset_segment(self) -> None:
        self._seg.clear()
        self._in_speech = False
        self._continuation = False
        self._silence_frames = 0
        self._last_speech_end = 0

    def _append_pre(self, frame: bytes) -> None:
        if self.config.pre_roll_frames:
            self._pre.append(frame)


__all__ = [
    "SegmentAudio",
    "SegmentClosed",
    "Segmenter",
    "SegmenterConfig",
    "SegmenterEvent",
    "VadChanged",
]
