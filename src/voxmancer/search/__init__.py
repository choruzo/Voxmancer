"""History search over SQLite FTS5 (M6.4).

The index is an external-content FTS5 table over ``segments`` maintained by
triggers. If the SQLite build lacks FTS5 the application degrades to a declared
``LIKE`` mode; it never pretends to rank results it cannot rank.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

_INDEX_SQL = [
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS segments_fts USING fts5(
        text_raw,
        text_edited,
        content='segments',
        content_rowid='id',
        tokenize='unicode61 remove_diacritics 2'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS segments_fts_ai AFTER INSERT ON segments BEGIN
        INSERT INTO segments_fts(rowid, text_raw, text_edited)
        VALUES (new.id, new.text_raw, new.text_edited);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS segments_fts_ad AFTER DELETE ON segments BEGIN
        INSERT INTO segments_fts(segments_fts, rowid, text_raw, text_edited)
        VALUES('delete', old.id, old.text_raw, old.text_edited);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS segments_fts_au AFTER UPDATE ON segments BEGIN
        INSERT INTO segments_fts(segments_fts, rowid, text_raw, text_edited)
        VALUES('delete', old.id, old.text_raw, old.text_edited);
        INSERT INTO segments_fts(rowid, text_raw, text_edited)
        VALUES (new.id, new.text_raw, new.text_edited);
    END
    """,
]

_WORD = re.compile(r"\S+")


class InvalidQuery(ValueError):
    pass


@dataclass(frozen=True)
class SearchHit:
    job_id: str
    segment_index: int
    start_s: float
    end_s: float
    snippet: str
    rank: float | None = None
    edited: bool = False
    matched_field: str = "raw"

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "segment_index": self.segment_index,
            "start_s": self.start_s,
            "end_s": self.end_s,
            "snippet": self.snippet,
            "rank": self.rank,
            "edited": self.edited,
            "matched_field": self.matched_field,
        }


@dataclass
class SearchPage:
    items: list[SearchHit] = field(default_factory=list)
    total: int = 0
    mode: str = "fts5"


async def ensure_index(session: AsyncSession) -> str:
    """Create the index/triggers if FTS5 exists. Returns ``fts5`` or ``like``."""
    try:
        existed = await session.scalar(
            text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='segments_fts'")
        )
        for statement in _INDEX_SQL:
            await session.execute(text(statement))
        if not existed:
            # A newly created external-content table is empty; rebuild it so
            # documents written before M6 are searchable.
            try:
                await session.execute(
                    text("INSERT INTO segments_fts(segments_fts) VALUES('rebuild')")
                )
            except OperationalError:
                pass
        await session.commit()
        return "fts5"
    except (OperationalError, SQLAlchemyError):
        await session.rollback()
        return "like"


async def rebuild_index(session: AsyncSession) -> bool:
    try:
        await session.execute(text("INSERT INTO segments_fts(segments_fts) VALUES('rebuild')"))
        await session.commit()
        return True
    except (OperationalError, SQLAlchemyError):
        await session.rollback()
        return False


async def optimize_index(session: AsyncSession) -> bool:
    """Merge FTS5 b-tree segments after deletions.

    This releases space for reuse without running ``VACUUM``, which would need
    an exclusive lock and could stall the service.
    """
    try:
        await session.execute(text("INSERT INTO segments_fts(segments_fts) VALUES('optimize')"))
        await session.commit()
        return True
    except (OperationalError, SQLAlchemyError):
        await session.rollback()
        return False


def build_match_query(query: str) -> str:
    """Turn user text into a safe FTS5 expression (AND of quoted tokens)."""
    tokens = [token for token in _WORD.findall(query.strip()) if token]
    if not tokens:
        raise InvalidQuery("empty query")
    if len(tokens) > 12:
        raise InvalidQuery("too many search terms (maximum 12)")
    if any(len(token) > 64 for token in tokens):
        raise InvalidQuery("search term is too long")
    parts: list[str] = []
    for index, token in enumerate(tokens):
        escaped = token.replace('"', '""')
        if index == len(tokens) - 1 and len(token) >= 2:
            parts.append(f'"{escaped}"*')
        else:
            parts.append(f'"{escaped}"')
    return " AND ".join(parts)


def _filters(
    *,
    status: str | None,
    model: str | None,
    language: str | None,
    date_from: datetime | None,
    date_to: datetime | None,
) -> tuple[list[str], dict[str, Any]]:
    clauses: list[str] = []
    params: dict[str, Any] = {}
    if status:
        clauses.append("j.status = :status")
        params["status"] = status
    if model:
        clauses.append("j.model_id = :model")
        params["model"] = model
    if language:
        clauses.append("(j.language = :language OR j.language_detected = :language)")
        params["language"] = language
    if date_from is not None:
        clauses.append("j.created_at >= :date_from")
        params["date_from"] = date_from.isoformat()
    if date_to is not None:
        clauses.append("j.created_at <= :date_to")
        params["date_to"] = date_to.isoformat()
    return clauses, params


_FROM = """
FROM segments_fts
JOIN segments s ON s.id = segments_fts.rowid
JOIN jobs j ON j.id = s.job_id
"""

_FROM_LIKE = """
FROM segments s
JOIN jobs j ON j.id = s.job_id
"""


async def search(
    session: AsyncSession,
    query: str,
    *,
    mode: str,
    status: str | None = None,
    model: str | None = None,
    language: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    limit: int = 25,
    offset: int = 0,
) -> SearchPage:
    limit = max(1, min(limit, 100))
    offset = max(0, offset)
    clauses, params = _filters(
        status=status,
        model=model,
        language=language,
        date_from=date_from,
        date_to=date_to,
    )
    if mode == "fts5":
        match = build_match_query(query)
        params.update({"match": match, "limit": limit, "offset": offset})
        where = " AND ".join(["segments_fts MATCH :match", "j.result_expired = 0", *clauses])
        try:
            total = await session.scalar(text(f"SELECT count(*) {_FROM} WHERE {where}"), params)
            rows = (
                await session.execute(
                    text(
                        f"""
                        SELECT s.job_id, s.idx, s.start_s, s.end_s,
                               snippet(segments_fts, 0, '[', ']', '…', 14) AS raw_snip,
                               snippet(segments_fts, 1, '[', ']', '…', 14) AS edited_snip,
                               bm25(segments_fts) AS rank,
                               CASE WHEN s.text_edited IS NULL THEN 0 ELSE 1 END AS edited
                        {_FROM}
                        WHERE {where}
                        ORDER BY rank, s.job_id, s.idx
                        LIMIT :limit OFFSET :offset
                        """
                    ),
                    params,
                )
            ).all()
        except OperationalError as exc:
            raise InvalidQuery("invalid search query") from exc
        items = []
        for row in rows:
            edited = bool(row.edited)
            raw_snip = row.raw_snip or ""
            edited_snip = row.edited_snip or ""
            raw_mark = "[" in raw_snip
            edited_mark = "[" in edited_snip
            if raw_mark and edited_mark:
                matched_field = "both"
                snippet = edited_snip
            elif edited_mark:
                matched_field = "edited"
                snippet = edited_snip
            elif raw_mark:
                matched_field = "raw"
                snippet = raw_snip
            else:
                matched_field = "edited" if edited else "raw"
                snippet = edited_snip if edited else raw_snip
            items.append(
                SearchHit(
                    job_id=row.job_id,
                    segment_index=int(row.idx),
                    start_s=float(row.start_s),
                    end_s=float(row.end_s),
                    snippet=snippet,
                    rank=float(row.rank) if row.rank is not None else None,
                    edited=edited,
                    matched_field=matched_field,
                )
            )
        return SearchPage(items=items, total=int(total or 0), mode="fts5")

    # Declared degraded mode: no ranking, snippet built from the matched text.
    pattern = f"%{query.strip()}%"
    params.update({"pattern": pattern, "limit": limit, "offset": offset})
    where = " AND ".join(
        [
            "(s.text_raw LIKE :pattern OR s.text_edited LIKE :pattern)",
            "j.result_expired = 0",
            *clauses,
        ]
    )
    total = await session.scalar(text(f"SELECT count(*) {_FROM_LIKE} WHERE {where}"), params)
    rows = (
        await session.execute(
            text(
                f"""
                SELECT s.job_id, s.idx, s.start_s, s.end_s, s.text_raw, s.text_edited
                {_FROM_LIKE}
                WHERE {where}
                ORDER BY s.job_id, s.idx
                LIMIT :limit OFFSET :offset
                """
            ),
            params,
        )
    ).all()
    items = []
    needle = query.strip().casefold()
    for row in rows:
        raw_match = needle in (row.text_raw or "").casefold()
        edited_match = row.text_edited is not None and needle in row.text_edited.casefold()
        if raw_match and edited_match:
            matched_field = "both"
            body = row.text_edited or row.text_raw
        elif edited_match:
            matched_field = "edited"
            body = row.text_edited or ""
        else:
            matched_field = "raw"
            body = row.text_raw
        items.append(
            SearchHit(
                job_id=row.job_id,
                segment_index=int(row.idx),
                start_s=float(row.start_s),
                end_s=float(row.end_s),
                snippet=_like_snippet(body, query),
                rank=None,
                edited=row.text_edited is not None,
                matched_field=matched_field,
            )
        )
    return SearchPage(items=items, total=int(total or 0), mode="like")


def _like_snippet(text_value: str, query: str, width: int = 60) -> str:
    lowered = text_value.casefold()
    position = lowered.find(query.strip().casefold())
    if position < 0:
        return text_value[: width * 2]
    start = max(0, position - width)
    end = min(len(text_value), position + len(query) + width)
    snippet = text_value[start:end]
    needle = text_value[position : position + len(query)]
    return snippet.replace(needle, f"[{needle}]", 1)
