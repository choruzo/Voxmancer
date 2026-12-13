"""Minimal M1 configuration.

No Pydantic yet: the core PoC has no runtime dependencies. Settings are read
from environment variables and validated where they are used.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

LANGUAGES = (
    "ar",
    "de",
    "el",
    "en",
    "es",
    "fr",
    "it",
    "ja",
    "ko",
    "nl",
    "pl",
    "pt",
    "vi",
    "zh",
)


def _env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class CrispAsrSettings:
    binary: Path
    model_path: Path
    model_id: str = "cohere-transcribe-2.0-nano"
    binary_sha256: str | None = None
    threads: int = 4
    timeout_s: float = 3600.0

    @classmethod
    def from_env(cls) -> CrispAsrSettings:
        binary = _env("VOXMANCER_CRISPASR_BIN")
        model = _env("VOXMANCER_CRISPASR_MODEL")
        if not binary or not model:
            raise ValueError(
                "set VOXMANCER_CRISPASR_BIN and VOXMANCER_CRISPASR_MODEL, "
                "or pass --binary and --model"
            )
        return cls(
            binary=Path(binary),
            model_path=Path(model),
            model_id=_env("VOXMANCER_CRISPASR_MODEL_ID", "cohere-transcribe-2.0-nano")
            or "cohere-transcribe-2.0-nano",
            binary_sha256=_env("VOXMANCER_CRISPASR_SHA256") or None,
            threads=int(_env("VOXMANCER_CRISPASR_THREADS", "4") or "4"),
            timeout_s=float(_env("VOXMANCER_CRISPASR_TIMEOUT_S", "3600") or "3600"),
        )
