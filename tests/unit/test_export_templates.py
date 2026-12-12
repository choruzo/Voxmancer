from __future__ import annotations

import pytest

from voxmancer.export.templates import (
    BUILTIN_TEMPLATES,
    ExportContext,
    TemplateDefinition,
    render,
)
from voxmancer.models import Segment


def _context() -> ExportContext:
    return ExportContext(
        job_id="job1",
        source="file",
        engine="fake",
        model="fake-model",
        device="cpu",
        language="es",
        duration_s=12.5,
        created_at="2026-12-11T10:00:00+00:00",
        finished_at="2026-12-11T10:01:00+00:00",
        complete=False,
        integrity={"complete": False, "lost_segments": 1},
        segments=[
            Segment(index=0, start=0.0, end=1.0, text="hola <script>alert(1)</script>"),
            Segment(index=1, start=1.0, end=2.0, text="adiós"),
        ],
        speaker_by_segment={0: "S1", 1: "S2"},
        diarization={
            "speaker_count": 2,
            "turns": [
                {"speaker": "S1", "start": 0.0, "end": 1.0},
                {"speaker": "S2", "start": 1.0, "end": 2.0},
            ],
        },
        analyses=[
            {
                "kind": "llm",
                "profile": "summary",
                "result": {
                    "title": "Acta",
                    "overview": "Se decidió desplegar.",
                    "topics": [],
                    "decisions": [{"text": "Desplegar", "segment_ids": [0]}],
                    "action_items": [
                        {"task": "Preparar", "owner": None, "due_date": None, "segment_ids": [1]}
                    ],
                    "open_questions": [],
                    "warnings": [],
                },
                "provenance": {
                    "profile": "summary",
                    "model": "fake",
                    "prompt_version": "m6.1",
                    "chunks": 1,
                    "endpoint_host": "127.0.0.1",
                },
                "warnings": [],
            }
        ],
    )


def test_builtin_templates_are_valid() -> None:
    for payload in BUILTIN_TEMPLATES.values():
        definition = TemplateDefinition.validate_definition(payload)
        assert definition.sections


def test_meeting_minutes_markdown_has_citations_and_integrity_warning() -> None:
    definition = TemplateDefinition.validate_definition(BUILTIN_TEMPLATES["meeting_minutes"])
    content = render(definition, _context())
    assert "## Resumen" in content
    assert "Desplegar" in content
    assert "[segmentos 0]" in content
    assert "incompleta" in content


def test_html_escapes_transcript_content() -> None:
    definition = TemplateDefinition.validate_definition(BUILTIN_TEMPLATES["diarized_report"])
    content = render(definition, _context())
    assert "<script>alert(1)</script>" not in content
    assert "&lt;script&gt;" in content
    assert "[S1]" in content


def test_invalid_definition_is_rejected() -> None:
    with pytest.raises(ValueError):
        TemplateDefinition.validate_definition({"name": "Bad Name", "sections": ["transcript"]})
    with pytest.raises(ValueError):
        TemplateDefinition.validate_definition({"name": "ok", "sections": ["nope"]})
    with pytest.raises(ValueError):
        TemplateDefinition.validate_definition({"name": "ok", "sections": []})
