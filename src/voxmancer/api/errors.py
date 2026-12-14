"""API package."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from voxmancer.api.body_limit import BodyTooLarge
from voxmancer.models import VoxmancerError


class APIError(Exception):
    def __init__(self, status_code: int, code: str, message: str, param: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.param = param


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI includes the full input for missing fields, including secrets.
        if request.url.path.startswith("/api/v1/llm/"):
            return JSONResponse(
                status_code=422,
                content={
                    "error": {"code": "invalid_provider", "message": "invalid provider settings"}
                },
            )
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(APIError)
    async def _api_error(_request: Request, exc: APIError) -> JSONResponse:
        body: dict[str, object] = {"code": exc.code, "message": exc.message}
        if exc.param is not None:
            body["param"] = exc.param
        return JSONResponse(status_code=exc.status_code, content={"error": body})

    @app.exception_handler(BodyTooLarge)
    async def _body_too_large(_request: Request, exc: BodyTooLarge) -> JSONResponse:
        return JSONResponse(
            status_code=413,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.exception_handler(VoxmancerError)
    async def _voxmancer_error(_request: Request, exc: VoxmancerError) -> JSONResponse:
        body: dict[str, object] = {"code": exc.code, "message": exc.message}
        if exc.param is not None:
            body["param"] = exc.param
        return JSONResponse(status_code=422, content={"error": body})
