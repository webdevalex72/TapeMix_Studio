# app.py
"""
app.py — Composition Root (единственная точка сборки зависимостей TapeMix Studio).

ВСЯ БИЗНЕС-ЛОГИКА ПЕРЕНЕСЕНА В `backend/`:
  - `backend/domain/`       — сущности, ошибки, парсер, матчер, правила .m3u (stdlib only).
  - `backend/application/`  — контракты (Ports) и сценарии использования (Use Cases).
  - `backend/adapters/`     — реализации портов (SMB, SQLite FTS5, ACL для легаси) и HTTP-роуты.

Запуск:
  pip install fastapi uvicorn mutagen
  python3 app.py
После запуска откройте http://127.0.0.1:8000
"""

from __future__ import annotations

import argparse

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from backend.adapters.inbound import (
    AppContainer,
    builder_router,
    catalog_router,
    library_router,
    playlists_router,
    register_error_handlers,
)
from backend.adapters.outbound import (
    AstLegacyMakeM3UReader,
    AtomicM3UFileWriter,
    FilesystemFolderBrowser,
    LegacyCleanPlaylistsRepository,
    LegacyTracklistExporter,
    LocalMusicRootGuard,
    SmbAudioScanner,
    SmbReleaseDirLocator,
    SqliteCatalogRepository,
    load_export_tracklist_helpers,
)
from backend.adapters.outbound.dlna_index import SqliteDlnaPlaylistIndex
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
from backend.settings import AppSettings, load_settings


def build_container(settings: AppSettings) -> AppContainer:
    """Создаёт все outbound-адаптеры и связывает их с Use Cases."""
    playlist_repo = LegacyCleanPlaylistsRepository(settings.base_dir)
    dlna_index = SqliteDlnaPlaylistIndex()
    root_candidates = (
        settings.music_roots_override or playlist_repo.get_default_root_candidates()
    )
    skip_dirs = settings.skip_dirs | playlist_repo.get_skip_dirs()

    audio_exts, metadata_reader = load_export_tracklist_helpers(settings.base_dir)
    allowed_audio_exts = settings.audio_extensions | audio_exts

    root_guard = LocalMusicRootGuard(root_candidates)
    folder_browser = FilesystemFolderBrowser(
        audio_extensions=allowed_audio_exts,
        skip_dirs=skip_dirs,
    )
    audio_scanner = SmbAudioScanner(
        metadata_reader,
        audio_extensions=allowed_audio_exts,
        skip_dirs=skip_dirs,
        cache_ttl_sec=settings.scan_cache_ttl_sec,
    )
    m3u_writer = AtomicM3UFileWriter()
    catalog_repo = SqliteCatalogRepository(settings.catalog_db_path)
    release_locator = SmbReleaseDirLocator(
        skip_dirs=skip_dirs,
        max_depth=settings.catalog_locate_max_depth,
        cache_ttl_sec=settings.scan_cache_ttl_sec,
    )
    tracklist_exporter = LegacyTracklistExporter(settings.base_dir)
    legacy_make_m3u = AstLegacyMakeM3UReader(settings.base_dir / "make_m3u.py")

    return AppContainer(
        settings=settings,
        root_guard=root_guard,
        playlist_repo=playlist_repo,
        legacy_make_m3u=legacy_make_m3u,
        # Library
        list_roots=ListRoots(root_guard),
        browse_folder=BrowseFolder(root_guard, folder_browser),
        scan_library=ScanLibrary(root_guard, audio_scanner),
        export_tracklist=ExportTracklist(root_guard, tracklist_exporter),
        # Builder
        import_make_m3u=ImportFromMakeM3U(legacy_make_m3u),
        parse_and_match=ParseAndMatchTracklist(root_guard, audio_scanner),
        save_m3u_side=SaveM3USide(
            root_guard,
            audio_scanner,
            m3u_writer,
            allowed_extensions=allowed_audio_exts,
        ),
        # Catalog
        get_catalog_status=GetCatalogStatus(catalog_repo),
        search_catalog=SearchCatalog(catalog_repo),
        resolve_tracklist=ResolveTracklist(catalog_repo),
        locate_catalog_track=LocateCatalogTrack(
            root_guard,
            release_locator,
            audio_scanner,
            single_scanner=audio_scanner,
        ),
        # Playlists
        scan_playlists=ScanPlaylists(
            root_guard,
            playlist_repo,
            dlna_index=dlna_index,
        ),
        preview_playlist=PreviewPlaylist(root_guard, playlist_repo),
        delete_playlists=DeletePlaylists(root_guard, playlist_repo),
    )


def create_app(
    settings: AppSettings | None = None,
    container: AppContainer | None = None,
) -> FastAPI:
    """Фабрика FastAPI-приложения (позволяет подставлять fake-контейнер в тестах)."""
    eff_settings = settings or load_settings()
    eff_container = container or build_container(eff_settings)

    application = FastAPI(
        title="TapeMix Studio (.m3u)",
        docs_url="/docs",
        redoc_url=None,
    )
    application.state.container = eff_container

    register_error_handlers(application)
    application.include_router(library_router)
    application.include_router(builder_router)
    application.include_router(catalog_router)
    application.include_router(playlists_router)

    if eff_settings.static_dir.is_dir():
        application.mount(
            "/static",
            StaticFiles(directory=str(eff_settings.static_dir)),
            name="static",
        )

    return application


app = create_app()


def main() -> None:
    import uvicorn

    settings = app.state.container.settings
    parser = argparse.ArgumentParser(
        description="TapeMix Studio — локальное веб-приложение для .m3u"
    )
    parser.add_argument(
        "--host",
        default=settings.host,
        help=f"Адрес привязки (по умолчанию {settings.host})",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=settings.port,
        help=f"Порт (по умолчанию {settings.port})",
    )
    args = parser.parse_args()

    print(f"TapeMix Studio: http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()