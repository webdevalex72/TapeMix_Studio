# backend/application/ports.py
"""
Контракты (Ports) для взаимодействия Use Cases с внешним миром.

ЗАЧЕМ ЗДЕСЬ typing.Protocol (Dependency Inversion Principle):
  Сценарии в `use_cases/` зависят не от конкретных библиотек (sqlite3, mutagen,
  clean_playlists.py), а от узких контрактов (ISP — по 1–5 методов на порт).
  В бою их реализуют адаптеры из `backend/adapters/outbound/`, а в тестах —
  простые in-memory классы из `tests/fakes.py`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from backend.domain.models import (
    CatalogStatus,
    CatalogTrack,
    DlnaPlaylistEntry,
    DlnaScanSummary,
    FolderListing,
    LibraryScanResult,
    MatchResult,
    PlaylistInfo,
    Track,
)

# ---------------------------------------------------------------------------
# Модели результатов уровня application (для обмена между портами и Use Cases)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LegacyMakeM3UData:
    """Снимок данных, безопасно прочитанный из старого скрипта make_m3u.py."""

    exists: bool
    default_root: str | None = None
    rel_from_root: str | None = None
    side_a: tuple[tuple[str, ...], ...] = ()
    side_b: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class ImportedMakeM3U:
    """Готовый к вставке в редактор текст сторон A/B из make_m3u.py."""

    default_root: str | None
    rel_from_root: str | None
    text_a: str
    text_b: str


@dataclass(frozen=True)
class ParseAndMatchResult:
    """Итог разбора вставленных списков и их сопоставления с проиндексированной папкой."""

    side_a: tuple[MatchResult, ...]
    side_b: tuple[MatchResult, ...]
    detected_split: bool
    split_text_a: str | None
    split_text_b: str | None


@dataclass(frozen=True)
class TracklistExportResult:
    """Результат экспорта tracklists.json и tracklists.md для выбранной папки."""

    stdout: str
    stderr: str
    json_path: str
    md_path: str
    md_text: str


@dataclass(frozen=True)
class CatalogResolveRow:
    """Одна строка треклиста после быстрого поиска по music_catalog.db."""

    row_id: str
    raw: str
    status: Literal["found", "not_found"]
    track: CatalogTrack | None
    alternatives: tuple[CatalogTrack, ...]


@dataclass(frozen=True)
class CatalogResolveSide:
    """Сводка по одной стороне кассеты при резолве через каталог БД."""

    items: tuple[CatalogResolveRow, ...]
    found_count: int
    total_count: int
    pure_sec: float
    pure_duration: str
    with_gaps_sec: float
    with_gaps_duration: str


@dataclass(frozen=True)
class CatalogResolveResult:
    """Результат резолва целого вставленного треклиста через SQLite FTS5."""

    detected_split: bool
    side_a: CatalogResolveSide
    side_b: CatalogResolveSide
    total_input_lines: int


@dataclass(frozen=True)
class LocatedTrackResult:
    """Найденный на реальном диске аудиофайл для записи из каталога БД."""

    rel: str
    track: Track


@dataclass(frozen=True)
class PlaylistScanResult:
    """Итог поиска существующих файлов плейлистов на шаре."""

    scan_dir: str
    rel: str
    count: int
    total_bytes: int
    total_size: str
    items: tuple[PlaylistInfo, ...]
    dlna_available: bool = False
    dlna_summary: DlnaScanSummary | None = None


@dataclass(frozen=True)
class PlaylistPreviewResult:
    """Предпросмотр начала файла плейлиста."""

    rel_path: str
    name: str
    content: str
    truncated: bool
    size: str
    entry_count: int | None

    def delete_one(self, root: Path, rel_path: str) -> PlaylistDeleteOutcome:
        """Безопасно удаляет один файл плейлиста и его AppleDouble-спутник (если есть)."""
        ...


@dataclass(frozen=True)
class PlaylistDeleteOutcome:
    """Результат попытки удалить один файл плейлиста (включая AppleDouble-спутник)."""

    ok: bool
    sidecar_deleted: bool = False
    error: str | None = None


@dataclass(frozen=True)
class PlaylistDeleteError:
    """Ошибка удаления конкретного файла в пакетной операции."""

    rel_path: str
    error: str


@dataclass(frozen=True)
class PlaylistDeleteResult:
    """Итоговый отчёт пакетного удаления плейлистов."""

    deleted: tuple[str, ...]
    sidecars_deleted: int
    errors: tuple[PlaylistDeleteError, ...]


# ---------------------------------------------------------------------------
# Порты (интерфейсы внешних зависимостей)
# ---------------------------------------------------------------------------


class MusicRootPort(Protocol):
    """Проверка доступных корней Music и защита границ файловой системы."""

    def detect_roots(self) -> tuple[str, ...]:
        """Возвращает существующие на этой машине корневые папки Music."""
        ...

    def resolve_root(self, raw_root: str) -> Path:
        """Проверяет корень Music и возвращает нормализованный путь.
        Бросает ValidationError, если папка не найдена или путь пустой."""
        ...

    def resolve_subdir(self, root: Path, rel: str) -> Path:
        """Проверяет подпапку внутри root.
        Бросает SecurityBoundaryError при выходе за root и NotFoundError при отсутствии."""
        ...

    def resolve_audio_file(self, root: Path, base_dir: Path, rel_item: str) -> Path:
        """Проверяет, что аудиофайл лежит внутри root, не является симлинком и существует.
        Бросает SecurityBoundaryError или ValidationError."""
        ...


class FolderBrowserPort(Protocol):
    """Чтение содержимого одного каталога для окна выбора папки."""

    def list_folder(self, root: Path, target: Path) -> FolderListing:
        """Возвращает список подпапок и флаги наличия аудио/.cue/tracklists.json."""
        ...


class ReleaseDirLocatorPort(Protocol):
    """Поиск папки релиза на диске по подсказкам из music_catalog.db."""

    def find_release_dir(
        self,
        root: Path,
        *,
        rel_path: str = "",
        folder: str = "",
    ) -> str | None:
        """Возвращает относительный путь папки внутри root или None, если не найдена."""
        ...


class AudioScannerPort(Protocol):
    """Сканирование аудиофайлов с тегами, кэширование и чтение длительности."""

    def scan_directory(
        self,
        root: Path,
        target: Path,
        *,
        force: bool = False,
    ) -> LibraryScanResult:
        """Рекурсивно сканирует папку и возвращает проиндексированные треки."""
        ...

    def lookup_cached_duration(self, root: Path, rel_from_root: str) -> float | None:
        """Возвращает кэшированную длительность трека в секундах (в рамках root) или None."""
        ...

    def read_duration(self, audio_path: Path) -> float:
        """Читает длительность одного аудиофайла с диска (0.0 при невозможности)."""
        ...

class SingleFileScannerPort(Protocol):
    """Узкий контракт чтения метаданных строго одного аудиофайла без обхода папки."""

    def scan_file(self, root: Path, audio_path: Path) -> Track | None:
        """Читает теги и длительность одного аудиофайла без обхода соседей по папке.

        Контракт ошибок и возвращаемых значений:
          - SecurityBoundaryError: выход за пределы root или симлинк.
          - None: файл отсутствует, служебный (._*) или неподдерживаемого формата.
        """
        ...


class M3UWriterPort(Protocol):
    """Атомарная и безопасная запись .m3u-плейлиста на диск / SMB."""

    def write_m3u(
        self,
        root: Path,
        save_dir: Path,
        filename: str,
        content: str,
        *,
        overwrite: bool = False,
    ) -> Path:
        """Пишет UTF-8 LF файл в `save_dir / filename` и возвращает итоговый путь.

        Контракт ошибок:
          - SecurityBoundaryError: выход за пределы root или попытка перезаписать симлинк.
          - ConflictError: файл уже существует, а overwrite=False.
          - InfrastructureError: сбой ввода-вывода при записи.
        """
        ...


class CatalogRepositoryPort(Protocol):
    """Доступ к поисковому индексу коллекции (music_catalog.db / FTS5)."""

    def get_status(self) -> CatalogStatus:
        """Возвращает статус подключения и сводную статистику по каталогу."""
        ...

    def search(
        self,
        query: str,
        *,
        category: str = "",
        hires_only: bool = False,
        limit: int = 50,
    ) -> tuple[CatalogTrack, ...]:
        """Ищет треки по строке запроса с фильтрами категории и Hi-Res."""
        ...


class PlaylistRepositoryPort(Protocol):
    """Поиск, предпросмотр и безопасное удаление существующих плейлистов."""

    def default_extensions(self) -> tuple[str, ...]:
        """Возвращает поддерживаемые расширения плейлистов по умолчанию."""
        ...

    def normalize_extensions(
        self,
        raw_extensions: Sequence[str] | None,
    ) -> frozenset[str]:
        """Очищает и проверяет выбранный пользователем набор расширений."""
        ...

    def scan(
        self,
        root: Path,
        scan_dir: Path,
        extensions: frozenset[str],
    ) -> PlaylistScanResult:
        """Рекурсивно находит все плейлисты внутри scan_dir."""
        ...

    def preview(self, root: Path, rel_path: str) -> PlaylistPreviewResult:
        """Читает начало файла плейлиста для предпросмотра."""
        ...

    def delete_one(self, root: Path, rel_path: str) -> PlaylistDeleteOutcome:
        """Безопасно удаляет один файл плейлиста и его AppleDouble-спутник (если есть)."""
        ...

class DlnaPlaylistIndexPort(Protocol):
    """Узкий контракт read-only чтения таблицы PLAYLISTS из индекса MiniDLNA."""

    def load_playlists(self, root: Path) -> dict[str, DlnaPlaylistEntry] | None:
        """Возвращает карту `normalized_rel_path -> DlnaPlaylistEntry` или `None`, если индекс недоступен."""
        ...

    def get_file_mtime(self, root: Path, rel_path: str) -> float | None:
        """Возвращает Unix mtime файла плейлиста в пределах root (или `None`, если недоступен)."""
        ...


class TracklistExporterPort(Protocol):
    """Запуск экспорта tracklists.json / tracklists.md для выбранной папки."""

    def export(self, target: Path) -> TracklistExportResult:
        """Выполняет экспорт и возвращает логи + содержимое сгенерированного Markdown."""
        ...


class LegacyMakeM3UPort(Protocol):
    """Безопасное чтение конфигурации и списков из старого make_m3u.py."""

    def read_data(self) -> LegacyMakeM3UData:
        """Читает DEFAULT_ROOT, SIDE_A и SIDE_B без выполнения Python-кода."""
        ...