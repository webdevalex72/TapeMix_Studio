"""
Конфигурация приложения TapeMix Studio.

ЗАЧЕМ ЭТО ОТДЕЛЬНО ОТ domain/:
  В Clean Architecture настройки (пути к файлам, порты, переменные окружения,
  лимиты кэша) — это «детали окружения», а не бизнес-правила.
  Поэтому domain/ НЕ импортирует settings.py. Если ядру нужен какой-то параметр
  (например, список разрешённых расширений), внешний код сам передаёт его аргументом.

За счёт этого ядро легко тестировать с любыми значениями, не подменяя глобальные
переменные окружения.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# Корень проекта: на уровень выше папки backend/.
DEFAULT_BASE_DIR = Path(__file__).resolve().parent.parent


def _parse_paths_env(env_name: str) -> tuple[Path, ...]:
    """
    Читает список путей из переменной окружения (через os.pathsep, на macOS/Linux это ':').
    Если переменная пуста — возвращает пустой кортеж.
    """
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return ()
    return tuple(Path(part.strip()) for part in raw.split(os.pathsep) if part.strip())


def _parse_int_env(env_name: str, default: int) -> int:
    """Безопасно читает целое число из переменной окружения."""
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _parse_float_env(env_name: str, default: float) -> float:
    """Безопасно читает дробное число из переменной окружения."""
    raw = os.environ.get(env_name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class AppSettings:
    """
    Неизменяемый (frozen=True) снимок настроек сервера.

    frozen=True — это простая защита от случайных багов:
    никто по ходу работы программы не сможет случайно перезаписать settings.catalog_db_path.
    """

    base_dir: Path
    static_dir: Path
    index_html: Path
    catalog_db_path: Path
    host: str = "127.0.0.1"
    port: int = 8000

    # Если заданы через TAPEMIX_MUSIC_ROOTS — используются они.
    # Если кортеж пустой, адаптер (Шаг 4) возьмёт дефолтный список из clean_playlists.py.
    music_roots_override: tuple[Path, ...] = ()

    # Параметры производительности для сетевой шары SMB.
    scan_cache_ttl_sec: float = 300.0
    catalog_locate_max_depth: int = 3

    # Набор аудиорасширений по умолчанию (если адаптер не расширит его из export_tracklist.py).
    audio_extensions: frozenset[str] = frozenset(
        {
            ".flac",
            ".alac",
            ".m4a",
            ".mp3",
            ".wav",
            ".aiff",
            ".aif",
            ".ape",
            ".wv",
            ".dsf",
            ".dff",
            ".ogg",
            ".opus",
            ".aac",
            ".wma",
        }
    )

    # Служебные папки macOS / NAS, которые всегда пропускаем при обходе.
    skip_dirs: frozenset[str] = frozenset(
        {
            "@eadir",
            "#recycle",
            ".spotlight-v100",
            ".trashes",
            ".fseventsd",
            "__macosx",
        }
    )


def load_settings(base_dir: Path | None = None) -> AppSettings:
    """
    Собирает настройки из окружения с разумными значениями по умолчанию.

    Почему функция, а не просто глобальные переменные на уровне модуля:
    при импорте файла ничего не читается само по себе — настройки создаются явно
    в точке входа (Composition Root, app.py) или в тестах.
    """
    root = (base_dir or DEFAULT_BASE_DIR).resolve()
    static_dir = root / "static"
    raw_db = os.environ.get("TAPEMIX_CATALOG_DB", "").strip()
    catalog_db_path = Path(raw_db).expanduser() if raw_db else root / "music_catalog.db"

    return AppSettings(
        base_dir=root,
        static_dir=static_dir,
        index_html=static_dir / "index.html",
        catalog_db_path=catalog_db_path,
        host=os.environ.get("TAPEMIX_HOST", "127.0.0.1").strip() or "127.0.0.1",
        port=_parse_int_env("TAPEMIX_PORT", 8000),
        music_roots_override=_parse_paths_env("TAPEMIX_MUSIC_ROOTS"),
        scan_cache_ttl_sec=_parse_float_env("TAPEMIX_SCAN_CACHE_TTL", 300.0),
        catalog_locate_max_depth=_parse_int_env("TAPEMIX_CATALOG_MAX_DEPTH", 3),
    )