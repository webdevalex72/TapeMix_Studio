# backend/adapters/outbound/sqlite_catalog.py
"""
Адаптеры работы с каталогом `music_catalog.db` (FTS5) и поиском папок релизов на SMB:
  - `SqliteCatalogRepository` — read-only SQLite + FTS5 (`CatalogRepositoryPort`).
  - `SmbReleaseDirLocator`    — поиск папки релиза с кэшированным индексом имён папок
                                (`ReleaseDirLocatorPort`), чтобы повторные клики «+ A / + B»
                                не запускали `os.walk` по сети каждый раз.

Задел по ADR-001:
  Если в таблице `tracks` уже добавлены колонки `file_rel_path`, `file_size`, `file_mtime`,
  репозиторий автоматически начнёт их читать. Если пока нет — спокойно вернёт `None`.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from collections.abc import Collection
from pathlib import Path
from typing import Any

from backend.domain.errors import InfrastructureError, NotFoundError
from backend.domain.m3u_rules import is_path_within_root
from backend.domain.models import CatalogStatus, CatalogTrack

_OPTIONAL_TRACK_COLUMNS = ("file_rel_path", "file_size", "file_mtime")


def _fts_sanitize_query(raw: str) -> str:
    """Готовит безопасный префиксный запрос для SQLite FTS5."""
    tokens = re.findall(r"[\wа-яёА-ЯЁ]+", raw or "", flags=re.UNICODE)
    if not tokens:
        return ""
    return " ".join(f'"{tok}"*' for tok in tokens)


def _opt_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _opt_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _split_categories(raw: Any) -> tuple[str, ...]:
    if not raw:
        return ()
    return tuple(part.strip() for part in str(raw).split(",") if part.strip())


class SqliteCatalogRepository:
    """Реализует `CatalogRepositoryPort` поверх локальной SQLite-базы (read-only)."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    def _open_ro(self) -> sqlite3.Connection:
        if not self._db_path.is_file():
            raise NotFoundError(
                f"База каталога не найдена: {self._db_path.name}. "
                "Положите music_catalog.db рядом с app.py."
            )
        try:
            # Path.as_uri() корректно экранирует пробелы, кириллицу и символы '#'/'?'
            db_uri = f"{self._db_path.resolve().as_uri()}?mode=ro"
            conn = sqlite3.connect(db_uri, uri=True)
            conn.row_factory = sqlite3.Row
            return conn
        except sqlite3.Error as exc:
            raise InfrastructureError(
                f"Не удалось открыть базу каталога {self._db_path.name}: {exc}"
            ) from exc

    @staticmethod
    def _detect_optional_columns(conn: sqlite3.Connection) -> set[str]:
        rows = conn.execute("PRAGMA table_info(tracks)").fetchall()
        existing = {str(r["name"]) for r in rows}
        return {col for col in _OPTIONAL_TRACK_COLUMNS if col in existing}

    def get_status(self) -> CatalogStatus:
        """Возвращает статус подключения и сводную статистику по music_catalog.db."""
        if not self._db_path.is_file():
            return CatalogStatus(available=False, path=str(self._db_path))

        conn: sqlite3.Connection | None = None
        try:
            conn = self._open_ro()
            releases_cnt = int(conn.execute("SELECT COUNT(*) FROM releases").fetchone()[0])
            tracks_cnt = int(conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0])
            artists_cnt = int(conn.execute("SELECT COUNT(*) FROM artists").fetchone()[0])
            categories = tuple(
                str(row[0])
                for row in conn.execute(
                    "SELECT DISTINCT category FROM release_categories ORDER BY category"
                ).fetchall()
                if row[0]
            )
            return CatalogStatus(
                available=True,
                path=str(self._db_path),
                artists=artists_cnt,
                releases=releases_cnt,
                tracks=tracks_cnt,
                categories=categories,
            )
        except (sqlite3.Error, InfrastructureError) as exc:
            return CatalogStatus(
                available=False,
                path=str(self._db_path),
                error=str(exc),
            )
        finally:
            if conn is not None:
                conn.close()

    def search(
        self,
        query: str,
        *,
        category: str = "",
        hires_only: bool = False,
        limit: int = 50,
    ) -> tuple[CatalogTrack, ...]:
        """Полнотекстовый поиск треков через FTS5-индекс `tracks_fts`."""
        fts_q = _fts_sanitize_query(query)
        if not fts_q:
            return ()

        clamped_limit = max(1, min(int(limit), 200))
        conn = self._open_ro()
        try:
            opt_cols = self._detect_optional_columns(conn)
            extra_select = ",\n            ".join(
                f"t.{col} AS {col}" if col in opt_cols else f"NULL AS {col}"
                for col in _OPTIONAL_TRACK_COLUMNS
            )

            sql = f"""
                SELECT
                    t.id,
                    t.release_id,
                    COALESCE(t.artist, r.artist_display) AS artist,
                    COALESCE(t.album, r.album) AS album,
                    COALESCE(t.year, r.year) AS year,
                    t.disc,
                    t.track_num,
                    t.title,
                    t.duration,
                    t.duration_sec,
                    t.format,
                    t.bit_depth,
                    t.sample_rate,
                    r.folder,
                    r.rel_path,
                    {extra_select},
                    (
                        SELECT GROUP_CONCAT(rc.category, ',')
                        FROM release_categories rc
                        WHERE rc.release_id = r.id
                    ) AS categories
                FROM tracks_fts f
                JOIN tracks t ON t.id = f.rowid
                JOIN releases r ON r.id = t.release_id
                WHERE tracks_fts MATCH ?
            """
            params: list[Any] = [fts_q]

            if category.strip():
                sql += """
                    AND EXISTS (
                        SELECT 1 FROM release_categories rc2
                        WHERE rc2.release_id = r.id AND UPPER(rc2.category) = UPPER(?)
                    )
                """
                params.append(category.strip())

            if hires_only:
                sql += " AND (t.bit_depth >= 24 OR t.format LIKE '%DSD%')"

            sql += (
                " ORDER BY artist COLLATE NOCASE, year, album COLLATE NOCASE,"
                " CAST(t.track_num AS INTEGER) LIMIT ?"
            )
            params.append(clamped_limit)

            rows = conn.execute(sql, params).fetchall()
            return tuple(
                CatalogTrack(
                    id=int(r["id"]),
                    release_id=int(r["release_id"]),
                    artist=str(r["artist"] or ""),
                    album=str(r["album"] or ""),
                    year=str(r["year"] or ""),
                    disc=str(r["disc"] or ""),
                    track_num=str(r["track_num"] or ""),
                    title=str(r["title"] or ""),
                    duration=str(r["duration"] or ""),
                    duration_sec=float(r["duration_sec"] or 0.0),
                    format=str(r["format"] or ""),
                    bit_depth=_opt_int(r["bit_depth"]),
                    sample_rate=_opt_int(r["sample_rate"]),
                    folder=str(r["folder"] or ""),
                    rel_path=str(r["rel_path"] or ""),
                    categories=_split_categories(r["categories"]),
                    file_rel_path=str(r["file_rel_path"]) if r["file_rel_path"] else None,
                    file_size=_opt_int(r["file_size"]),
                    file_mtime=_opt_float(r["file_mtime"]),
                )
                for r in rows
            )
        except sqlite3.Error as exc:
            raise InfrastructureError(f"Ошибка поиска по базе каталога: {exc}") from exc
        finally:
            conn.close()


class SmbReleaseDirLocator:
    """
    Находит папку релиза на шаре Music для записи из `music_catalog.db`.

    Сначала проверяет точный `rel_path` (и его родительскую папку), а если его нет —
    обращается к кэшированному индексу `folder_name_lower -> tuple[rel_paths]`,
    построенному с ограничением глубины `max_depth` и TTL.
    """

    def __init__(
        self,
        *,
        skip_dirs: Collection[str],
        max_depth: int = 3,
        cache_ttl_sec: float = 300.0,
    ) -> None:
        self._skip_dirs = frozenset(name.lower() for name in skip_dirs)
        self._max_depth = max(1, int(max_depth))
        self._cache_ttl_sec = max(0.0, float(cache_ttl_sec))
        self._lock = threading.Lock()
        self._folder_cache: dict[str, tuple[float, dict[str, tuple[str, ...]]]] = {}

    def invalidate(self, root: Path | None = None) -> None:
        """Сбрасывает кэш индекса папок."""
        with self._lock:
            if root is None:
                self._folder_cache.clear()
            else:
                self._folder_cache.pop(str(root), None)

    def _try_direct_rel(self, root: Path, raw_rel: str) -> str | None:
        rel_clean = raw_rel.replace("\\", "/").strip("/")
        if not rel_clean:
            return None

        candidates = [rel_clean]
        parent = Path(rel_clean).parent
        if str(parent) not in ("", "."):
            candidates.append(str(parent).replace("\\", "/"))

        for cand_rel in candidates:
            raw_cand = root / cand_rel
            try:
                resolved = raw_cand.resolve(strict=False)
                if not is_path_within_root(resolved, root):
                    continue
                if resolved.is_dir():
                    return os.path.relpath(resolved, start=root).replace(os.sep, "/")
            except OSError:
                continue
        return None

    def _get_folder_index(self, root: Path) -> dict[str, tuple[str, ...]]:
        root_str = str(root)
        now = time.monotonic()

        if self._cache_ttl_sec > 0:
            with self._lock:
                cached = self._folder_cache.get(root_str)
                if cached is not None and cached[0] > now:
                    return cached[1]

        index: dict[str, list[str]] = {}
        try:
            for dirpath, dirnames, _ in os.walk(root, followlinks=False):
                current = Path(dirpath)
                depth = len(current.relative_to(root).parts)
                if depth > self._max_depth:
                    dirnames[:] = []
                    continue
                dirnames[:] = sorted(
                    (d for d in dirnames if d.lower() not in self._skip_dirs),
                    key=str.lower,
                )
                if depth > 0:
                    rel_dir = os.path.relpath(current, start=root).replace(os.sep, "/")
                    index.setdefault(current.name.lower(), []).append(rel_dir)
        except OSError:
            return {}

        frozen_index = {key: tuple(paths) for key, paths in index.items()}
        with self._lock:
            if self._cache_ttl_sec > 0:
                self._folder_cache[root_str] = (
                    time.monotonic() + self._cache_ttl_sec,
                    frozen_index,
                )
        return frozen_index

    def find_release_dir(
        self,
        root: Path,
        *,
        rel_path: str = "",
        folder: str = "",
    ) -> str | None:
        if rel_path:
            direct = self._try_direct_rel(root, rel_path)
            if direct:
                return direct

        target_name = (folder or "").strip().lower()
        if not target_name:
            return None

        matches = self._get_folder_index(root).get(target_name)
        return matches[0] if matches else None