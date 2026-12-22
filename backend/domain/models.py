"""
Модели данных (Entities и Value Objects) ядра TapeMix Studio.

ЧТО БЫЛО ПЛОХО РАНЬШЕ (антипаттерн Primitive Obsession):
  В старом app.py трек гонялся повсюду в виде обычного словаря `dict`.
  Не было понятно, какие ключи обязательны, а какие временные. Прямо в словарь
  подмешивались мусорные ключи вроде `_n_title`, `_c_title`, а перед отправкой в браузер
  их вырезал костыль `public_track()`. Опечатка в имени ключа всплывала только в рантайме.

КАК ПРАВИЛЬНО:
  Мы описываем данные строгими неизменяемыми `@dataclass(frozen=True)`.
  - Сразу видно, из чего состоит объект (IDE и mypy подскажут опечатки).
  - `frozen=True` и `tuple` вместо `list` не дают случайно изменить объект «по дороге».
  - Никаких служебных `_n_*` полей в модели трека больше нет!
  - И никаких Pydantic BaseModel здесь: Pydantic — это инструмент HTTP-валидации,
    он останется снаружи в `adapters/inbound/schemas.py`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

# Возможный статус сопоставления строки из вставленного списка с реальным файлом.
MatchStatus = Literal["exact", "ambiguous", "not_found"]


@dataclass(frozen=True)
class Track:
    """
    Реальный аудиофайл, найденный на диске (например, в сетевой папке Music).

    Используем id = rel_from_root, чтобы однозначно отличать два одинаковых названия
    из разных альбомов/изданий.
    """

    id: str
    rel_from_target: str
    rel_from_root: str
    folder: str
    rel_dir: str
    filename: str
    disc: int | None
    disc_raw: str
    track: int | None
    track_raw: str
    title: str
    artist: str
    album: str
    year: str
    duration_sec: float
    duration: str
    format: str
    bitrate_kbps: int | None = None
    sample_rate: int | None = None
    bit_depth: int | None = None


@dataclass(frozen=True)
class CatalogTrack:
    """
    Запись о треке из локальной SQLite-базы `music_catalog.db`.

    Почему это отдельная модель, а не тот же Track?
    Потому что Track — это уже найденный файл на SMB-шаре (у него есть проверенные
    rel_from_root и filename), а CatalogTrack — это строка из поискового индекса БД.
    У неё есть категории (FAV, HiRes...), но путь к конкретному файлу может быть
    ещё не известен, пока мы не локализуем трек на диске.

    Поля file_rel_path / file_size / file_mtime заложены с запасом по ADR-001:
    когда добавим их в build_catalog_db.py, кнопка «+ A / + B» начнёт находить
    файл мгновенно, без обхода SMB, и заработает дельта-синк с роутером Keenetic.
    """

    id: int
    release_id: int
    artist: str
    album: str
    year: str
    disc: str
    track_num: str
    title: str
    duration: str
    duration_sec: float
    format: str
    bit_depth: int | None
    sample_rate: int | None
    folder: str
    rel_path: str
    categories: tuple[str, ...] = ()
    file_rel_path: str | None = None
    file_size: int | None = None
    file_mtime: float | None = None


@dataclass(frozen=True)
class CatalogStatus:
    """Сводка состояния подключения к music_catalog.db для интерфейса."""

    available: bool
    path: str
    artists: int = 0
    releases: int = 0
    tracks: int = 0
    categories: tuple[str, ...] = ()
    error: str | None = None


@dataclass(frozen=True)
class ParsedEntry:
    """
    Одна строка треклиста, которую мы распознали из вставленного текста.
    Это ещё НЕ найденный файл — а только «подсказки» для матчера (альбом, номер, название).
    """

    raw: str
    album_hint: str = ""
    disc_hint: int | None = None
    track_hint: int | None = None
    title_hint: str = ""
    artist_hint: str = ""


@dataclass(frozen=True)
class ParsedTracklist:
    """
    Результат разбора текстового блока.

    Лучше вернуть такую понятную структуру, чем анонимный кортеж `(list, list, bool)`,
    где через месяц приходится вспоминать, что значит третий элемент.
    """

    side_a: tuple[ParsedEntry, ...]
    side_b: tuple[ParsedEntry, ...]
    was_split: bool


@dataclass(frozen=True)
class MatchResult:
    """
    Результат попытки сопоставить ParsedEntry с реальными треками на диске.

    alternatives хранит до 8 лучших кандидатов, чтобы пользователь мог вручную
    выбрать нужное издание (например, обычную версию или ремастер) в выпадающем списке.
    """

    row_id: str
    raw: str
    album_hint: str
    disc_hint: int | None
    track_hint: int | None
    title_hint: str
    status: MatchStatus
    track: Track | None
    alternatives: tuple[Track, ...]
    score: float


@dataclass(frozen=True)
class DirEntry:
    """Одна подпапка при навигации по каталогу Music."""

    name: str
    rel: str


@dataclass(frozen=True)
class FolderListing:
    """Содержимое одной директории для окна «Выбрать папку»."""

    root: str
    rel: str
    parent_rel: str | None
    dirs: tuple[DirEntry, ...]
    has_audio_files: bool
    has_cue_files: bool
    has_tracklists_json: bool


@dataclass(frozen=True)
class LibraryScanResult:
    """Результат сканирования выбранной папки медиатеки (с метаданными и всеми треками)."""

    root: str
    target_dir: str
    rel: str
    track_count: int
    album_count: int
    total_sec: float
    total_duration: str
    formats: tuple[str, ...]
    cue_only_dirs: tuple[str, ...]
    tracks: tuple[Track, ...]
    cached: bool = False


@dataclass(frozen=True)
class PlaylistInfo:
    """Краткая карточка существующего файла плейлиста (для вкладки «Плейлисты»)."""

    rel_path: str
    name: str
    folder: str
    size_bytes: int
    size: str
    mtime: str
    entry_count: int | None
    has_appledouble: bool


@dataclass(frozen=True)
class SavedPlaylist:
    """Итог успешного сохранения .m3u-файла стороны A или B."""

    path: str
    filename: str
    save_dir: str
    save_rel: str
    moved_to_common_parent: bool
    track_count: int
    total_sec: float
    total_duration: str