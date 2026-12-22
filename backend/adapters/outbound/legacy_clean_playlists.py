# backend/adapters/outbound/legacy_clean_playlists.py
"""
Антикоррупционный адаптер (ACL) вокруг легаси-скрипта `clean_playlists.py`.

ЗАЧЕМ ТАКОЙ ПОДХОД:
  Старый CLI-скрипт `clean_playlists.py` остаётся нетронутым и продолжает работать
  из терминала. Но внутри нового бэкенда о нём знает ТОЛЬКО этот файл.
  Загрузка идёт через `importlib.util`, чтобы не засорять глобальный `sys.path`.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import types
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from backend.application.ports import (
    PlaylistDeleteOutcome,
    PlaylistPreviewResult,
    PlaylistScanResult,
)
from backend.domain.errors import (
    InfrastructureError,
    NotFoundError,
    SecurityBoundaryError,
    ValidationError,
)
from backend.domain.m3u_rules import is_path_within_root
from backend.domain.models import PlaylistInfo


def load_legacy_module(module_name: str, file_path: Path) -> types.ModuleType:
    """
    Безопасно загружает Python-модуль по точному пути без изменения `sys.path`.
    Повторные вызовы берут уже загруженный модуль из `sys.modules`.
    """
    existing = sys.modules.get(module_name)
    if existing is not None:
        return existing

    if not file_path.is_file():
        raise NotFoundError(f"Легаси-модуль не найден: {file_path}")

    spec = importlib.util.spec_from_file_location(module_name, str(file_path))
    if spec is None or spec.loader is None:
        raise InfrastructureError(f"Не удалось создать spec для модуля: {file_path}")

    module = importlib.util.module_from_spec(spec)
    # Регистрируем ДО exec_module, чтобы корректно отрабатывал @dataclass в Python 3.10+.
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        sys.modules.pop(module_name, None)
        raise InfrastructureError(f"Ошибка загрузки модуля {file_path.name}: {exc}") from exc

    return module


class LegacyCleanPlaylistsRepository:
    """Реализует `PlaylistRepositoryPort` поверх `clean_playlists.py`."""

    def __init__(self, base_dir: Path) -> None:
        self._module_path = base_dir / "clean_playlists.py"
        self._cp: Any | None = None

    def _module(self) -> Any:
        if self._cp is None:
            self._cp = load_legacy_module("clean_playlists", self._module_path)
        return self._cp

    def get_default_root_candidates(self) -> tuple[Path, ...]:
        """Возвращает стандартные пути монтирования шары Music из clean_playlists.py."""
        cp = self._module()
        return tuple(Path(p) for p in cp.DEFAULT_ROOT_CANDIDATES)

    def get_skip_dirs(self) -> frozenset[str]:
        """Возвращает служебные папки NAS/macOS, пропускаемые при обходе."""
        cp = self._module()
        return frozenset(str(d).lower() for d in cp.SKIP_DIRS)

    def default_extensions(self) -> tuple[str, ...]:
        """Поддерживаемые расширения плейлистов по умолчанию."""
        cp = self._module()
        return tuple(sorted(cp.DEFAULT_EXTENSIONS))

    def normalize_extensions(
        self,
        raw_extensions: Sequence[str] | None,
    ) -> frozenset[str]:
        """Нормализует список расширений через логику clean_playlists.py."""
        cp = self._module()
        if not raw_extensions:
            return frozenset(cp.DEFAULT_EXTENSIONS)
        parsed = cp.parse_extensions(",".join(raw_extensions))
        return frozenset(parsed)

    def scan(
        self,
        root: Path,
        scan_dir: Path,
        extensions: frozenset[str],
    ) -> PlaylistScanResult:
        """Рекурсивно находит файлы плейлистов внутри `scan_dir`."""
        cp = self._module()
        try:
            found = cp.find_playlists_iterative(scan_dir, set(extensions))
        except OSError as exc:
            raise InfrastructureError(f"Ошибка сканирования плейлистов: {exc}") from exc

        items: list[PlaylistInfo] = []
        total_bytes = 0
        for info in found:
            rel_from_root = os.path.relpath(info.path, start=root).replace(os.sep, "/")
            folder = os.path.dirname(rel_from_root)
            total_bytes += info.size_bytes
            items.append(
                PlaylistInfo(
                    rel_path=rel_from_root,
                    name=info.path.name,
                    folder=folder or "/",
                    size_bytes=info.size_bytes,
                    size=cp.format_size(info.size_bytes),
                    mtime=info.mtime_str,
                    entry_count=info.entry_count,
                    has_appledouble=info.appledouble is not None,
                )
            )

        rel = (
            ""
            if scan_dir == root
            else os.path.relpath(scan_dir, start=root).replace(os.sep, "/")
        )
        return PlaylistScanResult(
            scan_dir=str(scan_dir),
            rel=rel,
            count=len(items),
            total_bytes=total_bytes,
            total_size=cp.format_size(total_bytes),
            items=tuple(items),
        )

    def preview(self, root: Path, rel_path: str) -> PlaylistPreviewResult:
        """Безопасно читает начало файла плейлиста для предпросмотра."""
        cp = self._module()
        rel_clean = (rel_path or "").strip().lstrip("/")
        raw_target = root / rel_clean
        try:
            target = raw_target.resolve(strict=False)
        except OSError as exc:
            raise ValidationError(f"Некорректный путь плейлиста ({rel_clean}): {exc}") from exc

        if not is_path_within_root(target, root):
            raise SecurityBoundaryError("Путь вне корневой папки Music.")

        try:
            if raw_target.is_symlink() or not target.is_file():
                raise NotFoundError("Файл плейлиста не найден.")
        except OSError as exc:
            raise NotFoundError(f"Ошибка доступа к файлу плейлиста: {exc}") from exc

        if target.suffix.lower() not in cp.DEFAULT_EXTENSIONS:
            raise ValidationError("Неподдерживаемое расширение файла.")

        info = cp.inspect_playlist(target, root)
        try:
            content, truncated = cp.read_head_text(target, cp.MAX_PREVIEW_BYTES)
        except OSError as exc:
            raise InfrastructureError(f"Ошибка чтения файла: {exc}") from exc

        return PlaylistPreviewResult(
            rel_path=rel_clean,
            name=target.name,
            content=content,
            truncated=truncated,
            size=cp.format_size(info.size_bytes) if info else "н/д",
            entry_count=info.entry_count if info else None,
        )

    def delete_one(self, root: Path, rel_path: str) -> PlaylistDeleteOutcome:
        """
        Безопасно удаляет один плейлист и его AppleDouble-спутник (если найден).
        Не бросает исключений на ошибках конкретного файла, чтобы пакетное удаление
        смогло обработать остальные выбранные файлы.
        """
        cp = self._module()
        rel_clean = (rel_path or "").strip().lstrip("/")
        raw_target = root / rel_clean
        try:
            target = raw_target.resolve(strict=False)
        except OSError as exc:
            return PlaylistDeleteOutcome(ok=False, error=f"Некорректный путь: {exc}")

        if not is_path_within_root(target, root):
            return PlaylistDeleteOutcome(ok=False, error="Путь вне корневой папки.")
        if target.suffix.lower() not in cp.DEFAULT_EXTENSIONS:
            return PlaylistDeleteOutcome(
                ok=False, error="Расширение не относится к плейлистам."
            )

        try:
            if raw_target.is_symlink() or not target.is_file():
                return PlaylistDeleteOutcome(
                    ok=False, error="Файл не найден или является симлинком."
                )
        except OSError as exc:
            return PlaylistDeleteOutcome(ok=False, error=f"Ошибка доступа: {exc}")

        info = cp.inspect_playlist(target, root)
        if info is None:
            return PlaylistDeleteOutcome(
                ok=False, error="Не удалось прочитать свойства файла."
            )

        ok, sidecar_ok, err = cp.delete_playlist(info, root)
        if ok:
            return PlaylistDeleteOutcome(ok=True, sidecar_deleted=bool(sidecar_ok))
        return PlaylistDeleteOutcome(ok=False, error=err or "Неизвестная ошибка.")