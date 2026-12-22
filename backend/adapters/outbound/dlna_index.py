# backend/adapters/outbound/dlna_index.py
"""
Read-only адаптер к таблице PLAYLISTS внутри служебной базы MiniDLNA (`.dlna_files.db`).

Особенности Keenetic / MiniDLNA, учтённые здесь:
  1. В колонке `PATH` хранится внутренний путь роутера (`/tmp/mnt/<uuid>/Music/...`),
     поэтому сопоставление выполняется по относительному пути после `/<root.name>/`
     (с сохранением всех пробелов в именах папок и нормализацией NFC).
  2. В колонке `NAME` символ `&` может дважды экранироваться (`&amp;amp;`), поэтому
     ключом сопоставления ВСЕГДА служит `PATH`, а `NAME` хранится только для предупреждения в UI.
  3. Подключение открывается строго в режиме read-only (`?mode=ro`), с безопасным
     fallback на `?mode=ro&immutable=1` при ошибках блокировки SMB и без создания `-wal`/`-shm`.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from pathlib import Path

from backend.domain.m3u_rules import is_path_within_root
from backend.domain.models import DlnaPlaylistEntry, normalize_dlna_rel_path

_QUERY_PLAYLISTS = "SELECT NAME, PATH, ITEMS, FOUND, TIMESTAMP FROM PLAYLISTS"


def _parse_non_negative_int(raw: object) -> int:
    if raw is None or isinstance(raw, bool):
        return 0
    if isinstance(raw, (int, float)):
        return max(0, int(raw))
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return 0
        try:
            return max(0, int(float(text)))
        except ValueError:
            return 0
    return 0


def _parse_optional_timestamp(raw: object) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    return None


def _is_safe_relative_path(rel_path: str) -> bool:
    if not rel_path or "\x00" in rel_path:
        return False
    parts = rel_path.split("/")
    return all(part not in ("", ".", "..") for part in parts)


def extract_dlna_rel_path(raw_path: str, *, root_name: str = "Music") -> str | None:
    """
    Выделяет относительный путь плейлиста внутри папки `Music` из значения `PLAYLISTS.PATH`.
    Возвращает `None`, если путь относится к другой папке шары или некорректен.
    """
    clean = unicodedata.normalize("NFC", raw_path.replace("\\", "/").strip())
    if not clean or "\x00" in clean:
        return None

    if not clean.startswith("/"):
        rel = normalize_dlna_rel_path(clean)
        return rel if _is_safe_relative_path(rel) else None

    markers: list[str] = []
    if root_name.strip():
        markers.append(root_name.strip())
    if not any(m.casefold() == "music" for m in markers):
        markers.append("Music")

    for marker in markers:
        # Предпочтительный точный шаблон Keenetic Entware/MiniDLNA:
        # /tmp/mnt/<uuid>/<root_name>/<rel_path>
        m_mnt = re.match(
            rf"^/tmp/mnt/[^/]+/{re.escape(marker)}/(.+)$",
            clean,
            flags=re.IGNORECASE,
        )
        if m_mnt:
            rel = normalize_dlna_rel_path(m_mnt.group(1))
            if _is_safe_relative_path(rel):
                return rel

        parts = [part for part in clean.split("/") if part]
        marker_cf = marker.casefold()
        for idx, part in enumerate(parts):
            if part.casefold() == marker_cf and idx + 1 < len(parts):
                rel = normalize_dlna_rel_path("/".join(parts[idx + 1 :]))
                if _is_safe_relative_path(rel):
                    return rel
                break

    return None


class SqliteDlnaPlaylistIndex:
    """Реализует `DlnaPlaylistIndexPort` поверх `<root>/.dlna_files.db` в режиме read-only."""

    def __init__(
        self,
        *,
        db_filename: str = ".dlna_files.db",
        timeout_sec: float = 2.0,
    ) -> None:
        self._db_filename = db_filename
        self._timeout_sec = max(0.1, float(timeout_sec))

    def _read_rows(self, db_path: Path) -> list[tuple[object, ...]] | None:
        base_uri = db_path.as_uri()
        uris = (f"{base_uri}?mode=ro", f"{base_uri}?mode=ro&immutable=1")

        for idx, uri in enumerate(uris):
            conn: sqlite3.Connection | None = None
            try:
                conn = sqlite3.connect(uri, uri=True, timeout=self._timeout_sec)
                return conn.execute(_QUERY_PLAYLISTS).fetchall()
            except sqlite3.OperationalError as exc:
                msg = str(exc).lower()
                if "no such table" in msg or idx == len(uris) - 1:
                    return None
                continue
            except (sqlite3.Error, OSError, ValueError):
                return None
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except sqlite3.Error:
                        pass
        return None

    def load_playlists(self, root: Path) -> dict[str, DlnaPlaylistEntry] | None:
        """
        Читает таблицу `PLAYLISTS` из `<root>/.dlna_files.db` и сразу закрывает соединение.
        Возвращает `None`, если база отсутствует, является симлинком или недоступна.
        """
        db_path = root / self._db_filename
        try:
            if db_path.is_symlink():
                return None
            resolved_root = root.resolve(strict=False)
            resolved_db = db_path.resolve(strict=False)
            if not is_path_within_root(resolved_db, resolved_root):
                return None
            if not resolved_db.is_file():
                return None
        except OSError:
            return None

        rows = self._read_rows(resolved_db)
        if rows is None:
            return None

        root_name = resolved_root.name or root.name or "Music"
        entries: dict[str, DlnaPlaylistEntry] = {}

        for row in rows:
            if len(row) < 5:
                continue
            raw_name, raw_path, raw_items, raw_found, raw_ts = row[:5]
            if not isinstance(raw_path, str):
                continue
            rel_path = extract_dlna_rel_path(raw_path, root_name=root_name)
            if rel_path is None:
                continue

            entry = DlnaPlaylistEntry(
                rel_path=rel_path,
                name=raw_name if isinstance(raw_name, str) else "",
                items=_parse_non_negative_int(raw_items),
                found=_parse_non_negative_int(raw_found),
                timestamp=_parse_optional_timestamp(raw_ts),
            )
            prev = entries.get(rel_path)
            if prev is None or (
                entry.timestamp is not None
                and (prev.timestamp is None or entry.timestamp >= prev.timestamp)
            ):
                entries[rel_path] = entry

        return entries

    def get_file_mtime(self, root: Path, rel_path: str) -> float | None:
        """Возвращает `st_mtime` файла плейлиста (Unix epoch UTC) строго внутри `root`."""
        clean_rel = rel_path.replace("\\", "/").strip("/")
        if not clean_rel or "\x00" in clean_rel:
            return None
        try:
            resolved_root = root.resolve(strict=False)
            candidate = root / clean_rel
            if candidate.is_symlink():
                return None
            resolved_candidate = candidate.resolve(strict=False)
            if not is_path_within_root(resolved_candidate, resolved_root):
                return None
            if not resolved_candidate.is_file():
                return None
            return float(resolved_candidate.stat().st_mtime)
        except OSError:
            return None