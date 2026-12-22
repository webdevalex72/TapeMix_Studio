# backend/application/use_cases/playlists.py
"""Сценарии управления существующими плейлистами: поиск, предпросмотр, удаление."""

from __future__ import annotations

from collections.abc import Sequence

from backend.application.ports import (
    MusicRootPort,
    PlaylistDeleteError,
    PlaylistDeleteResult,
    PlaylistPreviewResult,
    PlaylistRepositoryPort,
    PlaylistScanResult,
)
from backend.domain.errors import ValidationError


class ScanPlaylists:
    """Находит существующие файлы плейлистов внутри корня Music или подпапки."""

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
        return self._playlists.scan(root_path, scan_dir, exts)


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