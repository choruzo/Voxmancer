"""Declarative export templates (M6.5).

A template is data, not code: a closed list of sections plus a few options. The
HTML renderer escapes every value; the Markdown renderer escapes nothing because
it is plain text and the values are user-visible transcript text by design.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from voxmancer.models import Segment

Section = Literal[
    "metadata",
    "integrity",
    "diarization",
    "summary",
    "decisions",
    "actions",
    "transcript",
    "warnings",
    "provenance",
]
ALLOWED_SECTIONS: tuple[Section, ...] = (
    "metadata",
    "integrity",
    "diarization",
    "summary",
    "decisions",
    "actions",
    "transcript",
    "warnings",
    "provenance",
)
_FORMATS = {"md", "html", "txt"}
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")


class TemplateDefinition(BaseModel):
    name: str = Field(min_length=2, max_length=64)
    description: str | None = Field(default=None, max_length=255)
    format: Literal["md", "html", "txt"] = "md"
    title: str = Field(default="Transcripción", max_length=200)
    sections: list[Section] = Field(default_factory=lambda: list(ALLOWED_SECTIONS))
    include_timestamps: bool = True
    speaker_labels: bool = True
    include_words: bool = False

    @classmethod
    def validate_definition(cls, payload: dict[str, Any]) -> TemplateDefinition:
        try:
            definition = cls.model_validate(payload)
        except ValidationError as exc:
            raise ValueError(f"invalid template: {exc.error_count()} error(s)") from exc
        if not _NAME.match(definition.name):
            raise ValueError("template name must match [a-z0-9][a-z0-9_-]{1,63}")
        if not definition.sections:
            raise ValueError("template must include at least one section")
        if len(set(definition.sections)) != len(definition.sections):
            raise ValueError("template sections must be unique")
        return definition


BUILTIN_TEMPLATES: dict[str, dict[str, Any]] = {
    "default": {
        "name": "default",
        "description": "Metadatos y transcripción, sin derivados",
        "format": "md",
        "title": "Transcripción",
        "sections": ["metadata", "transcript"],
    },
    "meeting_minutes": {
        "name": "meeting_minutes",
        "description": "Acta con resumen, decisiones, tareas y transcripción",
        "format": "md",
        "title": "Acta de reunión",
        "sections": [
            "metadata",
            "integrity",
            "summary",
            "decisions",
            "actions",
            "transcript",
            "warnings",
            "provenance",
        ],
    },
    "interview": {
        "name": "interview",
        "description": "Entrevista con hablantes y transcripción",
        "format": "md",
        "title": "Entrevista",
        "sections": ["metadata", "diarization", "transcript", "warnings"],
    },
    "diarized_report": {
        "name": "diarized_report",
        "description": "Informe HTML autocontenido con hablantes y derivados",
        "format": "html",
        "title": "Informe de transcripción",
        "sections": ALLOWED_SECTIONS,
    },
}


@dataclass
class ExportContext:
    job_id: str
    source: str
    engine: str
    model: str
    device: str | None
    language: str | None
    duration_s: float | None
    created_at: str | None
    finished_at: str | None
    complete: bool
    integrity: dict[str, Any] | None
    segments: list[Segment]
    speaker_by_segment: dict[int, str] = field(default_factory=dict)
    diarization: dict[str, Any] | None = None
    analyses: list[dict[str, Any]] = field(default_factory=list)


def _fmt_time(seconds: float) -> str:
    total_ms = max(0, round(seconds * 1000))
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def _metadata_lines(context: ExportContext) -> list[str]:
    return [
        f"Job: {context.job_id}",
        f"Origen: {context.source}",
        f"Motor: {context.engine} {context.model}"
        + (f" ({context.device})" if context.device else ""),
        f"Idioma: {context.language or 'desconocido'}",
        f"Duración: {_fmt_time(context.duration_s or 0.0)}",
        f"Creado: {context.created_at or '—'}",
        f"Completado: {context.finished_at or '—'}",
        f"Integridad: {'completa' if context.complete else 'incompleta'}",
    ]


def _integrity_lines(context: ExportContext) -> list[str]:
    if context.integrity is None and context.complete:
        return ["Sin incidencias de integridad registradas."]
    data = context.integrity or {}
    intervals = data.get("intervals") or []
    lines = [
        f"Estado: {'completa' if context.complete else 'incompleta'}",
    ]
    if data.get("lost_segments"):
        lines.append(f"Segmentos perdidos: {data['lost_segments']}")
    for interval in intervals:
        reason = interval.get("reason") or interval.get("kind") or "desconocido"
        duration = interval.get("duration_s")
        suffix = f" ({duration:.3f} s)" if isinstance(duration, (int, float)) else ""
        lines.append(f"Intervalo {reason}{suffix}")
    return lines


def _diarization_lines(context: ExportContext) -> list[str]:
    if not context.diarization:
        return ["Sin diarización disponible."]
    speakers = context.diarization.get("speaker_count") or 0
    lines = [f"Hablantes detectados: {speakers} (etiquetas de clúster, no identidades)"]
    turns = context.diarization.get("turns") or []
    for turn in turns:
        lines.append(
            f"{turn.get('speaker', '?')} {_fmt_time(float(turn.get('start', 0.0)))}"
            f"–{_fmt_time(float(turn.get('end', 0.0)))}"
        )
    return lines


def _analysis(context: ExportContext) -> dict[str, Any] | None:
    for analysis in reversed(context.analyses):
        if analysis.get("profile") == "chat":
            continue
        result = analysis.get("result")
        if isinstance(result, dict):
            return result
    return None


def _summary_lines(context: ExportContext) -> list[str]:
    result = _analysis(context)
    if result is None:
        return ["Sin análisis LLM disponible."]
    lines: list[str] = []
    if result.get("title"):
        lines.append(f"**{result['title']}**")
    if result.get("overview"):
        lines.extend([result["overview"], ""])
    for topic in result.get("topics") or []:
        lines.append(
            f"- {topic.get('title', '')}: {topic.get('summary', '')} "
            f"[segmentos {', '.join(str(i) for i in topic.get('segment_ids', []))}]"
        )
    return lines


def _decision_lines(context: ExportContext) -> list[str]:
    result = _analysis(context)
    if result is None:
        return ["Sin decisiones extraídas."]
    lines = []
    for decision in result.get("decisions") or []:
        citations = ", ".join(str(i) for i in decision.get("segment_ids", []))
        lines.append(f"- {decision.get('text', '')} [segmentos {citations}]")
    return lines or ["Sin decisiones extraídas."]


def _action_lines(context: ExportContext) -> list[str]:
    result = _analysis(context)
    if result is None:
        return ["Sin tareas extraídas."]
    lines = []
    for action in result.get("action_items") or []:
        owner = action.get("owner") or "sin responsable declarado"
        due = action.get("due_date") or action.get("due_text") or "sin fecha declarada"
        citations = ", ".join(str(i) for i in action.get("segment_ids", []))
        lines.append(f"- {action.get('task', '')} — {owner}; {due} [segmentos {citations}]")
    return lines or ["Sin tareas extraídas."]


def _segment_line(
    context: ExportContext,
    segment: Segment,
    *,
    include_timestamps: bool,
    speaker_labels: bool,
) -> str:
    parts: list[str] = []
    if include_timestamps:
        parts.append(f"[{_fmt_time(segment.start)}–{_fmt_time(segment.end)}]")
    speaker = context.speaker_by_segment.get(segment.index)
    if speaker and speaker_labels:
        parts.append(f"[{speaker}]")
    parts.append(segment.text)
    return " ".join(parts)


def _warnings_lines(context: ExportContext) -> list[str]:
    lines: list[str] = []
    if not context.complete:
        lines.append("La sesión de origen está incompleta: el texto puede no cubrir todo el audio.")
    for analysis in context.analyses:
        for warning in analysis.get("warnings") or []:
            lines.append(f"- {warning}")
    return lines


def _provenance_lines(context: ExportContext) -> list[str]:
    lines = []
    for analysis in context.analyses:
        provenance = analysis.get("provenance") or {}
        if provenance:
            lines.append(
                f"{analysis.get('kind', 'analysis')}/{provenance.get('profile', '—')}: "
                f"{provenance.get('model', '—')} "
                f"(prompt {provenance.get('prompt_version', '—')}, "
                f"bloques {provenance.get('chunks', '—')}, "
                f"host {provenance.get('endpoint_host', '—')})"
            )
    return lines or ["Sin datos de procedencia derivados."]


def _sections(definition: TemplateDefinition, context: ExportContext) -> dict[str, list[str]]:
    return {
        "metadata": _metadata_lines(context),
        "integrity": _integrity_lines(context),
        "diarization": _diarization_lines(context),
        "summary": _summary_lines(context),
        "decisions": _decision_lines(context),
        "actions": _action_lines(context),
        "transcript": [
            _segment_line(
                context,
                segment,
                include_timestamps=definition.include_timestamps,
                speaker_labels=definition.speaker_labels,
            )
            for segment in context.segments
            if segment.text.strip()
        ],
        "warnings": _warnings_lines(context),
        "provenance": _provenance_lines(context),
    }


def render_markdown(definition: TemplateDefinition, context: ExportContext) -> str:
    lines = [f"# {definition.title}", ""]
    blocks = _sections(definition, context)
    headings = {
        "metadata": "Metadatos",
        "integrity": "Integridad",
        "diarization": "Hablantes",
        "summary": "Resumen",
        "decisions": "Decisiones",
        "actions": "Tareas",
        "transcript": "Transcripción",
        "warnings": "Avisos",
        "provenance": "Procedencia",
    }
    for section in definition.sections:
        lines.append(f"## {headings[section]}")
        lines.append("")
        lines.extend(blocks[section])
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def render_text(definition: TemplateDefinition, context: ExportContext) -> str:
    lines = [definition.title, "=" * len(definition.title), ""]
    blocks = _sections(definition, context)
    headings = {
        "metadata": "METADATOS",
        "integrity": "INTEGRIDAD",
        "diarization": "HABLANTES",
        "summary": "RESUMEN",
        "decisions": "DECISIONES",
        "actions": "TAREAS",
        "transcript": "TRANSCRIPCIÓN",
        "warnings": "AVISOS",
        "provenance": "PROCEDENCIA",
    }
    for section in definition.sections:
        lines.append(f"-- {headings[section]} --")
        lines.extend(blocks[section])
        lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def render_html(definition: TemplateDefinition, context: ExportContext) -> str:
    blocks = _sections(definition, context)
    headings = {
        "metadata": "Metadatos",
        "integrity": "Integridad",
        "diarization": "Hablantes",
        "summary": "Resumen",
        "decisions": "Decisiones",
        "actions": "Tareas",
        "transcript": "Transcripción",
        "warnings": "Avisos",
        "provenance": "Procedencia",
    }
    body: list[str] = [f"<h1>{html.escape(definition.title)}</h1>"]
    for section in definition.sections:
        body.append(f"<h2>{html.escape(headings[section])}</h2>")
        if section == "transcript":
            body.append('<ol class="transcript">')
            for line in blocks[section]:
                body.append(f"<li>{html.escape(line)}</li>")
            body.append("</ol>")
        else:
            body.append("<ul>")
            for line in blocks[section]:
                body.append(f"<li>{html.escape(line)}</li>")
            body.append("</ul>")
    style = (
        "body{font-family:system-ui,sans-serif;max-width:60rem;margin:2rem auto;"
        "padding:0 1rem;line-height:1.5;color:#111}h1,h2{font-weight:600}"
        "li{margin:.25rem 0}"
    )
    return (
        '<!doctype html><html lang="es"><head><meta charset="utf-8">'
        f"<title>{html.escape(definition.title)}</title><style>{style}</style>"
        "</head><body>" + "".join(body) + "</body></html>"
    )


def render(definition: TemplateDefinition, context: ExportContext) -> str:
    if definition.format == "html":
        return render_html(definition, context)
    if definition.format == "txt":
        return render_text(definition, context)
    return render_markdown(definition, context)


def serialize_definition(definition: TemplateDefinition) -> str:
    return json.dumps(definition.model_dump(), ensure_ascii=False)
