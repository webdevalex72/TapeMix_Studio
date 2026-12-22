# backend/adapters/inbound/routes_catalog.py
"""HTTP-роуты поиска и локализации треков из локальной БД `music_catalog.db` (FTS5)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from .deps import AppContainer, get_container
from .schemas import (
    CatalogLocateRequest,
    CatalogResolveRequest,
    serialize_catalog_resolve,
    serialize_catalog_status,
    serialize_catalog_track,
    serialize_located_track,
)

router = APIRouter(prefix="/api/catalog", tags=["catalog"])


@router.get("/status")
def api_catalog_status(container: AppContainer = Depends(get_container)):
    """Возвращает состояние подключения и статистику по `music_catalog.db`."""
    status = container.get_catalog_status.execute()
    return serialize_catalog_status(status)


@router.get("/search")
def api_catalog_search(
    q: str = Query(..., min_length=1),
    category: str = Query(""),
    hires_only: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    container: AppContainer = Depends(get_container),
):
    """Выполняет полнотекстовый поиск треков через SQLite FTS5."""
    items = container.search_catalog.execute(
        q,
        category=category,
        hires_only=hires_only,
        limit=limit,
    )
    return {
        "query": q,
        "count": len(items),
        "items": [serialize_catalog_track(item) for item in items],
    }


@router.post("/resolve")
def api_catalog_resolve(
    req: CatalogResolveRequest,
    container: AppContainer = Depends(get_container),
):
    """Сопоставляет вставленный треклист с `music_catalog.db` без обхода SMB."""
    result = container.resolve_tracklist.execute(
        req.text,
        category=req.category,
        hires_only=req.hires_only,
        gap_sec=req.gap_sec,
    )
    return serialize_catalog_resolve(result)


@router.post("/locate-track")
def api_catalog_locate_track(
    req: CatalogLocateRequest,
    container: AppContainer = Depends(get_container),
):
    """Находит реальный аудиофайл на диске для трека из `music_catalog.db`."""
    located = container.locate_catalog_track.execute(
        req.root,
        rel_path=req.rel_path,
        folder=req.folder,
        artist=req.artist,
        album=req.album,
        title=req.title,
        track_num=req.track_num,
        disc=req.disc,
        file_rel_path=req.file_rel_path,
    )
    return serialize_located_track(located)