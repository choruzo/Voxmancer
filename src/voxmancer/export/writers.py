"""Transcript export writers (TXT, JSON, SRT, VTT, Markdown).

Conventions shared by every writer:

- Timestamps are clamped at zero and converted with ``round(seconds * 1000)``,
  so a segment ending at ``59.9995`` becomes ``00:01:00,000`` instead of
  ``00:00:59,999`` style drift.
- SRT uses the comma decimal separator (``HH:MM:SS,mmm``) as the format
  requires; VTT uses a dot (``HH:MM:SS.mmm``). Markdown follows VTT and uses a
  dot too (``**[HH:MM:SS.mmm]** text``), documented here so the choice is
  explicit.
- TXT and JSON keep every segment (including empty ones, since they are part of
  the model); SRT, VTT and Markdown skip segments whose text is empty or
  whitespace-only, because a cue with no text is not a valid cue.

Only the standard library is used.
"""

from __future__ import annotations

import json
from pathlib import Path

from voxmancer.models import Segment, TranscriptionResult

EXPORT_FORMATS: tuple[str, ...] = ("txt", "json", "srt", "vtt", "md", "markdown")

_MD_ALIASES = frozenset({"md", "markdown"})


def to_txt(result: TranscriptionResult) -> str:
    """Plain text: segment texts joined by newlines, no timestamps."""
    return "".join(f"{segment.text}\n" for segment in result.segments)


def to_json(result: TranscriptionResult) -> str:
    """Canonical JSON representation of the internal model."""
    return json.dumps(result.to_dict(), ensure_ascii=False, indent=2) + "\n"


def to_srt(result: TranscriptionResult) -> str:
    """SubRip subtitles: numbered cues, comma decimal separator."""
    cues: list[str] = []
    for number, segment in enumerate(_non_empty_segments(result), start=1):
        start = _format_timestamp(segment.start, separator=",")
        end = _format_timestamp(segment.end, separator=",")
        cues.append(f"{number}\n{start} --> {end}\n{segment.text}\n\n")
    return "".join(cues)


def to_vtt(result: TranscriptionResult) -> str:
    """WebVTT subtitles: header plus cues with a dot decimal separator."""
    cues: list[str] = []
    for segment in _non_empty_segments(result):
        start = _format_timestamp(segment.start, separator=".")
        end = _format_timestamp(segment.end, separator=".")
        cues.append(f"{start} --> {end}\n{segment.text}\n\n")
    return "WEBVTT\n\n" + "".join(cues)


def to_markdown(result: TranscriptionResult) -> str:
    """Markdown report: heading, metadata block and one line per segment.

    Segment timestamps use a dot decimal separator (``HH:MM:SS.mmm``), the same
    convention as WebVTT.
    """
    lines = [
        "# Transcript",
        "",
        f"- Engine: {result.engine.id} {result.engine.version} "
        f"(model: {result.engine.model}, device: {result.engine.device})",
        f"- Language: {_format_language(result)}",
        f"- Duration: {_format_timestamp(result.duration_s, separator='.')}",
        "",
    ]
    for segment in _non_empty_segments(result):
        timestamp = _format_timestamp(segment.start, separator=".")
        lines.append(f"**[{timestamp}]** {segment.text}")
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def write_export(result: TranscriptionResult, fmt: str, path: Path) -> Path:
    """Write ``result`` in ``fmt`` to ``path`` (UTF-8) and return the path."""
    key = fmt.strip().lower()
    if key not in EXPORT_FORMATS:
        supported = ", ".join(EXPORT_FORMATS)
        raise ValueError(f"unknown export format {fmt!r}; supported formats: {supported}")

    if key == "txt":
        content = to_txt(result)
    elif key == "json":
        content = to_json(result)
    elif key == "srt":
        content = to_srt(result)
    elif key == "vtt":
        content = to_vtt(result)
    else:  # md / markdown
        content = to_markdown(result)

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8", newline="\n")
    return target


def _non_empty_segments(result: TranscriptionResult) -> list[Segment]:
    return [segment for segment in result.segments if segment.text.strip()]


def _to_milliseconds(seconds: float) -> int:
    """Convert seconds to whole milliseconds, clamping at zero."""
    return max(0, round(seconds * 1000))


def _format_timestamp(seconds: float, *, separator: str) -> str:
    total_ms = _to_milliseconds(seconds)
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}"


def _format_language(result: TranscriptionResult) -> str:
    detected = result.language_detected
    requested = result.language_requested
    if detected and requested and detected != requested:
        return f"{detected} (requested: {requested})"
    if detected:
        return detected
    if requested:
        return f"{requested} (requested)"
    return "unknown"
