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
from typing import Protocol

from voxmancer.live.pcm import VAD_FRAME_BYTES, VAD_FRAME_SAMPLES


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


__all__ = ["EnergyVad", "Vad", "VadDecision"]
