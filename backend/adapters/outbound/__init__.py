# backend/adapters/outbound/__init__.py
"""Публичный экспорт outbound-адаптеров TapeMix Studio."""

from .legacy_clean_playlists import (
    LegacyCleanPlaylistsRepository,
    load_legacy_module,
)
from .legacy_export_tracklist import (
    AudioMetadata,
    LegacyTracklistExporter,
    load_export_tracklist_helpers,
)
from .legacy_make_m3u import AstLegacyMakeM3UReader, strip_mount_prefix
from .m3u_file_writer import AtomicM3UFileWriter
from .path_guard import LocalMusicRootGuard
from .smb_scanner import FilesystemFolderBrowser, SmbAudioScanner
from .sqlite_catalog import SmbReleaseDirLocator, SqliteCatalogRepository

__all__ = [
    "LocalMusicRootGuard",
    "FilesystemFolderBrowser",
    "SmbAudioScanner",
    "AtomicM3UFileWriter",
    "SqliteCatalogRepository",
    "SmbReleaseDirLocator",
    "load_legacy_module",
    "LegacyCleanPlaylistsRepository",
    "AudioMetadata",
    "LegacyTracklistExporter",
    "load_export_tracklist_helpers",
    "AstLegacyMakeM3UReader",
    "strip_mount_prefix",
]