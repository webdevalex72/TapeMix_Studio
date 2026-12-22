"""
Публичный вход в слой domain — чистое ядро TapeMix Studio.

ВАЖНО:
  Ни один файл в этой папке НЕ импортирует FastAPI, Pydantic, sqlite3, mutagen,
  settings.py или старые скрипты. Только стандартная библиотека Python.

Если на ревью ты видишь в domain/ строку вроде `import fastapi` или `import sqlite3` —
это красный флаг: правило зависимостей нарушено.
"""

from .errors import (
    ConflictError,
    DomainError,
    InfrastructureError,
    NotFoundError,
    SecurityBoundaryError,
    ValidationError,
)
from .m3u_rules import (
    DEFAULT_AUDIO_EXTENSIONS,
    build_m3u_lines,
    choose_save_directory,
    estimate_total_duration,
    is_path_within_root,
    render_m3u_content,
    sanitize_m3u_filename,
    validate_audio_extension,
)
from .matcher import IndexedTrack, index_track, index_tracks, match_entries, match_entry
from .models import (
    CatalogStatus,
    CatalogTrack,
    DirEntry,
    FolderListing,
    LibraryScanResult,
    MatchResult,
    MatchStatus,
    ParsedEntry,
    ParsedTracklist,
    PlaylistInfo,
    SavedPlaylist,
    Track,
)
from .parser import parse_single_block
from .text_norm import (
    fmt_time,
    norm_compact,
    norm_loose,
    parse_disc_track,
    parse_track_no,
    strip_trailing_duration,
)

__all__ = [
    # errors
    "DomainError",
    "ValidationError",
    "NotFoundError",
    "ConflictError",
    "SecurityBoundaryError",
    "InfrastructureError",
    # models
    "Track",
    "CatalogTrack",
    "CatalogStatus",
    "ParsedEntry",
    "ParsedTracklist",
    "MatchStatus",
    "MatchResult",
    "LibraryScanResult",
    "DirEntry",
    "FolderListing",
    "PlaylistInfo",
    "SavedPlaylist",
    # text_norm
    "norm_loose",
    "norm_compact",
    "strip_trailing_duration",
    "parse_disc_track",
    "parse_track_no",
    "fmt_time",
    # parser
    "parse_single_block",
    # matcher
    "IndexedTrack",
    "index_track",
    "index_tracks",
    "match_entry",
    "match_entries",
    # m3u_rules
    "DEFAULT_AUDIO_EXTENSIONS",
    "sanitize_m3u_filename",
    "validate_audio_extension",
    "is_path_within_root",
    "choose_save_directory",
    "build_m3u_lines",
    "render_m3u_content",
    "estimate_total_duration",
]