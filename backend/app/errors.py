"""Единый формат ошибок API.

Формат ответа: {"error": {"code": str, "message": str, "details"?: object}}.
ApiError — бросается из роутов; обработчик возвращает JSON с нужным статусом.
`details` — опциональная структура (например, результат guard_check).
"""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class ApiError(Exception):
    """Ошибка домена API с кодом и HTTP-статусом."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = status.HTTP_400_BAD_REQUEST,
        details: dict | None = None,
    ):
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details


def error_body(code: str, message: str, details: dict | None = None) -> dict:
    body: dict[str, Any] = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return body


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=error_body(exc.code, exc.message, exc.details),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        # первая ошибка — человекочитаемая сводка полей
        errs = exc.errors()
        if errs:
            first = errs[0]
            loc = ".".join(str(x) for x in first.get("loc", []) if x != "body")
            msg = str(first.get("msg", "некорректные данные"))
            if loc:
                msg = f"{loc}: {msg}"
        else:
            msg = "некорректные данные"
        code = getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", None) or 422
        return JSONResponse(status_code=code, content=error_body("validation", msg))
