# backend/adapters/inbound/deps.py
"""
Контейнер зависимостей (`AppContainer`) и провайдер для `FastAPI Depends()`.

Отказываемся от тяжёлых DI-фреймворков (YAGNI): все зависимости один раз собираются
в `app.py` (Composition Root), складываются в `app.state.container`, а роуты получают
их через простую зависимость `get_container`.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request

from backend.application.ports import (
    LegacyMakeM3UPort,
    MusicRootPort,
    PlaylistRepositoryPort,
)
from backend.application.use_cases import (
    BrowseFolder,
    DeletePlaylists,
    ExportTracklist,
    GetCatalogStatus,
    ImportFromMakeM3U,
    ListRoots,
    LocateCatalogTrack,
    ParseAndMatchTracklist,
    PreviewPlaylist,
    ResolveTracklist,
    SaveM3USide,
    ScanLibrary,
    ScanPlaylists,
    SearchCatalog,
)
from backend.settings import AppSettings


@dataclass(frozen=True)
class AppContainer:
    """Неизменяемый набор настроек, нужных портов и всех сценариев приложения."""

    settings: AppSettings
    root_guard: MusicRootPort
    playlist_repo: PlaylistRepositoryPort
    legacy_make_m3u: LegacyMakeM3UPort

    # Library Use Cases
    list_roots: ListRoots
    browse_folder: BrowseFolder
    scan_library: ScanLibrary
    export_tracklist: ExportTracklist

    # Builder Use Cases
    import_make_m3u: ImportFromMakeM3U
    parse_and_match: ParseAndMatchTracklist
    save_m3u_side: SaveM3USide

    # Catalog Use Cases
    get_catalog_status: GetCatalogStatus
    search_catalog: SearchCatalog
    resolve_tracklist: ResolveTracklist
    locate_catalog_track: LocateCatalogTrack

    # Playlists Use Cases
    scan_playlists: ScanPlaylists
    preview_playlist: PreviewPlaylist
    delete_playlists: DeletePlaylists


def get_container(request: Request) -> AppContainer:
    """Извлекает собранный `AppContainer` из состояния приложения FastAPI."""
    return request.app.state.container