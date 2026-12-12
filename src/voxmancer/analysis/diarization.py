"""Local speaker diarization as an optional post-process (M6.1, M6.7).

Design decisions live in ADR 0020:

- CPU first; no GPU or PyTorch in the base runtime;
- the backend is a protocol, not an import in the core;
- the synthetic backend exists for contract tests only and is never enabled by
  default in a production configuration;
- output labels are ``S1..Sn`` and represent clusters, never identities.

M6-R16/R17/R18: PCM is kept as a compact buffer (NumPy for the real backend, an
``array('h')`` for the synthetic one), duration and sample format are validated,
exact/auto/max speaker semantics are explicit, and the backend reports versions,
licences and SHA-256 digests of the local model files.
"""

from __future__ import annotations

import hashlib
import importlib.util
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
    num_speakers: int | None = None
    language: str | None = None
    max_duration_s: float | None = None


class Diarizer(Protocol):
    id: str

    def info(self) -> dict[str, Any]: ...

    def diarize(self, request: DiarizationRequest) -> DiarizationResult: ...


def _check_duration(duration: float, limit: float | None) -> None:
    if limit is not None and duration > limit:
        raise DiarizationError(f"the audio is longer than the diarization limit ({limit:.0f} s)")


def _read_pcm(path: Path, *, max_duration_s: float | None) -> tuple[array[int], int, float]:
    with wave.open(str(path), "rb") as handle:
        if handle.getsampwidth() != 2 or handle.getnchannels() != 1:
            raise DiarizationError("diarization expects mono 16-bit PCM")
        rate = handle.getframerate()
        if not 8000 <= rate <= 48000:
            raise DiarizationError("diarization expects a sample rate between 8 and 48 kHz")
        duration = handle.getnframes() / max(1, rate)
        _check_duration(duration, max_duration_s)
        frames = handle.readframes(handle.getnframes())
    samples = array("h")
    samples.frombytes(frames)
    return samples, rate, duration


class FakeDiarizer:
    """Deterministic energy-based split used only by tests and CI.

    It does **not** know who speaks: it cuts speech runs and alternates labels.
    That is enough to exercise the contract without pretending to be a product
    diarizer (ADR 0020). ``info()`` marks it as synthetic so no caller can
    confuse it with a real result.
    """

    id = "fake"

    def info(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": "1",
            "model": "synthetic",
            "synthetic": True,
            "warning": "synthetic backend; not real diarization",
        }

    def diarize(self, request: DiarizationRequest) -> DiarizationResult:
        samples, rate, _ = _read_pcm(request.audio_path, max_duration_s=request.max_duration_s)
        if not samples:
            return DiarizationResult(
                turns=[],
                speaker_count=0,
                backend=self.info(),
                warnings=["empty_audio"],
            )
        max_speakers = max(1, request.num_speakers or request.max_speakers or 2)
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


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class SherpaOnnxDiarizer:
    """Optional adapter over sherpa-onnx with local model files.

    The models are supplied by the operator through
    ``VOXMANCER_DIARIZATION_SEGMENTATION_MODEL`` and
    ``VOXMANCER_DIARIZATION_EMBEDDING_MODEL``. Nothing is downloaded by the
    application.

    Speaker semantics:

    - ``num_speakers`` is an exact cluster count (``num_clusters``);
    - with no exact count, sherpa-onnx auto-detects clusters;
    - ``max_speakers`` is **not** mapped to ``num_clusters`` because the
      semantics differ; the adapter reports a warning instead of pretending it
      enforced the maximum.
    """

    id = "sherpa-onnx"

    def __init__(
        self,
        segmentation_model: Path,
        embedding_model: Path,
        *,
        segmentation_license: str = "see model card",
        embedding_license: str = "see model card",
    ) -> None:
        self._segmentation_model = segmentation_model
        self._embedding_model = embedding_model
        self._segmentation_license = segmentation_license
        self._embedding_license = embedding_license
        self._model_info = self._describe_models()

    def _describe_models(self) -> dict[str, Any]:
        models = []
        for path, license_value, role in (
            (self._segmentation_model, self._segmentation_license, "segmentation"),
            (self._embedding_model, self._embedding_license, "embedding"),
        ):
            entry: dict[str, Any] = {"role": role, "path": path.name, "license": license_value}
            try:
                entry["size_bytes"] = path.stat().st_size
                entry["sha256"] = _sha256_file(path)
            except OSError:
                entry["size_bytes"] = None
                entry["sha256"] = None
            models.append(entry)
        return {"models": models}

    def info(self) -> dict[str, Any]:
        version = "unknown"
        try:
            import sherpa_onnx

            version = getattr(sherpa_onnx, "__version__", "unknown")
        except Exception:  # pragma: no cover - optional dependency
            pass
        return {
            "id": self.id,
            "version": str(version),
            "model": "local",
            "synthetic": False,
            "segmentation_model": self._segmentation_model.name,
            "embedding_model": self._embedding_model.name,
            **self._model_info,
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

        exact = request.num_speakers if request.num_speakers and request.num_speakers > 0 else -1
        config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
            segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
                pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                    model=str(self._segmentation_model)
                ),
            ),
            embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(self._embedding_model)),
            clustering=sherpa_onnx.FastClusteringConfig(
                num_clusters=exact,
                threshold=0.5,
            ),
            min_duration_on=0.3,
            min_duration_off=0.5,
        )
        if not config.validate():
            raise DiarizationError("invalid sherpa-onnx diarization configuration")

        with wave.open(str(request.audio_path), "rb") as handle:
            if handle.getsampwidth() != 2 or handle.getnchannels() != 1:
                raise DiarizationError("diarization expects mono 16-bit PCM")
            rate = handle.getframerate()
            if not 8000 <= rate <= 48000:
                raise DiarizationError("diarization expects a sample rate between 8 and 48 kHz")
            duration = handle.getnframes() / max(1, rate)
            _check_duration(duration, request.max_duration_s)
            # One compact NumPy buffer; never a Python list of ints.
            waveform: Any = np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16)
            waveform = waveform.astype(np.float32, copy=False) / 32768.0
        if waveform.size == 0:
            return DiarizationResult(
                turns=[], speaker_count=0, backend=self.info(), warnings=["empty_audio"]
            )
        try:
            diarizer = sherpa_onnx.OfflineSpeakerDiarization(config)
            raw = diarizer.process(waveform)
        except Exception as exc:  # pragma: no cover - runtime dependent
            raise DiarizationError("diarization backend failed") from exc

        turns: list[SpeakerTurn] = []
        segments = raw.sort_by_start_time() if hasattr(raw, "sort_by_start_time") else list(raw)
        for segment in segments:
            turns.append(
                SpeakerTurn(
                    start=float(segment.start),
                    end=float(segment.end),
                    speaker=normalize_label(int(segment.speaker) + 1),
                )
            )
        turns.sort(key=lambda turn: turn.start)
        warnings: list[str] = []
        if request.max_speakers is not None and request.num_speakers is None:
            detected = len({turn.speaker for turn in turns})
            if detected > request.max_speakers:
                warnings.append("max_speakers_not_enforced")
        if rate != 16000:
            warnings.append("sample_rate_not_16k")
        return DiarizationResult(
            turns=turns,
            speaker_count=len({turn.speaker for turn in turns}),
            backend=self.info(),
            warnings=warnings,
        )


def _sherpa_installed() -> bool:
    return importlib.util.find_spec("sherpa_onnx") is not None and (
        importlib.util.find_spec("numpy") is not None
    )


def build_diarizer(settings: Settings) -> Diarizer | None:
    """Return the configured backend, or ``None`` when disabled/unavailable."""
    backend = settings.diarization_backend
    if backend == "fake":
        # The synthetic backend is a contract fixture. It is only reachable in
        # an explicit test/development configuration; a production boot with
        # ``diarization_backend=fake`` simply reports diarization unavailable.
        if not (settings.test_mode or settings.allow_fake_engine):
            return None
        return FakeDiarizer()
    if backend in {"sherpa", "sherpa-onnx"}:
        segmentation = settings.diarization_segmentation_model
        embedding = settings.diarization_embedding_model
        if segmentation is None or embedding is None:
            return None
        if not _sherpa_installed():
            return None
        if not segmentation.is_file() or not embedding.is_file():
            return None
        return SherpaOnnxDiarizer(
            segmentation,
            embedding,
            segmentation_license=settings.diarization_segmentation_license,
            embedding_license=settings.diarization_embedding_license,
        )
    return None


def unavailable_reason(settings: Settings) -> str:
    if settings.diarization_backend == "none":
        return "diarization is disabled; set VOXMANCER_DIARIZATION_BACKEND"
    if settings.diarization_backend == "fake":
        return "the synthetic diarizer is only available in test/development mode"
    if settings.diarization_backend in {"sherpa", "sherpa-onnx"}:
        if not _sherpa_installed():
            return "install the 'diarization' extra (sherpa-onnx and numpy)"
        return "set VOXMANCER_DIARIZATION_SEGMENTATION_MODEL and _EMBEDDING_MODEL to existing files"
    return "diarization backend is not available"
