"""Voice activity detection.

The production baseline is a small energy detector with an adaptive noise
floor. It has no dependencies, is deterministic and costs a fraction of the
engine time. Silero VAD is evaluated in ADR 0017 and can be plugged in through
the ``Vad`` protocol without changing the segmenter.
"""

from __future__ import annotations

import math
import sys
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from voxmancer.live.pcm import SAMPLE_RATE, VAD_FRAME_BYTES, VAD_FRAME_SAMPLES


@dataclass(frozen=True)
class VadDecision:
    speech: bool
    rms: float
    threshold: float


class Vad(Protocol):
    def reset(self) -> None: ...

    def decide(self, frame: bytes) -> VadDecision: ...


class EnergyVad:
    """RMS threshold with a slowly adapting noise floor.

    The threshold is the larger of the configured absolute floor and a multiple
    of the estimated noise floor. The noise floor only follows non-speech
    frames, so a long utterance does not raise it.
    """

    def __init__(
        self,
        *,
        threshold: float = 0.006,
        noise_floor: float = 0.0025,
        noise_ratio: float = 3.0,
        adaptation: float = 0.02,
    ) -> None:
        if not 0 < threshold <= 1:
            raise ValueError("threshold must be in (0, 1]")
        if noise_floor < 0:
            raise ValueError("noise_floor must be >= 0")
        if noise_ratio <= 1:
            raise ValueError("noise_ratio must be > 1")
        if not 0 < adaptation <= 1:
            raise ValueError("adaptation must be in (0, 1]")
        self.threshold = threshold
        self.initial_noise_floor = noise_floor
        self.noise_ratio = noise_ratio
        self.adaptation = adaptation
        self.noise_floor = noise_floor

    def reset(self) -> None:
        self.noise_floor = self.initial_noise_floor

    def decide(self, frame: bytes) -> VadDecision:
        if len(frame) != VAD_FRAME_BYTES:
            raise ValueError(f"expected {VAD_FRAME_BYTES} bytes, got {len(frame)}")
        samples = array("h")
        samples.frombytes(frame)
        if sys.byteorder != "little":
            samples.byteswap()
        if len(samples) != VAD_FRAME_SAMPLES:
            raise ValueError("frame has the wrong number of samples")
        # int16 -> [-1, 1) without materializing a list of floats.
        energy = sum(int(sample) * int(sample) for sample in samples)
        rms = math.sqrt(energy / len(samples)) / 32768.0
        threshold = max(self.threshold, self.noise_floor * self.noise_ratio)
        speech = rms >= threshold
        if not speech:
            self.noise_floor = (1.0 - self.adaptation) * self.noise_floor + self.adaptation * rms
        return VadDecision(speech=speech, rms=rms, threshold=threshold)


class SileroVad:
    """Optional Silero V5 ONNX adapter.

    The model consumes 512-sample (32 ms) windows, while the segmenter asks for
    a decision every 20 ms. The adapter runs one inference per 512 new samples
    and reuses the last probability for the intermediate frame. Timestamps are
    therefore accurate to one 32 ms window, which is documented as an
    approximation. The model and onnxruntime are optional dependencies; the
    energy VAD remains the default.
    """

    def __init__(
        self,
        model_path: Path,
        *,
        threshold: float = 0.5,
        session: Any | None = None,
    ) -> None:
        if not 0 < threshold <= 1:
            raise ValueError("threshold must be in (0, 1]")
        self.model_path = Path(model_path)
        self.threshold = threshold
        self._session: Any = session
        self._state: Any = None
        self._context: Any = None
        self._buffer: Any = None
        self._last_probability = 0.0
        if self._session is None:
            self._session = self._load_session()
        self.reset()

    def _load_session(self) -> Any:
        try:
            import onnxruntime as ort  # type: ignore[import-untyped]
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError(
                "Silero VAD requires the optional 'silero' extra: pip install .[silero]"
            ) from exc
        if not self.model_path.is_file():
            raise RuntimeError(f"Silero model not found: {self.model_path}")
        return ort.InferenceSession(str(self.model_path), providers=["CPUExecutionProvider"])

    @property
    def last_probability(self) -> float:
        return self._last_probability

    def reset(self) -> None:
        import numpy as np

        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros(64, dtype=np.float32)
        self._buffer = np.zeros(0, dtype=np.float32)
        self._last_probability = 0.0

    def decide(self, frame: bytes) -> VadDecision:
        import numpy as np

        if len(frame) != VAD_FRAME_BYTES:
            raise ValueError(f"expected {VAD_FRAME_BYTES} bytes, got {len(frame)}")
        samples = np.frombuffer(frame, dtype="<i2").astype(np.float32) / 32768.0
        energy = float(np.sum(samples * samples))
        rms = math.sqrt(energy / len(samples)) if len(samples) else 0.0
        self._buffer = np.concatenate([self._buffer, samples])
        while len(self._buffer) >= 512:
            window = self._buffer[:512]
            self._buffer = self._buffer[512:]
            model_input = np.concatenate([self._context, window]).reshape(1, -1)
            assert self._session is not None
            result, self._state = self._session.run(
                None,
                {
                    "input": model_input,
                    "state": self._state,
                    "sr": np.array(SAMPLE_RATE, dtype=np.int64),
                },
            )
            self._last_probability = float(result[0, 0])
            self._context = window[-64:]
        speech = self._last_probability >= self.threshold
        return VadDecision(speech=speech, rms=rms, threshold=self.threshold)


__all__ = ["EnergyVad", "SileroVad", "Vad", "VadDecision"]
