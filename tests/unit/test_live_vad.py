from __future__ import annotations

import array
import math
import os
from pathlib import Path

import pytest

from voxmancer.live.pcm import VAD_FRAME_BYTES, VAD_FRAME_SAMPLES
from voxmancer.live.vad import EnergyVad, SileroVad


def frame(amplitude: float = 0.0, freq: float = 220.0, noise: float = 0.0) -> bytes:
    data = array.array("h")
    for index in range(VAD_FRAME_SAMPLES):
        value = amplitude * math.sin(2 * math.pi * freq * index / 16000)
        if noise:
            value += noise * math.sin(2 * math.pi * 7333 * index / 16000)
        data.append(int(max(-1.0, min(1.0, value)) * 32767))
    return data.tobytes()


def test_silence_is_not_speech() -> None:
    vad = EnergyVad(threshold=0.006)
    decision = vad.decide(frame(0.0))
    assert not decision.speech
    assert decision.rms == 0.0


def test_tone_is_speech() -> None:
    vad = EnergyVad(threshold=0.006)
    decision = vad.decide(frame(0.2))
    assert decision.speech
    assert decision.rms > 0.1


def test_threshold_uses_noise_floor() -> None:
    vad = EnergyVad(threshold=0.006, noise_floor=0.01, noise_ratio=3.0)
    decision = vad.decide(frame(0.02))
    assert not decision.speech
    assert decision.threshold == pytest.approx(0.03)


def test_noise_floor_adapts_down() -> None:
    vad = EnergyVad(threshold=0.05, noise_floor=0.01)
    for _ in range(100):
        vad.decide(frame(0.001))
    assert vad.noise_floor < 0.002
    vad.reset()
    assert vad.noise_floor == pytest.approx(0.01)


def test_wrong_frame_size() -> None:
    vad = EnergyVad()
    with pytest.raises(ValueError, match="expected"):
        vad.decide(b"\x00" * (VAD_FRAME_BYTES - 2))


def test_silero_requires_a_model_path() -> None:
    from pydantic import ValidationError

    from voxmancer.settings import Settings

    with pytest.raises(ValidationError, match="live_silero_model"):
        Settings(live_vad="silero", engine="fake", allow_fake_engine=True)


@pytest.mark.integration
def test_silero_adapter_loads_and_rejects_silence() -> None:
    pytest.importorskip("onnxruntime")
    model = os.environ.get("VOXMANCER_SILERO_MODEL")
    if not model or not Path(model).is_file():
        pytest.skip("set VOXMANCER_SILERO_MODEL to the Silero V5 ONNX model")
    vad = SileroVad(Path(model))
    decision = vad.decide(frame(0.0))
    assert not decision.speech
    assert decision.rms == 0.0
    assert decision.threshold == 0.5
    vad.reset()
