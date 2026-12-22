# backend/adapters/inbound/error_handlers.py
"""
Единый маппер доменных исключений (`backend.domain.errors`) в HTTP-ответы.

ЗАЧЕМ ЭТО ОТДЕЛЬНО:
  Домен и Use Cases вообще не знают про HTTP-коды и FastAPI.
  Только здесь решается, что ValidationError -> 400, SecurityBoundaryError -> 403,
  NotFoundError -> 404, ConflictError -> 409, InfrastructureError -> 500.

Формат ответа всегда содержит ключ `"detail"`, потому что именно его читает
фронтенд (`data.detail`), плюс машиночитаемый `"code"` для отладки.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from backend.domain.errors import (
    ConflictError,
    DomainError,
    InfrastructureError,
    NotFoundError,
    SecurityBoundaryError,
    ValidationError,
)

# Порядок важен: более конкретные классы проверяем до базового DomainError.
_ERROR_STATUS_MAP: tuple[tuple[type[DomainError], int], ...] = (
    (ValidationError, 400),
    (SecurityBoundaryError, 403),
    (NotFoundError, 404),
    (ConflictError, 409),
    (InfrastructureError, 500),
)


def resolve_http_status(exc: DomainError) -> int:
    """Определяет HTTP-статус по типу доменного исключения."""
    for err_type, status_code in _ERROR_STATUS_MAP:
        if isinstance(exc, err_type):
            return status_code
    return 500


async def _handle_domain_error(_request: Request, exc: Exception) -> JSONResponse:
    """Переводит любое `DomainError` в JSON-ответ FastAPI."""
    assert isinstance(exc, DomainError)
    return JSONResponse(
        status_code=resolve_http_status(exc),
        content={
            "detail": exc.message,
            "code": exc.code,
        },
    )


def register_error_handlers(app: FastAPI) -> None:
    """Регистрирует глобальный обработчик ошибок ядра на экземпляре FastAPI."""
    app.add_exception_handler(DomainError, _handle_domain_error)