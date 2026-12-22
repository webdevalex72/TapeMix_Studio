# backend/adapters/outbound/path_guard.py
"""
Реализация порта `MusicRootPort`: проверка корневых папок Music, защита от
path traversal (`../../`) и запрет работы через симлинки.

Все ошибки переводятся в доменные исключения (`ValidationError`, `SecurityBoundaryError`,
`NotFoundError`), поэтому HTTP-слой о них узнает только в `error_handlers.py`.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from backend.domain.errors import (
    NotFoundError,
    SecurityBoundaryError,
    ValidationError,
)
from backend.domain.m3u_rules import is_path_within_root


class LocalMusicRootGuard:
    """Проверяет доступность шары Music и контролирует границы путей на диске/SMB."""

    def __init__(self, candidates: Sequence[Path]) -> None:
        self._candidates = tuple(candidates)

    def detect_roots(self) -> tuple[str, ...]:
        """Возвращает существующие каталоги из списка кандидатов (без падения при OSError)."""
        found: list[str] = []
        seen: set[str] = set()
        for candidate in self._candidates:
            try:
                if candidate.is_dir():
                    resolved_str = str(candidate)
                    if resolved_str not in seen:
                        seen.add(resolved_str)
                        found.append(resolved_str)
            except OSError:
                continue
        return tuple(found)

    def resolve_root(self, raw_root: str) -> Path:
        """Проверяет и нормализует корневую папку Music."""
        cleaned = (raw_root or "").strip()
        if not cleaned:
            raise ValidationError("Папка Music не указана.")

        root = Path(cleaned).expanduser()
        try:
            if not root.exists() or not root.is_dir():
                raise ValidationError(f"Папка Music не найдена: {cleaned}")
            return root.resolve()
        except OSError as exc:
            raise ValidationError(f"Ошибка доступа к папке Music ({cleaned}): {exc}") from exc

    def resolve_subdir(self, root: Path, rel: str) -> Path:
        """Проверяет, что подпапка находится строго внутри root и существует."""
        rel_clean = (rel or "").strip().lstrip("/")
        try:
            target = (root / rel_clean).resolve(strict=False)
        except OSError as exc:
            raise ValidationError(f"Некорректный путь подпапки ({rel_clean}): {exc}") from exc

        if not is_path_within_root(target, root):
            raise SecurityBoundaryError("Доступ за пределами корневой папки запрещён.")

        try:
            if not target.exists() or not target.is_dir():
                raise NotFoundError(f"Папка не найдена: {rel_clean or root}")
        except OSError as exc:
            raise NotFoundError(f"Не удалось открыть папку ({rel_clean or root}): {exc}") from exc

        return target

    def resolve_audio_file(self, root: Path, base_dir: Path, rel_item: str) -> Path:
        """
        Проверяет аудиофайл:
          - конечный путь (с раскрытием промежуточных симлинков) внутри root;
          - сам файл не является симлинком;
          - файл существует и является обычным файлом.
        """
        item_clean = (rel_item or "").strip().lstrip("/")
        if not item_clean:
            raise ValidationError("Пустой путь к аудиофайлу.")

        raw_audio_path = base_dir / item_clean
        try:
            audio_path = raw_audio_path.resolve(strict=False)
        except OSError as exc:
            raise ValidationError(f"Некорректный путь к аудиофайлу ({item_clean}): {exc}") from exc

        if not is_path_within_root(audio_path, root):
            raise SecurityBoundaryError(f"Путь к аудиофайлу вне корневой папки: {item_clean}")

        try:
            if raw_audio_path.is_symlink() or not audio_path.is_file():
                raise ValidationError(f"Аудиофайл не найден: {item_clean}")
        except OSError as exc:
            raise ValidationError(f"Ошибка доступа к аудиофайлу ({item_clean}): {exc}") from exc

        return audio_path