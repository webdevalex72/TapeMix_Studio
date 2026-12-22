# backend/adapters/inbound/routes_builder.py
"""HTTP-роуты конструктора кассет: импорт make_m3u.py, парсинг/матчинг и запись .m3u."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from .deps import AppContainer, get_container
from .schemas import (
    ParseMatchRequest,
    SaveM3URequest,
    serialize_imported_make_m3u,
    serialize_parse_and_match,
    serialize_saved_playlist,
)

router = APIRouter(prefix="/api", tags=["builder"])


@router.get("/import-make-m3u")
def api_import_make_m3u(container: AppContainer = Depends(get_container)):
    """Безопасно читает `SIDE_A` / `SIDE_B` из старого `make_m3u.py` через AST."""
    data = container.import_make_m3u.execute()
    return serialize_imported_make_m3u(data)


@router.post("/parse-and-match")
def api_parse_and_match(
    req: ParseMatchRequest,
    container: AppContainer = Depends(get_container),
):
    """Разбирает вставленные списки и сопоставляет их с аудиофайлами выбранной папки."""
    result = container.parse_and_match.execute(
        req.root,
        req.rel,
        text_a=req.text_a,
        text_b=req.text_b,
    )
    return serialize_parse_and_match(result)


@router.post("/save-m3u")
def api_save_m3u(
    req: SaveM3URequest,
    container: AppContainer = Depends(get_container),
):
    """Атомарно сохраняет чистый UTF-8 `.m3u` для стороны A или B."""
    saved = container.save_m3u_side.execute(
        req.root,
        req.rel,
        req.filename,
        req.track_rels,
        tracks_from_root=req.tracks_from_root,
        save_in_common_parent=req.save_in_common_parent,
        overwrite=req.overwrite,
    )
    return serialize_saved_playlist(saved)