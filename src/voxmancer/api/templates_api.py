"""Declarative export template endpoints (M6.5)."""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import Depends, FastAPI
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from voxmancer.api.deps import ADMIN, Principal, get_session, get_settings
from voxmancer.api.errors import APIError
from voxmancer.export.templates import (
    BUILTIN_TEMPLATES,
    TemplateDefinition,
    serialize_definition,
)
from voxmancer.models_db import ExportTemplate
from voxmancer.settings import Settings


class TemplateOut(BaseModel):
    id: str
    name: str
    description: str | None
    format: str
    definition: dict[str, Any]
    builtin: bool


class TemplateCreate(BaseModel):
    definition: dict[str, Any] = Field(...)


def _out(definition: TemplateDefinition, *, identifier: str, builtin: bool) -> TemplateOut:
    payload = definition.model_dump()
    return TemplateOut(
        id=identifier,
        name=definition.name,
        description=definition.description,
        format=definition.format,
        definition=payload,
        builtin=builtin,
    )


def register_template_routes(app: FastAPI) -> None:
    @app.get("/api/v1/export-templates", response_model=list[TemplateOut])
    async def list_templates(
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(ADMIN),
    ) -> list[TemplateOut]:
        items = [
            _out(
                TemplateDefinition.validate_definition(payload),
                identifier=f"builtin:{payload['name']}",
                builtin=True,
            )
            for payload in BUILTIN_TEMPLATES.values()
        ]
        rows = await session.scalars(select(ExportTemplate).order_by(ExportTemplate.name))
        for row in rows:
            try:
                definition = TemplateDefinition.validate_definition(json.loads(row.definition_json))
            except ValueError:
                continue
            items.append(_out(definition, identifier=row.id, builtin=False))
        return items

    @app.post("/api/v1/export-templates", status_code=201, response_model=TemplateOut)
    async def create_template(
        payload: TemplateCreate,
        session: AsyncSession = Depends(get_session),
        settings: Settings = Depends(get_settings),
        _: Principal = Depends(ADMIN),
    ) -> TemplateOut:
        try:
            definition = TemplateDefinition.validate_definition(payload.definition)
        except ValueError as exc:
            raise APIError(422, "template_invalid", str(exc)) from exc
        if definition.name in BUILTIN_TEMPLATES:
            raise APIError(422, "template_invalid", "the name belongs to a built-in template")
        existing = await session.scalar(
            select(ExportTemplate).where(ExportTemplate.name == definition.name)
        )
        if existing is not None:
            raise APIError(409, "template_exists", "a template with that name already exists")
        total = await session.scalar(select(func.count()).select_from(ExportTemplate)) or 0
        if int(total) >= settings.export_max_templates:
            raise APIError(422, "template_limit", "the template limit has been reached")
        row = ExportTemplate(
            id=uuid.uuid4().hex,
            name=definition.name,
            description=definition.description,
            format=definition.format,
            definition_json=serialize_definition(definition),
        )
        session.add(row)
        await session.commit()
        await session.refresh(row)
        return _out(definition, identifier=row.id, builtin=False)

    @app.delete("/api/v1/export-templates/{template_id}", status_code=204)
    async def delete_template(
        template_id: str,
        session: AsyncSession = Depends(get_session),
        _: Principal = Depends(ADMIN),
    ) -> None:
        if template_id.startswith("builtin:"):
            raise APIError(422, "template_invalid", "built-in templates cannot be deleted")
        row = await session.get(ExportTemplate, template_id)
        if row is None:
            raise APIError(404, "template_not_found", "template not found")
        await session.delete(row)
        await session.commit()
