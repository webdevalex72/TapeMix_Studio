# backend/adapters/inbound/schemas.py
"""
HTTP-схемы запросов (Pydantic DTO) и функции сериализации доменных моделей в JSON.

Граница слоя:
  Pydantic используется ТОЛЬКО здесь — на входе HTTP. Ядро (`domain/`) и сценарии
  (`application/`) работают исключительно с чистыми `@dataclass(frozen=True)`.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from pydantic import BaseModel, Field

from backend.application.ports import (
    CatalogResolveResult,
    CatalogResolveSide,
    ImportedMakeM3U,
    LocatedTrackResult,
    ParseAndMatchResult,
    PlaylistDeleteResult,
    PlaylistPreviewResult,
    PlaylistScanResult,
    TracklistExportResult,
)
from backend.domain.models import (
    CatalogStatus,
    CatalogTrack,
    FolderListing,
    LibraryScanResult,
    MatchResult,
    SavedPlaylist,
    Track,
)

# ---------------------------------------------------------------------------
# Модели входящих HTTP-запросов
# ---------------------------------------------------------------------------


class ScanRequest(BaseModel):
    root: str
    rel: str = ""
    force: bool = False


class ParseMatchRequest(BaseModel):
    root: str
    rel: str
    text_a: str = ""
    text_b: str = ""


class SaveM3URequest(BaseModel):
    root: str
    rel: str = ""
    filename: str
    track_rels: list[str] = Field(default_factory=list)
    tracks_from_root: bool = False
    save_in_common_parent: bool = True
    overwrite: bool = False


class PlaylistScanRequest(BaseModel):
    root: str
    rel: str = ""
    extensions: list[str] | None = None


class PlaylistPreviewRequest(BaseModel):
    root: str
    rel_path: str


class PlaylistDeleteRequest(BaseModel):
    root: str
    rel_paths: list[str] = Field(default_factory=list)
    confirmed: bool = False


class CatalogResolveRequest(BaseModel):
    text: str
    category: str = ""
    hires_only: bool = False
    gap_sec: float = 2.0


class CatalogLocateRequest(BaseModel):
    root: str
    rel_path: str = ""
    folder: str = ""
    artist: str = ""
    album: str = ""
    title: str = ""
    track_num: str = ""
    disc: str = ""
    # Необязательное поле для прямой совместимости с обновлённым каталогом (ADR-001).
    file_rel_path: str | None = None


# ---------------------------------------------------------------------------
# Сериализаторы доменных моделей в обратную-совместимый JSON-контракт
# ---------------------------------------------------------------------------


def serialize_track(track: Track) -> dict[str, Any]:
    """Преобразует чистый `Track` в JSON-словарь без служебных `_n_*` полей."""
    return asdict(track)


def serialize_folder_listing(listing: FolderListing) -> dict[str, Any]:
    """Преобразует `FolderListing` в формат `/api/browse`."""
    return {
        "root": listing.root,
        "rel": listing.rel,
        "parent_rel": listing.parent_rel,
        "dirs": [asdict(d) for d in listing.dirs],
        "has_audio_files": listing.has_audio_files,
        "has_cue_files": listing.has_cue_files,
        "has_tracklists_json": listing.has_tracklists_json,
    }


def serialize_scan_result(result: LibraryScanResult) -> dict[str, Any]:
    """Преобразует `LibraryScanResult` в формат `/api/scan`."""
    return {
        "target_dir": result.target_dir,
        "rel": result.rel,
        "track_count": result.track_count,
        "album_count": result.album_count,
        "total_sec": result.total_sec,
        "total_duration": result.total_duration,
        "formats": list(result.formats),
        "cue_only_dirs": list(result.cue_only_dirs),
        "cached": result.cached,
        "tracks": [serialize_track(t) for t in result.tracks],
    }


def serialize_export_result(result: TracklistExportResult) -> dict[str, Any]:
    """Преобразует `TracklistExportResult` в формат `/api/export-tracklist`."""
    return {
        "ok": True,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "json_path": result.json_path,
        "md_path": result.md_path,
        "md_text": result.md_text,
    }


def serialize_imported_make_m3u(data: ImportedMakeM3U) -> dict[str, Any]:
    """Преобразует `ImportedMakeM3U` в формат `/api/import-make-m3u`."""
    return asdict(data)


def serialize_match_result(item: MatchResult) -> dict[str, Any]:
    """Преобразует `MatchResult` в JSON-словарь для конструктора сторон A/B."""
    return {
        "row_id": item.row_id,
        "raw": item.raw,
        "album_hint": item.album_hint,
        "disc_hint": item.disc_hint,
        "track_hint": item.track_hint,
        "title_hint": item.title_hint,
        "status": item.status,
        "track": serialize_track(item.track) if item.track is not None else None,
        "alternatives": [serialize_track(alt) for alt in item.alternatives],
        "score": item.score,
    }


def serialize_parse_and_match(result: ParseAndMatchResult) -> dict[str, Any]:
    """Преобразует `ParseAndMatchResult` в формат `/api/parse-and-match`."""
    return {
        "side_a": [serialize_match_result(r) for r in result.side_a],
        "side_b": [serialize_match_result(r) for r in result.side_b],
        "detected_split": result.detected_split,
        "split_text_a": result.split_text_a,
        "split_text_b": result.split_text_b,
    }


def serialize_saved_playlist(saved: SavedPlaylist) -> dict[str, Any]:
    """Преобразует `SavedPlaylist` в формат `/api/save-m3u`."""
    payload = asdict(saved)
    payload["ok"] = True
    return payload


def serialize_catalog_status(status: CatalogStatus) -> dict[str, Any]:
    """Преобразует `CatalogStatus` в формат `/api/catalog/status`."""
    data = asdict(status)
    data["categories"] = list(status.categories)
    return data


def serialize_catalog_track(track: CatalogTrack) -> dict[str, Any]:
    """
    Преобразует `CatalogTrack` в JSON-словарь для `/api/catalog/*`.

    Сохраняем `categories` строкой через запятую, как в старом API (`GROUP_CONCAT`),
    чтобы текущий `static/index.html` отображал их без единой правки.
    """
    data = asdict(track)
    data["categories"] = ",".join(track.categories)
    return data


def _serialize_resolve_side(side: CatalogResolveSide) -> dict[str, Any]:
    return {
        "items": [
            {
                "row_id": row.row_id,
                "raw": row.raw,
                "status": row.status,
                "track": serialize_catalog_track(row.track) if row.track is not None else None,
                "alternatives": [serialize_catalog_track(alt) for alt in row.alternatives],
            }
            for row in side.items
        ],
        "found_count": side.found_count,
        "total_count": side.total_count,
        "pure_sec": side.pure_sec,
        "pure_duration": side.pure_duration,
        "with_gaps_sec": side.with_gaps_sec,
        "with_gaps_duration": side.with_gaps_duration,
    }


def serialize_catalog_resolve(result: CatalogResolveResult) -> dict[str, Any]:
    """Преобразует `CatalogResolveResult` в формат `/api/catalog/resolve`."""
    return {
        "detected_split": result.detected_split,
        "side_a": _serialize_resolve_side(result.side_a),
        "side_b": _serialize_resolve_side(result.side_b),
        "total_input_lines": result.total_input_lines,
    }


def serialize_located_track(result: LocatedTrackResult) -> dict[str, Any]:
    """Преобразует `LocatedTrackResult` в формат `/api/catalog/locate-track`."""
    return {
        "ok": True,
        "rel": result.rel,
        "track": serialize_track(result.track),
    }


def serialize_playlist_scan(result: PlaylistScanResult) -> dict[str, Any]:
    """Преобразует `PlaylistScanResult` в формат `/api/playlists/scan`."""
    return {
        "scan_dir": result.scan_dir,
        "rel": result.rel,
        "count": result.count,
        "total_bytes": result.total_bytes,
        "total_size": result.total_size,
        "dlna_available": result.dlna_available,
        "dlna_summary": (
            asdict(result.dlna_summary)
            if result.dlna_summary is not None
            else None
        ),
        "items": [asdict(item) for item in result.items],
    }


def serialize_playlist_preview(result: PlaylistPreviewResult) -> dict[str, Any]:
    """Преобразует `PlaylistPreviewResult` в формат `/api/playlists/preview`."""
    return asdict(result)


def serialize_playlist_delete(result: PlaylistDeleteResult) -> dict[str, Any]:
    """Преобразует `PlaylistDeleteResult` в формат `/api/playlists/delete`."""
    return {
        "deleted": list(result.deleted),
        "sidecars_deleted": result.sidecars_deleted,
        "errors": [asdict(err) for err in result.errors],
    }