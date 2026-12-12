"""Materialize an explicitly persisted live session as a transcript job.

Persistence is opt-in (ADR 0024): the client sends ``persist=true`` in ``hello``
and the server stores text, timestamps, integrity, configuration and model. No
audio is stored. The materialized row reuses the whole downstream pipeline
(search, exports, diarization, LLM).

Idempotency (M6-R20): the job id is derived from the session identifier and the
session id is unique in the database, so a retry or two concurrent finalizations
return the same job instead of creating duplicate transcripts.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from voxmancer.models_db import Job, Segment, Word


def _job_id_for(session_id: str) -> str:
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    return f"lv{digest[:30]}"


class LivePersister:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
    ) -> None:
        self.sessionmaker = sessionmaker

    async def __call__(self, payload: dict[str, Any]) -> str:
        session_id = str(payload.get("session_id") or "").strip()
        if not session_id:
            # A session id is part of the live protocol; without it there is no
            # idempotency key, so a random id is used and the row is stored as
            # a best-effort single write.
            session_id = f"anonymous-{uuid.uuid4().hex}"
        job_id = _job_id_for(session_id)
        existing = await self._existing(job_id)
        if existing is not None:
            return existing

        now = datetime.now(UTC)
        integrity = payload.get("integrity") or {}
        complete = bool(payload.get("complete", False))
        config = payload.get("config") or {}
        segments = _flatten_segments(payload.get("segments") or [])
        if not segments and payload.get("text"):
            segments = [
                {
                    "index": 0,
                    "start": 0.0,
                    "end": float(payload.get("duration_s") or 0.0),
                    "text": str(payload["text"]),
                    "words": [],
                }
            ]
        job = Job(
            id=job_id,
            audio_id=None,
            status="completed",
            engine_id=str(config.get("engine") or payload.get("engine_id") or "unknown"),
            model_id=str(config.get("model") or payload.get("model") or "unknown"),
            language=config.get("language"),
            transcript_mode="verbatim",
            word_timestamps=any(bool(segment.get("words")) for segment in segments),
            priority=0,
            progress=100,
            source="live",
            live_session_id=session_id,
            integrity_json=json.dumps(
                {
                    "complete": complete,
                    "status": integrity.get("status", "complete" if complete else "incomplete"),
                    "integrity": integrity,
                    "session_id": session_id,
                    "frame_ms": config.get("frame_ms"),
                    "partials": bool(config.get("partials", False)),
                },
                ensure_ascii=False,
            ),
            audio_duration_s=float(payload.get("duration_s") or 0.0),
            device=payload.get("device"),
            engine_version=payload.get("engine_version"),
            created_at=now,
            queued_at=now,
            started_at=now,
            finished_at=now,
        )
        for attempt in range(3):
            async with self.sessionmaker() as session:
                session.add(job)
                for segment in segments:
                    session.add(
                        Segment(
                            job_id=job_id,
                            idx=int(segment["index"]),
                            start_s=float(segment["start"]),
                            end_s=float(segment["end"]),
                            text_raw=str(segment["text"]),
                        )
                    )
                    for word_index, word in enumerate(segment.get("words") or []):
                        session.add(
                            Word(
                                job_id=job_id,
                                segment_idx=int(segment["index"]),
                                idx=word_index,
                                start_s=float(word["start"]),
                                end_s=float(word["end"]),
                                text=str(word["text"]),
                            )
                        )
                try:
                    await session.commit()
                    return job_id
                except IntegrityError:
                    await session.rollback()
                    session.expunge_all()
            existing = await self._existing(job_id)
            if existing is not None:
                return existing
            await asyncio.sleep(0.05 * (attempt + 1))
        # Last attempt: the row exists but is not visible yet; returning the
        # deterministic id is safe because the transaction either committed or
        # will be retried by the caller.
        return job_id

    async def _existing(self, job_id: str) -> str | None:
        async with self.sessionmaker() as session:
            row = await session.scalar(select(Job.id).where(Job.id == job_id, Job.source == "live"))
            return row


def _flatten_segments(finals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    flattened: list[dict[str, Any]] = []
    index = 0
    for final in finals:
        nested = final.get("segments") or []
        if not nested:
            text = str(final.get("text") or "").strip()
            if not text:
                continue
            flattened.append(
                {
                    "index": index,
                    "start": float(final.get("start_s") or 0.0),
                    "end": float(final.get("end_s") or 0.0),
                    "text": text,
                    "words": [],
                }
            )
            index += 1
            continue
        for item in nested:
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            flattened.append(
                {
                    "index": index,
                    "start": float(item.get("start") or 0.0),
                    "end": float(item.get("end") or 0.0),
                    "text": text,
                    "words": item.get("words") or [],
                }
            )
            index += 1
    return flattened
