"""History search endpoint (M6.4)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import Depends, FastAPI, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from voxmancer.api.deps import READ, Principal, get_session
from voxmancer.api.errors import APIError
from voxmancer.search import InvalidQuery, search


def _parse_date(value: str | None, param: str) -> datetime | None:
    if value is None or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise APIError(422, "invalid_date", f"'{param}' must be an ISO 8601 date") from exc


def register_search_routes(app: FastAPI) -> None:
    @app.get("/api/v1/search")
    async def search_history(
        request: Request,
        q: str = Query(min_length=1, max_length=200),
        status_filter: str | None = Query(default=None, alias="status"),
        model: str | None = Query(default=None, max_length=120),
        language: str | None = Query(default=None, max_length=32),
        date_from: str | None = Query(default=None),
        date_to: str | None = Query(default=None),
        limit: int = Query(default=25, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(READ),
    ) -> dict[str, Any]:
        mode = getattr(request.app.state, "search_mode", "like")
        try:
            page = await search(
                session,
                q,
                mode=mode,
                status=status_filter,
                model=model,
                language=language,
                date_from=_parse_date(date_from, "date_from"),
                date_to=_parse_date(date_to, "date_to"),
                limit=limit,
                offset=offset,
            )
        except InvalidQuery as exc:
            raise APIError(400, "invalid_query", str(exc)) from exc
        return {
            "items": [hit.to_dict() for hit in page.items],
            "total": page.total,
            "mode": page.mode,
        }
