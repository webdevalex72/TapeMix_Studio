# backend/adapters/inbound/__init__.py
"""
Входящий адаптер (Inbound Adapter) — HTTP-слой на FastAPI.

Здесь живут только транспортные детали:
  - схемы запросов/ответов (Pydantic + сериализация доменных моделей);
  - единый перевод доменных ошибок в HTTP-статусы;
  - тонкие роуты, которые делегируют работу сценариям из `backend/application/`.
"""

from .deps import AppContainer, get_container
from .error_handlers import register_error_handlers
from .routes_builder import router as builder_router
from .routes_catalog import router as catalog_router
from .routes_library import router as library_router
from .routes_playlists import router as playlists_router

__all__ = [
    "AppContainer",
    "get_container",
    "register_error_handlers",
    "library_router",
    "builder_router",
    "catalog_router",
    "playlists_router",
]