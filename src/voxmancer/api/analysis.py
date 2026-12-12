"""Derived analysis endpoints (M6.1/M6.2)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from voxmancer.analysis.diarization import DiarizationUnavailable
from voxmancer.analysis.llm.client import LlmDisabled
from voxmancer.analysis.manager import (
    AnalysisCancelled,
    AnalysisExists,
    AnalysisManager,
    AnalysisNotFound,
    AnalysisSaturated,
    AnalysisUnsupported,
)
from voxmancer.analysis.models import DiarizationResult, SpeakerTurn, assign_speakers
from voxmancer.api.deps import READ, WRITE, Principal, get_analysis_manager, get_session
from voxmancer.api.errors import APIError
from voxmancer.models_db import AnalysisJob, Artifact, Job, Segment


class AnalysisCreate(BaseModel):
    kind: Literal["diarization", "llm"]
    profile: Literal["summary", "minutes", "actions", "custom"] | None = None
    instructions: str | None = Field(default=None, max_length=4000)
    max_speakers: int | None = Field(default=None, ge=1, le=8)
    num_speakers: int | None = Field(default=None, ge=1, le=8)
    priority: int = Field(default=0, ge=-10, le=10)


class AnalysisOut(BaseModel):
    id: str
    job_id: str
    kind: str
    profile: str | None
    status: str
    progress: int
    priority: int
    stale: bool = False
    source_revision: str | None = None
    created_at: datetime
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error_code: str | None
    error_message: str | None
    result: dict[str, Any] | None


def _analysis_out(row: AnalysisJob) -> AnalysisOut:
    result: dict[str, Any] | None = None
    # A failed or cancelled analysis never exposes a result, even if a partial
    # artifact survived a crash. Stale results are visible but explicitly
    # marked so nobody mistakes them for the current transcript.
    if row.status == "succeeded" and row.result_json:
        try:
            parsed = json.loads(row.result_json)
            if isinstance(parsed, dict):
                result = parsed
        except ValueError:
            result = None
    return AnalysisOut(
        id=row.id,
        job_id=row.job_id,
        kind=row.kind,
        profile=row.profile,
        status=row.status,
        progress=row.progress,
        priority=row.priority,
        stale=bool(row.stale),
        source_revision=row.source_revision,
        created_at=row.created_at,
        queued_at=row.queued_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
        error_code=row.error_code,
        error_message=row.error_message,
        result=result,
    )


def register_analysis_routes(app: FastAPI) -> None:
    @app.post("/api/v1/jobs/{job_id}/analysis", status_code=202, response_model=AnalysisOut)
    async def create_analysis(
        job_id: str,
        payload: AnalysisCreate,
        manager: AnalysisManager = Depends(get_analysis_manager),
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(WRITE),
    ) -> AnalysisOut:
        if payload.kind == "llm" and payload.profile is None:
            raise APIError(422, "analysis_profile_required", "an LLM analysis needs a profile")
        if payload.kind == "diarization" and payload.profile is not None:
            raise APIError(422, "analysis_profile_invalid", "diarization has no profile")
        if payload.max_speakers is not None and payload.num_speakers is not None:
            raise APIError(
                422,
                "analysis_speakers_conflict",
                "use either num_speakers (exact) or max_speakers (limit), not both",
            )
        if payload.kind == "llm" and (
            payload.max_speakers is not None or payload.num_speakers is not None
        ):
            raise APIError(422, "analysis_speakers_invalid", "LLM analysis has no speakers")
        try:
            row = await manager.create(
                job_id,
                kind=payload.kind,
                profile=payload.profile,
                instructions=payload.instructions,
                max_speakers=payload.max_speakers,
                num_speakers=payload.num_speakers,
                priority=payload.priority,
            )
        except AnalysisNotFound as exc:
            raise APIError(404, "job_not_found", "job not found") from exc
        except AnalysisExists as exc:
            raise APIError(409, "analysis_exists", f"analysis already running: {exc}") from exc
        except AnalysisSaturated as exc:
            raise APIError(429, "analysis_saturated", str(exc)) from exc
        except AnalysisUnsupported as exc:
            raise APIError(409, exc.code, exc.message) from exc
        except LlmDisabled as exc:
            raise APIError(422, exc.code, exc.message, "kind") from exc
        except DiarizationUnavailable as exc:
            raise APIError(422, exc.code, exc.message, "kind") from exc
        return _analysis_out(row)

    @app.get("/api/v1/jobs/{job_id}/analysis", response_model=list[AnalysisOut])
    async def list_analysis(
        job_id: str,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(READ),
    ) -> list[AnalysisOut]:
        job = await session.get(Job, job_id)
        if job is None:
            raise APIError(404, "job_not_found", "job not found")
        rows = await session.scalars(
            select(AnalysisJob)
            .where(AnalysisJob.job_id == job_id)
            .order_by(AnalysisJob.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        return [_analysis_out(row) for row in rows]

    @app.get("/api/v1/analysis/{analysis_id}", response_model=AnalysisOut)
    async def get_analysis(
        analysis_id: str,
        manager: AnalysisManager = Depends(get_analysis_manager),
        _: Principal = Depends(READ),
    ) -> AnalysisOut:
        try:
            row = await manager.get(analysis_id)
        except AnalysisNotFound as exc:
            raise APIError(404, "analysis_not_found", "analysis not found") from exc
        return _analysis_out(row)

    @app.post("/api/v1/analysis/{analysis_id}/cancel", response_model=AnalysisOut)
    async def cancel_analysis(
        analysis_id: str,
        manager: AnalysisManager = Depends(get_analysis_manager),
        _: Principal = Depends(WRITE),
    ) -> AnalysisOut:
        try:
            await manager.cancel(analysis_id)
            row = await manager.get(analysis_id)
        except AnalysisNotFound as exc:
            raise APIError(404, "analysis_not_found", "analysis not found") from exc
        except AnalysisCancelled:  # pragma: no cover - defensive
            raise
        return _analysis_out(row)

    @app.get("/api/v1/jobs/{job_id}/diarization")
    async def get_diarization(
        job_id: str,
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(READ),
    ) -> dict[str, Any]:
        job = await session.get(Job, job_id)
        if job is None:
            raise APIError(404, "job_not_found", "job not found")
        row = await session.scalar(
            select(AnalysisJob)
            .where(
                AnalysisJob.job_id == job_id,
                AnalysisJob.kind == "diarization",
                AnalysisJob.status == "succeeded",
            )
            .order_by(AnalysisJob.finished_at.desc())
            .limit(1)
        )
        if row is None:
            raise APIError(404, "diarization_not_found", "no diarization for this job")
        artifact = await session.scalar(
            select(Artifact)
            .where(Artifact.job_id == job_id, Artifact.kind == "diarization")
            .order_by(Artifact.created_at.desc())
            .limit(1)
        )
        if artifact is None:
            raise APIError(410, "diarization_expired", "the diarization artifact has expired")
        try:
            raw = Path(artifact.path).read_bytes()
        except OSError as exc:
            raise APIError(
                410, "diarization_expired", "the diarization artifact is unreadable"
            ) from exc
        if artifact.sha256 and hashlib.sha256(raw).hexdigest() != artifact.sha256:
            raise APIError(410, "diarization_corrupt", "the diarization artifact is corrupt")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise APIError(
                410, "diarization_expired", "the diarization artifact is unreadable"
            ) from exc
        turns = [
            SpeakerTurn(
                start=float(turn["start"]),
                end=float(turn["end"]),
                speaker=str(turn["speaker"]),
                confidence=turn.get("confidence"),
            )
            for turn in payload.get("turns", [])
        ]
        rows = await session.scalars(
            select(Segment).where(Segment.job_id == job_id).order_by(Segment.idx)
        )
        segment_rows = list(rows)
        mapping = assign_speakers(
            [(row.idx, row.start_s, row.end_s) for row in segment_rows], turns
        )
        result = DiarizationResult(
            turns=turns,
            speaker_count=int(payload.get("speaker_count") or 0),
            backend=payload.get("backend") or {},
            warnings=list(payload.get("warnings") or []),
        )
        return {
            "analysis_id": row.id,
            "schema_version": payload.get("schema_version", "1"),
            "speaker_count": result.speaker_count,
            "backend": result.backend,
            "synthetic": bool((result.backend or {}).get("synthetic")),
            "turns": [asdict(turn) for turn in result.turns],
            "segments": [
                {
                    "index": segment.idx,
                    "start_s": segment.start_s,
                    "end_s": segment.end_s,
                    "text": (
                        segment.text_edited if segment.text_edited is not None else segment.text_raw
                    ),
                    "speaker": mapping.get(segment.idx),
                }
                for segment in segment_rows
            ],
            "warnings": result.warnings,
        }
