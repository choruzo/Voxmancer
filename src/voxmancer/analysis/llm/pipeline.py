"""Chunking, map/reduce and provenance for LLM analyses.

The heuristic for context size is documented and deliberate: Voxmancer does not
bundle a tokenizer, so it budgets characters with a conservative ratio and a
margin. Exceeding a provider limit is reported, never hidden.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from voxmancer.analysis.llm.client import LlmClient, LlmUsage
from voxmancer.analysis.llm.schemas import LlmOutput, validate_output

PROMPT_VERSION = "m6.1"
CHARS_PER_TOKEN = 4
CONTEXT_FILL = 0.55
FAN_IN = 4

_SENTENCE = re.compile(r"(?<=[.!?…])\s+")


class AnalysisSourceError(ValueError):
    pass


@dataclass(frozen=True)
class SourceSegment:
    index: int
    start: float
    end: float
    text: str
    speaker: str | None = None


@dataclass(frozen=True)
class AnalysisSource:
    job_id: str
    language: str | None
    segments: list[SourceSegment]
    complete: bool = True
    revision: str = ""


@dataclass
class AnalysisOutcome:
    output: LlmOutput
    provenance: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    usage: LlmUsage = field(default_factory=LlmUsage)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1",
            "result": self.output.model_dump(),
            "provenance": self.provenance,
            "warnings": self.warnings,
        }


def _line(segment: SourceSegment) -> str:
    speaker = f" | {segment.speaker}" if segment.speaker else ""
    return f"[{segment.index}] {segment.start:.2f}-{segment.end:.2f}{speaker} | {segment.text}"


def _split_oversized(segment: SourceSegment, max_chars: int) -> list[SourceSegment]:
    if len(segment.text) <= max_chars:
        return [segment]
    pieces = _SENTENCE.split(segment.text)
    result: list[SourceSegment] = []
    buffer = ""
    for piece in pieces:
        candidate = f"{buffer} {piece}".strip()
        if buffer and len(candidate) > max_chars:
            result.append(
                SourceSegment(segment.index, segment.start, segment.end, buffer, segment.speaker)
            )
            buffer = piece
        else:
            buffer = candidate
    if buffer:
        result.append(
            SourceSegment(segment.index, segment.start, segment.end, buffer, segment.speaker)
        )
    return result


def build_chunks(segments: list[SourceSegment], max_chars: int) -> list[list[SourceSegment]]:
    if max_chars < 200:
        raise AnalysisSourceError("context budget is too small")
    chunks: list[list[SourceSegment]] = []
    current: list[SourceSegment] = []
    size = 0
    for segment in segments:
        for piece in _split_oversized(segment, max_chars):
            line_len = len(_line(piece)) + 1
            if current and size + line_len > max_chars:
                chunks.append(current)
                current = []
                size = 0
            current.append(piece)
            size += line_len
    if current:
        chunks.append(current)
    return chunks


def _system_prompt() -> str:
    return (
        "Eres un analista que trabaja SOLO con la transcripción proporcionada. "
        "Devuelve exclusivamente un objeto JSON válido con este esquema: "
        '{"title": string|null, "overview": string, '
        '"topics": [{"title": string, "summary": string, "segment_ids": [int]}], '
        '"decisions": [{"text": string, "segment_ids": [int]}], '
        '"action_items": [{"task": string, "owner": string|null, '
        '"due_date": "YYYY-MM-DD"|null, "segment_ids": [int]}], '
        '"open_questions": [{"text": string, "segment_ids": [int]}], '
        '"warnings": [string]}. '
        "Cada tema, decisión, tarea y pregunta debe citar los índices [n] del texto "
        "que lo sustentan. No inventes asistentes, responsables, fechas, decisiones ni "
        "tareas: si no aparecen explícitamente, usa null o una lista vacía. No cites "
        "índices que no existan. Responde en el idioma de la transcripción."
    )


_PROFILE_INSTRUCTIONS = {
    "summary": "Resume la transcripción: temas, decisiones, tareas y preguntas abiertas.",
    "minutes": (
        "Redacta un acta: contexto, temas tratados, decisiones, tareas con responsable "
        "y fecha SOLO si se dicen, y preguntas abiertas. No añadas asistentes que no "
        "se nombren."
    ),
    "actions": (
        "Extrae únicamente decisiones y tareas. Mantén overview breve. No rellenes "
        "responsables ni fechas que no se digan."
    ),
    "custom": "Sigue la instrucción del usuario usando solo el contenido disponible.",
}


def _user_prompt(
    chunk: list[SourceSegment],
    *,
    profile: str,
    language: str | None,
    instructions: str | None,
) -> str:
    header = _PROFILE_INSTRUCTIONS.get(profile, _PROFILE_INSTRUCTIONS["summary"])
    extra = f"\nInstrucción adicional: {instructions}" if instructions else ""
    language_line = f"Idioma de la transcripción: {language or 'desconocido'}.\n"
    body = "\n".join(_line(segment) for segment in chunk)
    return f"{header}{extra}\n{language_line}Transcripción:\n{body}"


def _consolidation_prompt(partials: list[dict[str, Any]], language: str | None) -> str:
    payload = json.dumps(partials, ensure_ascii=False)
    return (
        "Consolida estos análisis parciales de una misma transcripción en un único "
        "objeto con el mismo esquema JSON. No añadas información que no esté en los "
        "parciales; conserva los segment_ids citados, elimina duplicados exactos y "
        f"mantén el idioma ({language or 'el de la transcripción'}).\n{payload}"
    )


async def _map_chunk(
    client: LlmClient,
    chunk: list[SourceSegment],
    *,
    profile: str,
    language: str | None,
    instructions: str | None,
    valid_ids: set[int],
    segment_texts: dict[int, str],
) -> tuple[LlmOutput, LlmUsage, list[str]]:
    data, usage = await client.chat_json(
        [
            {"role": "system", "content": _system_prompt()},
            {
                "role": "user",
                "content": _user_prompt(
                    chunk, profile=profile, language=language, instructions=instructions
                ),
            },
        ]
    )
    report = validate_output(data, segment_texts=segment_texts)
    return report.output, usage, report.warnings


async def _reduce(
    client: LlmClient,
    outputs: list[dict[str, Any]],
    *,
    language: str | None,
    valid_ids: set[int],
    segment_texts: dict[int, str],
    depth: int,
) -> tuple[LlmOutput, LlmUsage, list[str], int]:
    usage = LlmUsage()
    warnings: list[str] = []
    max_levels = 0
    current = outputs
    while len(current) > 1:
        max_levels += 1
        next_level: list[dict[str, Any]] = []
        for start in range(0, len(current), FAN_IN):
            group = current[start : start + FAN_IN]
            data, used = await client.chat_json(
                [
                    {"role": "system", "content": _system_prompt()},
                    {
                        "role": "user",
                        "content": _consolidation_prompt(group, language),
                    },
                ]
            )
            usage = LlmUsage(
                usage.input_tokens + used.input_tokens,
                usage.output_tokens + used.output_tokens,
            )
            report = validate_output(data, segment_texts=segment_texts)
            warnings.extend(report.warnings)
            next_level.append(report.output.model_dump())
        current = next_level
        if max_levels > 12:
            raise AnalysisSourceError("consolidation did not converge")
    final = validate_output(current[0], segment_texts=segment_texts)
    warnings.extend(final.warnings)
    return final.output, usage, warnings, max_levels


async def run_analysis(
    client: LlmClient,
    source: AnalysisSource,
    *,
    profile: str = "summary",
    instructions: str | None = None,
) -> AnalysisOutcome:
    if profile not in _PROFILE_INSTRUCTIONS:
        raise AnalysisSourceError(f"unknown profile '{profile}'")
    if not source.segments:
        raise AnalysisSourceError("the transcription has no segments")

    max_chars = max(1000, int(client.config.max_context_tokens * CHARS_PER_TOKEN * CONTEXT_FILL))
    chunks = build_chunks(source.segments, max_chars)
    valid_ids = {segment.index for segment in source.segments}
    segment_texts = {segment.index: segment.text for segment in source.segments}

    mapped: list[dict[str, Any]] = []
    warnings: list[str] = []
    usage = LlmUsage()
    for chunk in chunks:
        output, used, chunk_warnings = await _map_chunk(
            client,
            chunk,
            profile=profile,
            language=source.language,
            instructions=instructions,
            valid_ids=valid_ids,
            segment_texts=segment_texts,
        )
        mapped.append(output.model_dump())
        usage = LlmUsage(
            usage.input_tokens + used.input_tokens,
            usage.output_tokens + used.output_tokens,
        )
        warnings.extend(chunk_warnings)

    if len(mapped) == 1:
        final = validate_output(mapped[0], segment_texts=segment_texts)
        output = final.output
        warnings.extend(final.warnings)
        depth = 0
    else:
        output, used, reduce_warnings, depth = await _reduce(
            client,
            mapped,
            language=source.language,
            valid_ids=valid_ids,
            segment_texts=segment_texts,
            depth=0,
        )
        usage = LlmUsage(
            usage.input_tokens + used.input_tokens,
            usage.output_tokens + used.output_tokens,
        )
        warnings.extend(reduce_warnings)

    provenance = {
        "prompt_version": PROMPT_VERSION,
        "profile": profile,
        "model": client.config.model,
        "endpoint_host": client.config.host,
        "remote": not _is_loopback_host(client.config.host),
        "chunks": len(chunks),
        "tree_depth": depth,
        "context_tokens": client.config.max_context_tokens,
        "temperature": client.config.temperature,
        "source_job_id": source.job_id,
        "source_revision": source.revision,
        "source_complete": source.complete,
        "chunk_chars": max_chars,
        "usage": {
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
        },
    }
    if not source.complete:
        warnings.append("source_session_incomplete")
        output = output.model_copy(
            update={"warnings": [*output.warnings, "source_session_incomplete"][:40]}
        )
    return AnalysisOutcome(
        output=output,
        provenance=provenance,
        warnings=list(dict.fromkeys(warnings)),
        usage=usage,
    )


def _is_loopback_host(host: str) -> bool:
    from voxmancer.settings import is_loopback

    return is_loopback(host)
