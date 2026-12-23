# backend/application/use_cases/playlists.py
"""Сценарии управления существующими плейлистами: поиск, предпросмотр, удаление."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from backend.application.ports import (
    DlnaPlaylistIndexPort,
    MusicRootPort,
    PlaylistDeleteError,
    PlaylistDeleteResult,
    PlaylistPreviewResult,
    PlaylistRepositoryPort,
    PlaylistScanResult,
)
from backend.domain.errors import ValidationError
from backend.domain.models import (
    DlnaPlaylistEntry,
    DlnaScanSummary,
    PlaylistInfo,
    classify_dlna_playlist_status,
    normalize_dlna_rel_path,
)


def _build_casefold_lookup(
    dlna_map: dict[str, DlnaPlaylistEntry],
) -> dict[str, DlnaPlaylistEntry | None]:
    """Строит регистронезависимый индекс с защитой от неоднозначных коллизий."""
    lookup: dict[str, DlnaPlaylistEntry | None] = {}
    for key, entry in dlna_map.items():
        cf = key.casefold()
        if cf in lookup:
            lookup[cf] = None
        else:
            lookup[cf] = entry
    return lookup


class ScanPlaylists:
    """Находит существующие файлы плейлистов внутри корня Music
    и сверяет их с MiniDLNA."""

    def __init__(
        self,
        roots: MusicRootPort,
        playlists: PlaylistRepositoryPort,
        *,
        dlna_index: DlnaPlaylistIndexPort | None = None,
    ) -> None:
        self._roots = roots
        self._playlists = playlists
        self._dlna_index = dlna_index

    def execute(
        self,
        raw_root: str,
        rel: str = "",
        extensions: Sequence[str] | None = None,
    ) -> PlaylistScanResult:
        root_path = self._roots.resolve_root(raw_root)
        scan_dir = (
            self._roots.resolve_subdir(root_path, rel) if rel.strip() else root_path
        )
        exts = self._playlists.normalize_extensions(extensions)
        if not exts:
            raise ValidationError("Не выбрано ни одного расширения плейлиста.")

        scan = self._playlists.scan(root_path, scan_dir, exts)
        if self._dlna_index is None:
            return scan

        dlna_map = self._dlna_index.load_playlists(root_path)
        dlna_available = dlna_map is not None
        casefold_map = _build_casefold_lookup(dlna_map) if dlna_map is not None else {}

        counts = {
            "indexed_ok": 0,
            "partial": 0,
            "stale": 0,
            "missing": 0,
            "unavailable": 0,
        }
        enriched_items: list[PlaylistInfo] = []

        for item in scan.items:
            if dlna_map is not None:
                key = normalize_dlna_rel_path(item.rel_path)
                entry = dlna_map.get(key)
                if entry is None:
                    entry = casefold_map.get(key.casefold())
                file_mtime = (
                    self._dlna_index.get_file_mtime(root_path, item.rel_path)
                    if entry is not None
                    else None
                )
                status = classify_dlna_playlist_status(
                    entry,
                    dlna_available=True,
                    file_mtime=file_mtime,
                )
            else:
                status = classify_dlna_playlist_status(None, dlna_available=False)

            counts[status.state] += 1
            enriched_items.append(replace(item, dlna=status))

        summary = DlnaScanSummary(
            available=dlna_available,
            indexed_ok=counts["indexed_ok"],
            partial=counts["partial"],
            stale=counts["stale"],
            missing=counts["missing"],
            unavailable=counts["unavailable"],
        )
        return replace(
            scan,
            items=tuple(enriched_items),
            dlna_available=dlna_available,
            dlna_summary=summary,
        )


class PreviewPlaylist:
    """Читает первые строки файла плейлиста для безопасного предпросмотра."""

    def __init__(
        self,
        roots: MusicRootPort,
        playlists: PlaylistRepositoryPort,
    ) -> None:
        self._roots = roots
        self._playlists = playlists

    def execute(self, raw_root: str, rel_path: str) -> PlaylistPreviewResult:
        root_path = self._roots.resolve_root(raw_root)
        rel_clean = (rel_path or "").strip().lstrip("/")
        if not rel_clean:
            raise ValidationError("Путь к файлу плейлиста пуст.")
        return self._playlists.preview(root_path, rel_clean)


class DeletePlaylists:
    """
    Удаляет выбранные плейлисты только при явном подтверждении пользователя.
    Поочерёдно собирает успехи, число удалённых AppleDouble-файлов и ошибки.
    """

    def __init__(
        self,
        roots: MusicRootPort,
        playlists: PlaylistRepositoryPort,
    ) -> None:
        self._roots = roots
        self._playlists = playlists

    def execute(
        self,
        raw_root: str,
        rel_paths: Sequence[str],
        *,
        confirmed: bool = False,
    ) -> PlaylistDeleteResult:
        if not confirmed:
            raise ValidationError("Удаление требует явного подтверждения.")
        root_path = self._roots.resolve_root(raw_root)

        deleted: list[str] = []
        sidecars_deleted = 0
        errors: list[PlaylistDeleteError] = []

        for raw_item in rel_paths:
            rel_clean = (raw_item or "").strip().lstrip("/")
            if not rel_clean:
                errors.append(
                    PlaylistDeleteError(rel_path=raw_item, error="Пустой путь.")
                )
                continue

            outcome = self._playlists.delete_one(root_path, rel_clean)
            if outcome.ok:
                deleted.append(rel_clean)
                sidecars_deleted += int(outcome.sidecar_deleted)
            else:
                errors.append(
                    PlaylistDeleteError(
                        rel_path=rel_clean,
                        error=outcome.error or "Неизвестная ошибка.",
                    )
                )

        return PlaylistDeleteResult(
            deleted=tuple(deleted),
            sidecars_deleted=sidecars_deleted,
            errors=tuple(errors),
        )
