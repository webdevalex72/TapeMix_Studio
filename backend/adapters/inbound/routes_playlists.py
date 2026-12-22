# backend/adapters/inbound/routes_playlists.py
"""HTTP-роуты управления существующими плейлистами: поиск, предпросмотр, удаление."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from .deps import AppContainer, get_container
from .schemas import (
    PlaylistDeleteRequest,
    PlaylistPreviewRequest,
    PlaylistScanRequest,
    serialize_playlist_delete,
    serialize_playlist_preview,
    serialize_playlist_scan,
)

router = APIRouter(prefix="/api/playlists", tags=["playlists"])


@router.post("/scan")
def api_playlists_scan(
    req: PlaylistScanRequest,
    container: AppContainer = Depends(get_container),
):
    """Ищет существующие файлы плейлистов в папке Music или выбранной подпапке."""
    result = container.scan_playlists.execute(
        req.root,
        req.rel,
        extensions=req.extensions,
    )
    return serialize_playlist_scan(result)


@router.post("/preview")
def api_playlists_preview(
    req: PlaylistPreviewRequest,
    container: AppContainer = Depends(get_container),
):
    """Читает первые строки файла плейлиста для безопасного предпросмотра."""
    preview = container.preview_playlist.execute(req.root, req.rel_path)
    return serialize_playlist_preview(preview)


@router.post("/delete")
def api_playlists_delete(
    req: PlaylistDeleteRequest,
    container: AppContainer = Depends(get_container),
):
    """Удаляет выбранные плейлисты при явном подтверждении (`confirmed=True`)."""
    result = container.delete_playlists.execute(
        req.root,
        req.rel_paths,
        confirmed=req.confirmed,
    )
    return serialize_playlist_delete(result)