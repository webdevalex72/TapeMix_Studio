# backend/application/use_cases/__init__.py
"""Публичный экспорт всех сценариев использования (Use Cases) TapeMix Studio."""

from .builder import (
    ImportFromMakeM3U,
    ParseAndMatchTracklist,
    SaveM3USide,
    format_tuples_text,
)
from .catalog import (
    GetCatalogStatus,
    LocateCatalogTrack,
    ResolveTracklist,
    SearchCatalog,
)
from .library import BrowseFolder, ExportTracklist, ListRoots, ScanLibrary
from .playlists import DeletePlaylists, PreviewPlaylist, ScanPlaylists

__all__ = [
    # library
    "ListRoots",
    "BrowseFolder",
    "ScanLibrary",
    "ExportTracklist",
    # builder
    "ImportFromMakeM3U",
    "ParseAndMatchTracklist",
    "SaveM3USide",
    "format_tuples_text",
    # catalog
    "GetCatalogStatus",
    "SearchCatalog",
    "ResolveTracklist",
    "LocateCatalogTrack",
    # playlists
    "ScanPlaylists",
    "PreviewPlaylist",
    "DeletePlaylists",
]