"""Local speaker diarization as an optional post-process (M6.1).

Design decisions live in ADR 0020:

- CPU first; no GPU or PyTorch in the base runtime;
- the backend is a protocol, not an import in the core;
- the synthetic backend exists for contract tests only;
- output labels are ``S1..Sn`` and represent clusters, never identities.
"""

from __future__ import annotations

import wave
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from voxmancer.analysis.models import DiarizationResult, SpeakerTurn, normalize_label
from voxmancer.models import VoxmancerError
from voxmancer.settings import Settings


class DiarizationError(VoxmancerError):
    code = "diarization_error"


class DiarizationUnavailable(DiarizationError):
    code = "diarization_unavailable"


@dataclass(frozen=True)
class DiarizationRequest:
    audio_path: Path
    max_speakers: int | None = None
    language: str | None = None


class Diarizer(Protocol):
    id: str

    def info(self) -> dict[str, Any]: ...

    def diarize(self, request: DiarizationRequest) -> DiarizationResult: ...


def _read_mono_pcm(path: Path) -> tuple[list[int], int]:
    with wave.open(str(path), "rb") as handle:
        if handle.getsampwidth() != 2 or handle.getnchannels() != 1:
            raise DiarizationError("diarization expects mono 16-bit PCM")
        rate = handle.getframerate()
        frames = handle.readframes(handle.getnframes())
    samples = array("h")
    samples.frombytes(frames)
    return list(samples), rate


class FakeDiarizer:
    """Deterministic energy-based split used only by tests and CI.

    It does **not** know who speaks: it cuts speech runs and alternates labels.
    That is enough to exercise the contract without pretending to be a product
    diarizer (ADR 0020).
    """

    id = "fake"

    def info(self) -> dict[str, Any]:
        return {"id": self.id, "version": "1", "model": "synthetic"}

    def diarize(self, request: DiarizationRequest) -> DiarizationResult:
        samples, rate = _read_mono_pcm(request.audio_path)
        if not samples:
            return DiarizationResult(
                turns=[],
                speaker_count=0,
                backend=self.info(),
                warnings=["empty_audio"],
            )
        max_speakers = max(1, request.max_speakers or 2)
        frame = max(1, rate // 50)  # 20 ms
        energies: list[float] = []
        for offset in range(0, len(samples) - frame + 1, frame):
            chunk = samples[offset : offset + frame]
            energies.append((sum(value * value for value in chunk) / frame) ** 0.5)
        peak = max(energies) or 1.0
        threshold = max(peak * 0.08, 50.0)

        voiced = [index for index, energy in enumerate(energies) if energy >= threshold]
        if not voiced:
            return DiarizationResult(
                turns=[],
                speaker_count=0,
                backend=self.info(),
                warnings=["no_speech_detected"],
            )

        min_gap_frames = max(1, int(0.30 * rate / frame))
        runs: list[tuple[int, int]] = []
        run_start = previous = voiced[0]
        for index in voiced[1:]:
            if index - previous > min_gap_frames:
                runs.append((run_start, previous))
                run_start = index
            previous = index
        runs.append((run_start, previous))

        turns: list[SpeakerTurn] = []
        for order, (start_frame, end_frame) in enumerate(runs):
            speaker = normalize_label((order % max_speakers) + 1)
            turns.append(
                SpeakerTurn(
                    start=round(start_frame * frame / rate, 3),
                    end=round((end_frame + 1) * frame / rate, 3),
                    speaker=speaker,
                )
            )
        speakers = {turn.speaker for turn in turns}
        return DiarizationResult(
            turns=turns,
            speaker_count=len(speakers),
            backend=self.info(),
            warnings=["synthetic_backend"],
        )


class SherpaOnnxDiarizer:
    """Optional adapter over sherpa-onnx with local model files.

    The models are supplied by the operator through
    ``VOXMANCER_DIARIZATION_SEGMENTATION_MODEL`` and
    ``VOXMANCER_DIARIZATION_EMBEDDING_MODEL``. Nothing is downloaded.
    """

    id = "sherpa-onnx"

    def __init__(self, segmentation_model: Path, embedding_model: Path) -> None:
        self._segmentation_model = segmentation_model
        self._embedding_model = embedding_model

    def info(self) -> dict[str, Any]:
        version = "unknown"
        try:
            import sherpa_onnx  # type: ignore[import-not-found]

            version = getattr(sherpa_onnx, "__version__", "unknown")
        except Exception:  # pragma: no cover - optional dependency
            pass
        return {
            "id": self.id,
            "version": str(version),
            "model": "local",
            "segmentation_model": self._segmentation_model.name,
            "embedding_model": self._embedding_model.name,
        }

    def diarize(self, request: DiarizationRequest) -> DiarizationResult:
        try:
            import numpy as np
            import sherpa_onnx
        except Exception as exc:  # pragma: no cover - optional dependency
            raise DiarizationUnavailable(
                "the sherpa-onnx diarization extra is not installed",
                param="diarization",
            ) from exc

        if not self._segmentation_model.is_file() or not self._embedding_model.is_file():
            raise DiarizationUnavailable(
                "diarization model files are missing",
                param="diarization",
            )

        config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                    model=str(self._segmentation_model)
                ),
            ),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(self._embedding_model)),
            clustering=sherpa_onnx.FastClusteringConfig(
                num_clusters=request.max_speakers or -1,
                threshold=0.5,
            ),
            min_duration_on=0.3,
            min_duration_off=0.5,
        )
        if not config.validate():
            raise DiarizationError("invalid sherpa-onnx diarization configuration")

        samples, rate = _read_mono_pcm(request.audio_path)
        if not samples:
            return DiarizationResult(
                turns=[], speaker_count=0, backend=self.info(), warnings=["empty_audio"]
            )
        waveform = np.asarray(samples, dtype=np.float32) / 32768.0
        try:
            diarizer = sherpa_onnx.OfflineSpeakerDiarization(config)
            raw = diarizer.process(waveform)
        except Exception as exc:  # pragma: no cover - runtime dependent
            raise DiarizationError("diarization backend failed") from exc

        turns: list[SpeakerTurn] = []
        for segment in raw:
            turns.append(
                SpeakerTurn(
                    start=float(segment.start),
                    end=float(segment.end),
                    speaker=normalize_label(int(segment.speaker) + 1),
                )
            )
        turns.sort(key=lambda turn: turn.start)
        return DiarizationResult(
            turns=turns,
            speaker_count=len({turn.speaker for turn in turns}),
            backend=self.info(),
        )


def build_diarizer(settings: Settings) -> Diarizer | None:
    """Return the configured backend, or ``None`` when disabled/unavailable."""
    backend = settings.diarization_backend
    if backend == "fake":
        return FakeDiarizer()
    if backend in {"sherpa", "sherpa-onnx"}:
        segmentation = settings.diarization_segmentation_model
        embedding = settings.diarization_embedding_model
        if segmentation is None or embedding is None:
            return None
        return SherpaOnnxDiarizer(segmentation, embedding)
    return None


def unavailable_reason(settings: Settings) -> str:
    if settings.diarization_backend == "none":
        return "diarization is disabled; set VOXMANCER_DIARIZATION_BACKEND"
    if settings.diarization_backend in {"sherpa", "sherpa-onnx"}:
        return "set VOXMANCER_DIARIZATION_SEGMENTATION_MODEL and _EMBEDDING_MODEL"
    return "diarization backend is not available"
