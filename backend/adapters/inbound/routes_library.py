# backend/adapters/inbound/routes_library.py
"""HTTP-роуты главной страницы, конфигурации, обзора папок и сканирования медиатеки."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, JSONResponse

from backend.application.ports import LegacyMakeM3UData
from backend.domain.errors import DomainError

from .deps import AppContainer, get_container
from .schemas import (
    ScanRequest,
    serialize_catalog_status,
    serialize_export_result,
    serialize_folder_listing,
    serialize_scan_result,
)

router = APIRouter(tags=["library"])


@router.get("/", include_in_schema=False)
def serve_index(container: AppContainer = Depends(get_container)):
    """Отдаёт одностраничный интерфейс `static/index.html`."""
    index_html = container.settings.index_html
    if not index_html.is_file():
        return JSONResponse(
            status_code=500,
            content={"detail": "Файл static/index.html не найден."},
        )
    return FileResponse(index_html)


@router.get("/api/config")
def api_config(container: AppContainer = Depends(get_container)):
    """Возвращает стартовую конфигурацию для интерфейса без падения при мелких сбоях."""
    roots = list(container.list_roots.execute())
    active_root = roots[0] if roots else None

    try:
        mm_data = container.legacy_make_m3u.read_data()
    except DomainError:
        mm_data = LegacyMakeM3UData(exists=False)

    rel_ok: str | None = None
    if active_root and mm_data.rel_from_root:
        try:
            root_path = container.root_guard.resolve_root(active_root)
            container.root_guard.resolve_subdir(root_path, mm_data.rel_from_root)
            rel_ok = mm_data.rel_from_root
        except DomainError:
            rel_ok = None

    return {
        "roots": roots,
        "active_root": active_root,
        "extensions": list(container.playlist_repo.default_extensions()),
        "has_make_m3u": bool(mm_data.exists and (mm_data.side_a or mm_data.side_b)),
        "make_m3u_root": mm_data.default_root,
        "make_m3u_rel_root": rel_ok or mm_data.rel_from_root,
        "catalog": serialize_catalog_status(container.get_catalog_status.execute()),
    }


@router.get("/api/browse")
def api_browse(
    root: str = Query(...),
    rel: str = Query(""),
    container: AppContainer = Depends(get_container),
):
    """Возвращает список подпапок и признаки наличия аудио/.cue/tracklists.json."""
    listing = container.browse_folder.execute(root, rel)
    return serialize_folder_listing(listing)


@router.post("/api/scan")
def api_scan(
    req: ScanRequest,
    container: AppContainer = Depends(get_container),
):
    """Рекурсивно сканирует выбранную папку подборки и кэширует метаданные."""
    result = container.scan_library.execute(req.root, req.rel, force=req.force)
    return serialize_scan_result(result)


@router.post("/api/export-tracklist")
def api_export_tracklist(
    req: ScanRequest,
    container: AppContainer = Depends(get_container),
):
    """Запускает экспорт `tracklists.json` и `tracklists.md` для выбранной папки."""
    result = container.export_tracklist.execute(req.root, req.rel)
    return serialize_export_result(result)