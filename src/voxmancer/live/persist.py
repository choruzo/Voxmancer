"""Materialize an explicitly persisted live session as a transcript job.

Persistence is opt-in (ADR 0024): the client sends ``persist=true`` in ``hello``
and the server stores text, timestamps, integrity, configuration and model. No
audio is stored. The materialized row reuses the whole downstream pipeline
(search, exports, diarization, LLM).
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from voxmancer.models_db import Job, Segment, Word


class LivePersister:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
    ) -> None:
        self.sessionmaker = sessionmaker

    async def __call__(self, payload: dict[str, Any]) -> str:
        job_id = uuid.uuid4().hex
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
            integrity_json=json.dumps(
                {
                    "complete": complete,
                    "status": integrity.get("status", "complete" if complete else "incomplete"),
                    "integrity": integrity,
                    "session_id": payload.get("session_id"),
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
            await session.commit()
        return job_id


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
