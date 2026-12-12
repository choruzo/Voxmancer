"""Child-process entry point for sherpa-onnx diarization (M6-R23/D-12).

Run as ``python -m voxmancer.analysis.diarization_worker --request IN --result
OUT``. The parent (:class:`voxmancer.analysis.diarization.SubprocessDiarizer`)
owns the lifecycle: it waits for this process to exit, terminates the process
group on cancel or timeout, and only then reads the result.

The result is written atomically (temporary file in the same directory, then
``os.replace``) and only after the whole diarization finishes, so a process
killed mid-run leaves no result that could be mistaken for a complete one. The
exit status is the only error channel; audio and transcript data are never
logged.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any


def _request(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("request must be an object")
    for key in ("audio_path", "segmentation_model", "embedding_model"):
        value = data.get(key)
        if not isinstance(value, str) or not value:
            raise ValueError(f"missing request field: {key}")
    return data


def _optional_int(data: dict[str, Any], key: str) -> int | None:
    value = data.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"invalid request field: {key}")
    return value


def _optional_float(data: dict[str, Any], key: str) -> float | None:
    value = data.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise ValueError(f"invalid request field: {key}")
    return float(value)


def run(data: dict[str, Any]) -> dict[str, Any]:
    from voxmancer.analysis.diarization import DiarizationRequest, SherpaOnnxDiarizer

    diarizer = SherpaOnnxDiarizer(
        Path(data["segmentation_model"]),
        Path(data["embedding_model"]),
        segmentation_license=str(data.get("segmentation_license") or "see model card"),
        embedding_license=str(data.get("embedding_license") or "see model card"),
    )
    result = diarizer.diarize(
        DiarizationRequest(
            audio_path=Path(data["audio_path"]),
            num_speakers=_optional_int(data, "num_speakers"),
            max_speakers=_optional_int(data, "max_speakers"),
            language=data.get("language") if isinstance(data.get("language"), str) else None,
            max_duration_s=_optional_float(data, "max_duration_s"),
        )
    )
    return result.to_dict()


def _write(result_path: Path, payload: dict[str, Any]) -> None:
    encoded = json.dumps(payload, ensure_ascii=False)
    temporary = result_path.with_name(f".{result_path.name}.{os.getpid()}.tmp")
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, result_path)
    finally:
        temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--request", required=True)
    parser.add_argument("--result", required=True)
    args = parser.parse_args(argv)
    try:
        payload = run(_request(Path(args.request)))
        _write(Path(args.result), payload)
    except Exception as exc:  # noqa: BLE001 - the exit status is the error channel
        # No traceback or path: the parent only needs "the child failed".
        print(f"diarization worker failed: {type(exc).__name__}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
