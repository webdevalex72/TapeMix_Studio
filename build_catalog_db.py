#!/usr/bin/env python3
"""
Сборка и обслуживание единой SQLite-базы music_catalog.db из JSON-файлов коллекции
для поиска (FTS5) и точного подбора компиляций под кассеты и катушки.

Примеры запуска:
  # Автоматически собрать все .json из папки json_lists/
  python3 build_catalog_db.py --input-dir json_lists --db music_catalog.db

  # Явно задать метки категорий для конкретных файлов
  python3 build_catalog_db.py --files FAV=fav.json HiRes=hires.json Truffaz=tracklists_Truffaz_new.json

  # Миграция существующей БД (Шаг 7A): заполнить file_rel_path, file_size, file_mtime (сначала dry-run!)
  python3 build_catalog_db.py --db music_catalog.db --backfill-paths --music-root /Volumes/MediaServer-1/Music --dry-run
  python3 build_catalog_db.py --db music_catalog.db --backfill-paths --music-root /Volumes/MediaServer-1/Music --update-rel-path

  # Быстрый поиск по готовой базе
  python3 build_catalog_db.py --db music_catalog.db --search "Truffaz"

  # Выгрузить точный Markdown-треклист артиста (чтобы не терять треки)
  python3 build_catalog_db.py --db music_catalog.db --export-md "Erik Truffaz"
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_AUDIO_EXTENSIONS = frozenset(
    {
        ".flac",
        ".wav",
        ".aif",
        ".aiff",
        ".alac",
        ".m4a",
        ".mp3",
        ".wv",
        ".ape",
        ".dsf",
        ".dff",
        ".ogg",
        ".opus",
    }
)
_SKIP_DIRS = frozenset(
    {
        "@eadir",
        "#recycle",
        ".spotlight-v100",
        ".trashes",
        ".fseventsd",
        ".appledouble",
        "__pycache__",
        ".git",
    }
)
_DISC_DIR_RE = re.compile(
    r"^(?:cd|disc|disk|lp|side|part|vol|volume|ep|bonus|d)\s*\d*\b"
    r"|\b(?:cd|disc|disk)\s*\d+$"
    r"|^\d{1,2}$",
    re.IGNORECASE,
)
_DISC_TOKEN_RE = re.compile(r"(?:cd|disc|disk|d)\s*0*(\d{1,2})\b", re.IGNORECASE)
_DISC_TRACK_PREFIX_RE = re.compile(
    r"^(?:(?:cd|disc|disk|d)\s*)?(\d{1,2})[\-_.](\d{2,3})(?:\s*[-–—._)\]]+\s*|\s+)(.*)$",
    re.IGNORECASE,
)
_TRACK_PREFIX_RE = re.compile(
    r"^(\d{1,3})(?:\s*[-–—._)\]]+\s*|\s+)(.*)$"
)
_YEAR_RE = re.compile(r"(19|20)\d{2}")

_EXTRA_TRACK_COLUMNS: tuple[tuple[str, str], ...] = (
    ("file_rel_path", "TEXT"),
    ("file_size", "INTEGER"),
    ("file_mtime", "REAL"),
)


@dataclass(frozen=True)
class _DiskAudioFile:
    abs_path: Path
    rel_path: str
    size_bytes: int
    mtime: float
    disc_hint: int | None
    track_hint: int | None
    title_hint: str
    stem_norm: str


@dataclass(frozen=True)
class _DbTrackRow:
    id: int
    disc: str
    track_num: str
    title: str
    duration_sec: float
    file_rel_path: str | None


@dataclass
class _BackfillStats:
    releases_total: int = 0
    releases_located: int = 0
    releases_rel_updated: int = 0
    releases_missing: int = 0
    releases_ambiguous: int = 0
    tracks_already_filled: int = 0
    tracks_matched_filename: int = 0
    tracks_matched_tags: int = 0
    tracks_unmatched: int = 0
    tracks_ambiguous: int = 0


def normalize_text(value: str | None) -> str:
    """Нормализация строки для ключей дедупликации."""
    if not value:
        return ""
    s = value.lower().strip()
    s = re.sub(r"[\"'`“”‘’]+", "", s)
    s = re.sub(r"\s+", " ", s)
    return s


def normalize_artist_key(artist: str | None) -> str:
    """Унификация регистра и пробелов для группировки исполнителей."""
    return normalize_text(artist)


def _strip_diacritics(text: str) -> str:
    """Убирает диакритику для мягкого сопоставления латиницы и NFC/NFD-строк."""
    nfd = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")


def _norm_match(value: str | None) -> str:
    if not value:
        return ""
    s = _strip_diacritics(unicodedata.normalize("NFC", value).lower())
    s = re.sub(r"[’‘`´“”\"']+", "", s)
    s = re.sub(r"[\s_\-–—./\\:;,!?()\[\]{}]+", " ", s)
    return s.strip()


def _norm_compact(value: str | None) -> str:
    return re.sub(r"[^0-9a-zа-яё]+", "", _norm_match(value))


def _norm_rel_key(rel_path: str) -> str:
    return unicodedata.normalize("NFC", rel_path.replace("\\", "/").strip("/")).lower()


def _parse_int_prefix(raw: str | int | None) -> int | None:
    if raw is None:
        return None
    m = re.match(r"^\s*0*(\d+)", str(raw))
    return int(m.group(1)) if m else None


def _parse_disc_track_pair(disc_raw: str | None, track_raw: str | None) -> tuple[int | None, int | None]:
    d_no = _parse_int_prefix(disc_raw)
    t_text = (track_raw or "").strip()
    m_pair = re.match(r"^0*(\d{1,2})\s*[-_.]\s*0*(\d{1,3})$", t_text)
    if m_pair:
        if d_no is None:
            d_no = int(m_pair.group(1))
        return d_no, int(m_pair.group(2))
    return d_no, _parse_int_prefix(t_text)


def format_duration(seconds: float) -> str:
    """Форматирование секунд в M:SS или H:MM:SS."""
    total = round(seconds or 0)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def tape_fit_label(total_sec: float) -> str:
    """Ориентир под стандартные длины ленты."""
    mins = (total_sec or 0) / 60.0
    if mins <= 30:
        return "1 сторона C60 (<=30 мин)"
    if mins <= 45:
        return "1 сторона C90 (31–45 мин)"
    if mins <= 60:
        return "Кассета C60 целиком (46–60 мин)"
    if mins <= 90:
        return "Кассета C90 целиком (61–90 мин)"
    return "Более 90 мин (деление / катушка)"


def infer_category(path: Path) -> str:
    """Определение метки категории по имени файла."""
    stem = path.stem
    upper = stem.upper()
    for known in ("FAVNEW", "FAV", "HIRES", "COLLECTION", "RESEARCH"):
        if known in upper:
            return "HiRes" if known == "HIRES" else (
                known.capitalize() if known in ("COLLECTION", "RESEARCH") else known
            )
    return re.sub(r"^tracklists[_\-\s]*", "", stem, flags=re.IGNORECASE) or stem


def ensure_track_columns(conn: sqlite3.Connection) -> list[str]:
    """
    Идемпотентно добавляет колонки ADR-001 в существующую таблицу tracks,
    не пересоздавая БД и не теряя данные. Возвращает список добавленных колонок.
    """
    existing = {
        str(row[1])
        for row in conn.execute("PRAGMA table_info(tracks)").fetchall()
    }
    added: list[str] = []
    for col_name, col_type in _EXTRA_TRACK_COLUMNS:
        if col_name not in existing:
            conn.execute(f"ALTER TABLE tracks ADD COLUMN {col_name} {col_type}")
            added.append(col_name)

    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_tracks_file_rel_path ON tracks(file_rel_path)"
    )
    return added


def init_schema(conn: sqlite3.Connection) -> None:
    """Создание таблиц, индексов, FTS5 и представления для разных изданий."""
    conn.executescript(
        """
        PRAGMA foreign_keys = ON;

        CREATE TABLE IF NOT EXISTS artists (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            norm_key     TEXT UNIQUE NOT NULL,
            display_name TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS releases (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            dedup_key         TEXT UNIQUE NOT NULL,
            edition_group_key TEXT NOT NULL,
            artist_id         INTEGER NOT NULL REFERENCES artists(id),
            artist_display    TEXT NOT NULL,
            album             TEXT NOT NULL,
            year              TEXT,
            folder            TEXT,
            rel_path          TEXT,
            source            TEXT,
            formats_json      TEXT,
            total_size_mb     REAL,
            track_count       INTEGER,
            total_duration    TEXT,
            total_sec         REAL,
            tape_fit          TEXT
        );

        CREATE TABLE IF NOT EXISTS release_categories (
            release_id  INTEGER NOT NULL REFERENCES releases(id) ON DELETE CASCADE,
            category    TEXT NOT NULL,
            source_file TEXT,
            PRIMARY KEY (release_id, category)
        );

        CREATE TABLE IF NOT EXISTS tracks (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            release_id    INTEGER NOT NULL REFERENCES releases(id) ON DELETE CASCADE,
            disc          TEXT,
            track_num     TEXT,
            title         TEXT NOT NULL,
            artist        TEXT,
            album         TEXT,
            year          TEXT,
            duration      TEXT,
            duration_sec  REAL,
            codec         TEXT,
            bit_depth     INTEGER,
            sample_rate   INTEGER,
            bitrate_kbps  INTEGER,
            channels      INTEGER,
            format        TEXT,
            size_mb       REAL,
            file_rel_path TEXT,
            file_size     INTEGER,
            file_mtime    REAL
        );

        CREATE INDEX IF NOT EXISTS idx_releases_artist ON releases(artist_id);
        CREATE INDEX IF NOT EXISTS idx_releases_edition ON releases(edition_group_key);
        CREATE INDEX IF NOT EXISTS idx_tracks_release ON tracks(release_id);

        CREATE VIRTUAL TABLE IF NOT EXISTS tracks_fts USING fts5(
            artist,
            album,
            title,
            year,
            category,
            content='',
            tokenize='unicode61 remove_diacritics 2'
        );

        CREATE VIEW IF NOT EXISTS v_duplicate_editions AS
        SELECT
            edition_group_key,
            COUNT(*) AS editions_count,
            GROUP_CONCAT(id || ': ' || album || ' (' || IFNULL(year, '?') || ', ' || total_duration || ')', ' | ') AS editions
        FROM releases
        GROUP BY edition_group_key
        HAVING COUNT(*) > 1;
        """
    )
    ensure_track_columns(conn)


def get_or_create_artist(conn: sqlite3.Connection, artist_name: str) -> int:
    """Получение ID исполнителя или создание новой записи."""
    clean_name = (artist_name or "Unknown Artist").strip()
    norm_key = normalize_artist_key(clean_name)
    row = conn.execute(
        "SELECT id, display_name FROM artists WHERE norm_key = ?", (norm_key,)
    ).fetchone()
    if row:
        return row[0]
    cur = conn.execute(
        "INSERT INTO artists (norm_key, display_name) VALUES (?, ?)",
        (norm_key, clean_name),
    )
    last_id = cur.lastrowid
    if last_id is None:
        raise RuntimeError(f"Не удалось получить id для исполнителя: {clean_name}")
    return last_id


def _opt_file_rel(raw: Any) -> str | None:
    if not raw:
        return None
    cleaned = str(raw).replace("\\", "/").strip().strip("/")
    return cleaned or None


def _opt_int(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _opt_float(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def ingest_json(
    conn: sqlite3.Connection, json_path: Path, category: str
) -> tuple[int, int]:
    """Загружает один JSON-файл в БД. Возвращает (новых релизов, объединённых дублей)."""
    data: list[dict[str, Any]] = json.loads(json_path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{json_path}: ожидался JSON-массив релизов")

    added = 0
    merged = 0

    for item in data:
        artist_raw = (item.get("artist") or "Unknown Artist").strip()
        album_raw = (item.get("album") or "Unknown Album").strip()
        year_raw = str(item.get("year") or "").strip()
        tracks = item.get("tracks") or []
        track_count = int(item.get("track_count") or len(tracks))
        total_sec = float(
            item.get("total_sec")
            or sum(float(t.get("duration_sec") or 0) for t in tracks)
        )
        total_duration = item.get("total_duration") or format_duration(total_sec)

        artist_norm = normalize_artist_key(artist_raw)
        album_norm = normalize_text(album_raw)
        edition_group_key = f"{artist_norm}||{album_norm}"
        # Точный дубликат: совпадает исполнитель, альбом, год, кол-во треков и длина (до 1 сек)
        dedup_key = f"{edition_group_key}||{year_raw}||{track_count}||{round(total_sec)}"

        existing = conn.execute(
            "SELECT id FROM releases WHERE dedup_key = ?", (dedup_key,)
        ).fetchone()

        if existing:
            release_id = existing[0]
            merged += 1
        else:
            artist_id = get_or_create_artist(conn, artist_raw)
            formats_json = json.dumps(item.get("formats") or [], ensure_ascii=False)
            cur = conn.execute(
                """
                INSERT INTO releases (
                    dedup_key, edition_group_key, artist_id, artist_display,
                    album, year, folder, rel_path, source, formats_json,
                    total_size_mb, track_count, total_duration, total_sec, tape_fit
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dedup_key,
                    edition_group_key,
                    artist_id,
                    artist_raw,
                    album_raw,
                    year_raw,
                    item.get("folder") or "",
                    item.get("rel_path") or "",
                    item.get("source") or "",
                    formats_json,
                    float(item.get("total_size_mb") or 0),
                    track_count,
                    total_duration,
                    total_sec,
                    tape_fit_label(total_sec),
                ),
            )
            release_id = cur.lastrowid
            added += 1

            for t in tracks:
                file_rel_path = _opt_file_rel(t.get("file_rel_path") or t.get("rel_from_root"))
                file_size = _opt_int(
                    t.get("file_size") if t.get("file_size") is not None else t.get("size_bytes")
                )
                file_mtime = _opt_float(
                    t.get("file_mtime") if t.get("file_mtime") is not None else t.get("mtime")
                )
                conn.execute(
                    """
                    INSERT INTO tracks (
                        release_id, disc, track_num, title, artist, album, year,
                        duration, duration_sec, codec, bit_depth, sample_rate,
                        bitrate_kbps, channels, format, size_mb,
                        file_rel_path, file_size, file_mtime
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        release_id,
                        str(t.get("disc") or "").strip(),
                        str(t.get("track") or "").strip(),
                        str(t.get("title") or "").strip(),
                        str(t.get("artist") or artist_raw).strip(),
                        str(t.get("album") or album_raw).strip(),
                        str(t.get("year") or year_raw).strip(),
                        str(t.get("duration") or format_duration(t.get("duration_sec") or 0)),
                        float(t.get("duration_sec") or 0),
                        str(t.get("codec") or ""),
                        int(t["bit_depth"]) if t.get("bit_depth") is not None else None,
                        int(t["sample_rate"]) if t.get("sample_rate") is not None else None,
                        int(t["bitrate_kbps"]) if t.get("bitrate_kbps") is not None else None,
                        int(t["channels"]) if t.get("channels") is not None else None,
                        str(t.get("format") or ""),
                        float(t.get("size_mb") or 0),
                        file_rel_path,
                        file_size,
                        file_mtime,
                    ),
                )

        conn.execute(
            """
            INSERT OR IGNORE INTO release_categories (release_id, category, source_file)
            VALUES (?, ?, ?)
            """,
            (release_id, category, json_path.name),
        )

    return added, merged


# ---------------------------------------------------------------------------
# Backfill: заполнение file_rel_path, file_size, file_mtime с диска
# ---------------------------------------------------------------------------


def _is_within_root(path: Path, root_resolved: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(root_resolved)
        return True
    except ValueError:
        return False


def _is_disc_like_dir(name: str) -> bool:
    return bool(_DISC_DIR_RE.search(name.strip()))


def _parse_disc_from_parts(parts: tuple[str, ...]) -> int | None:
    for part in reversed(parts):
        m = _DISC_TOKEN_RE.search(part)
        if m:
            num = int(m.group(1))
            if 1 <= num <= 19:
                return num
        if re.fullmatch(r"0*[1-9]", part.strip()):
            return int(part.strip())
    return None


def _parse_filename_hints(rel_to_release: str) -> tuple[int | None, int | None, str]:
    p = Path(rel_to_release)
    stem = p.stem
    disc_hint = _parse_disc_from_parts(p.parts[:-1])
    track_hint: int | None = None
    title_hint = stem

    m_pair = _DISC_TRACK_PREFIX_RE.match(stem)
    if m_pair:
        d_val, t_val, rest = int(m_pair.group(1)), int(m_pair.group(2)), m_pair.group(3)
        if 1 <= d_val <= 19 and 1 <= t_val <= 199:
            disc_hint = disc_hint if disc_hint is not None else d_val
            track_hint = t_val
            title_hint = rest.strip() or stem
            return disc_hint, track_hint, title_hint

    m_track = _TRACK_PREFIX_RE.match(stem)
    if m_track:
        t_val, rest = int(m_track.group(1)), m_track.group(2)
        if 1 <= t_val <= 199:
            track_hint = t_val
            title_hint = rest.strip() or stem

    return disc_hint, track_hint, title_hint


def _is_audio_file_name(name: str) -> bool:
    if name.startswith("._") or name.startswith("."):
        return False
    return Path(name).suffix.lower() in _AUDIO_EXTENSIONS


def _build_folder_index(root_resolved: Path, max_depth: int) -> dict[str, list[str]]:
    index: dict[str, list[str]] = {}
    for dirpath, dirnames, _ in os.walk(root_resolved, followlinks=False):
        current = Path(dirpath)
        depth = len(current.relative_to(root_resolved).parts)
        if depth > max_depth:
            dirnames[:] = []
            continue
        dirnames[:] = sorted(
            (d for d in dirnames if d.lower() not in _SKIP_DIRS and not d.startswith(".")),
            key=str.lower,
        )
        if depth > 0:
            rel_dir = os.path.relpath(current, start=root_resolved).replace(os.sep, "/")
            index.setdefault(unicodedata.normalize("NFC", current.name).lower(), []).append(rel_dir)
    return index


def _safe_direct_release_dir(root_resolved: Path, raw_rel: str) -> str | None:
    rel_clean = (raw_rel or "").replace("\\", "/").strip("/")
    if not rel_clean:
        return None
    candidates = [rel_clean]
    parent = Path(rel_clean).parent
    if str(parent) not in ("", "."):
        candidates.append(str(parent).replace("\\", "/"))

    for cand in candidates:
        cand_path = root_resolved / cand
        if cand_path.is_symlink() or not _is_within_root(cand_path, root_resolved):
            continue
        if cand_path.is_dir():
            return os.path.relpath(cand_path.resolve(), start=root_resolved).replace(os.sep, "/")
    return None


def _collect_release_audio_files(
    release_dir: Path,
    root_resolved: Path,
    expected_tracks: int,
    album_name: str,
) -> list[_DiskAudioFile]:
    files: list[_DiskAudioFile] = []

    def scan_dir(cur: Path, depth: int) -> tuple[int, list[Path]]:
        found_here = 0
        subdirs: list[Path] = []
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if entry.is_symlink():
                        continue
                    name = entry.name
                    if entry.is_dir(follow_symlinks=False):
                        if name.lower() not in _SKIP_DIRS and not name.startswith("."):
                            subdirs.append(Path(entry.path))
                        continue
                    if not entry.is_file(follow_symlinks=False) or not _is_audio_file_name(name):
                        continue
                    abs_path = Path(entry.path)
                    if not _is_within_root(abs_path, root_resolved):
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    rel_from_root = os.path.relpath(abs_path, start=root_resolved).replace(os.sep, "/")
                    rel_to_release = os.path.relpath(abs_path, start=release_dir).replace(os.sep, "/")
                    disc_h, track_h, title_h = _parse_filename_hints(rel_to_release)
                    files.append(
                        _DiskAudioFile(
                            abs_path=abs_path,
                            rel_path=rel_from_root,
                            size_bytes=st.st_size,
                            mtime=float(st.st_mtime),
                            disc_hint=disc_h,
                            track_hint=track_h,
                            title_hint=title_h,
                            stem_norm=_norm_match(abs_path.stem),
                        )
                    )
                    found_here += 1
        except OSError:
            return 0, []
        return found_here, sorted(subdirs, key=lambda p: p.name.lower())

    direct_count, top_subdirs = scan_dir(release_dir, 0)
    if not top_subdirs:
        return files

    album_norm = _norm_match(album_name)
    disc_subdirs = [d for d in top_subdirs if _is_disc_like_dir(d.name)]
    if disc_subdirs:
        targets = disc_subdirs
    elif direct_count < expected_tracks:
        matching_album = [d for d in top_subdirs if album_norm and album_norm in _norm_match(d.name)]
        if matching_album:
            targets = matching_album
        elif len(top_subdirs) <= 6:
            targets = top_subdirs
        else:
            targets = []
    else:
        targets = []

    for sub in targets:
        _, nested = scan_dir(sub, 1)
        for sub2 in nested:
            if _is_disc_like_dir(sub2.name):
                scan_dir(sub2, 2)

    return files


def _score_release_candidate(
    rel_dir: str,
    *,
    artist: str,
    album: str,
    year: str,
    track_count: int,
    audio_count: int,
) -> float:
    score = 0.0
    rel_norm = _norm_match(rel_dir)
    artist_norm = _norm_match(artist)
    album_norm = _norm_match(album)
    dir_name_norm = _norm_match(Path(rel_dir).name)

    if artist_norm and artist_norm in rel_norm:
        score += 40.0
    if album_norm and album_norm in dir_name_norm:
        score += 25.0
    if year and year in Path(rel_dir).name:
        score += 15.0
    if audio_count > 0:
        if audio_count == track_count:
            score += 30.0
        else:
            score -= min(25.0, float(abs(audio_count - track_count)) * 2.0)
    else:
        score -= 100.0
    return score


def _title_similarity_score(query_title: str, cand_title: str, *, artist_norm: str = "") -> float:
    q_norm = _norm_match(query_title)
    c_norm = _norm_match(cand_title)
    if not q_norm or not c_norm:
        return 0.0

    # Убираем префикс исполнителя с обеих сторон, если строка имеет вид "Artist - Title"
    if artist_norm:
        prefix = f"{artist_norm} "
        if q_norm.startswith(prefix):
            stripped_q = q_norm[len(artist_norm) :].strip()
            if stripped_q:
                q_norm = stripped_q
        if c_norm.startswith(prefix):
            stripped_c = c_norm[len(artist_norm) :].strip()
            if stripped_c:
                c_norm = stripped_c

    if c_norm == q_norm:
        return 100.0

    q_compact = _norm_compact(q_norm)
    c_compact = _norm_compact(c_norm)
    if q_compact and c_compact and q_compact == c_compact:
        return 90.0

    q_words = set(q_norm.split())
    c_words = set(c_norm.split())
    if q_words and c_words and q_words.issubset(c_words):
        coverage = len(q_words) / max(1, len(c_words))
        return 65.0 if coverage >= 0.5 else 40.0
    if c_words and q_words and c_words.issubset(q_words):
        coverage = len(c_words) / max(1, len(q_words))
        return 55.0 if coverage >= 0.5 else 30.0
    return 0.0


def _score_filename_match(track: _DbTrackRow, audio: _DiskAudioFile, artist_norm: str) -> float:
    title_score = max(
        _title_similarity_score(track.title, audio.title_hint, artist_norm=artist_norm),
        _title_similarity_score(track.title, audio.stem_norm, artist_norm=artist_norm) * 0.98,
    )

    score = title_score
    db_d, db_t = _parse_disc_track_pair(track.disc, track.track_num)
    if db_t is not None and audio.track_hint is not None:
        score += 35.0 if db_t == audio.track_hint else -20.0
    if db_d is not None and audio.disc_hint is not None:
        score += 15.0 if db_d == audio.disc_hint else -25.0
    return score


def _read_audio_tags_optional(abs_path: Path) -> tuple[str, int | None, int | None, float | None]:
    """Читает title/disc/track/duration через mutagen (если установлен)."""
    import mutagen  # type: ignore[import-not-found]

    audio_raw = mutagen.File(str(abs_path), easy=False)
    duration: float | None = None
    if audio_raw is not None and getattr(audio_raw, "info", None) is not None:
        length = getattr(audio_raw.info, "length", None)
        if length is not None:
            duration = float(length)

    title = ""
    disc_no: int | None = None
    track_no: int | None = None
    easy = mutagen.File(str(abs_path), easy=True)
    if easy is not None and hasattr(easy, "get"):
        t_vals = easy.get("title") or []
        if t_vals:
            title = str(t_vals[0]).strip()
        tr_vals = easy.get("tracknumber") or []
        if tr_vals:
            track_no = _parse_int_prefix(str(tr_vals[0]))
        ds_vals = easy.get("discnumber") or []
        if ds_vals:
            disc_no = _parse_int_prefix(str(ds_vals[0]))
    return title, disc_no, track_no, duration


def _assign_one_to_one(
    tracks: list[_DbTrackRow],
    files: list[_DiskAudioFile],
    score_fn: Any,
    *,
    min_score: float,
    min_margin: float = 10.0,
) -> tuple[dict[int, tuple[_DiskAudioFile, float]], set[int]]:
    """
    Жадное однозначное сопоставление 1-к-1: защищает от привязки нескольких треков
    к одному файлу (например, однофайловому .cue-образу).
    """
    matrix: list[list[float]] = [
        [float(score_fn(tr, fl)) for fl in files]
        for tr in tracks
    ]
    candidates: list[tuple[float, int, int]] = []
    for ti, row in enumerate(matrix):
        for fi, sc in enumerate(row):
            if sc >= min_score:
                candidates.append((sc, ti, fi))
    candidates.sort(key=lambda item: item[0], reverse=True)

    assigned_tracks: dict[int, tuple[_DiskAudioFile, float]] = {}
    used_track_idx: set[int] = set()
    used_file_idx: set[int] = set()
    ambiguous_track_ids: set[int] = set()

    for sc, ti, fi in candidates:
        if ti in used_track_idx or fi in used_file_idx:
            continue
        # Проверяем, нет ли близкого по баллу альтернативного файла среди свободных
        alt_scores = [
            matrix[ti][other_fi]
            for other_fi in range(len(files))
            if other_fi != fi and other_fi not in used_file_idx
        ]
        best_alt = max(alt_scores) if alt_scores else -999.0
        if sc - best_alt < min_margin:
            ambiguous_track_ids.add(tracks[ti].id)
            continue
        used_track_idx.add(ti)
        used_file_idx.add(fi)
        assigned_tracks[tracks[ti].id] = (files[fi], sc)

    return assigned_tracks, ambiguous_track_ids


def backfill_catalog_paths(
    conn: sqlite3.Connection,
    music_root: Path,
    *,
    dry_run: bool = False,
    force_backfill: bool = False,
    update_rel_path: bool = False,
    max_depth: int = 6,
    use_mutagen: bool = True,
    verbose: bool = False,
) -> _BackfillStats:
    """Обновляет `tracks.file_rel_path`, `file_size`, `file_mtime` по реальным файлам на диске."""
    root_resolved = music_root.resolve()
    if not root_resolved.is_dir():
        raise FileNotFoundError(f"Папка Music не найдена: {music_root}")

    added_cols = ensure_track_columns(conn)
    if added_cols:
        print(f"Миграция схемы tracks: добавлены колонки {', '.join(added_cols)}")

    mutagen_available = False
    if use_mutagen:
        try:
            import mutagen  # type: ignore[import-not-found]  # noqa: F401
            mutagen_available = True
        except ImportError:
            print("mutagen не установлен — будет использовано только сопоставление по именам файлов.")

    releases = conn.execute(
        """
        SELECT id, artist_display, album, year, folder, rel_path, track_count
        FROM releases
        ORDER BY id
        """
    ).fetchall()

    stats = _BackfillStats(releases_total=len(releases))
    folder_index: dict[str, list[str]] | None = None
    tag_cache: dict[Path, tuple[str, int | None, int | None, float | None]] = {}

    for rid, artist_display, album, year, folder, rel_path, track_count in releases:
        raw_tracks = conn.execute(
            """
            SELECT id, disc, track_num, title, duration_sec, file_rel_path
            FROM tracks
            WHERE release_id = ?
            ORDER BY id
            """,
            (rid,),
        ).fetchall()
        all_tracks = [
            _DbTrackRow(
                id=int(r[0]),
                disc=str(r[1] or ""),
                track_num=str(r[2] or ""),
                title=str(r[3] or ""),
                duration_sec=float(r[4] or 0.0),
                file_rel_path=str(r[5]) if r[5] else None,
            )
            for r in raw_tracks
        ]
        pending_tracks = [
            t for t in all_tracks if force_backfill or not (t.file_rel_path and t.file_rel_path.strip())
        ]
        stats.tracks_already_filled += len(all_tracks) - len(pending_tracks)
        if not pending_tracks and (not update_rel_path or (rel_path and _safe_direct_release_dir(root_resolved, rel_path))):
            continue

        expected_cnt = int(track_count or len(all_tracks))
        chosen_rel = _safe_direct_release_dir(root_resolved, rel_path or "")
        disk_files: list[_DiskAudioFile] = []

        if chosen_rel:
            disk_files = _collect_release_audio_files(
                root_resolved / chosen_rel, root_resolved, expected_cnt, album or ""
            )
            if not disk_files:
                chosen_rel = None

        if not chosen_rel and folder:
            if folder_index is None:
                print(f"Строим индекс папок в {root_resolved} (max_depth={max_depth})...")
                folder_index = _build_folder_index(root_resolved, max_depth=max_depth)
            candidates = folder_index.get(unicodedata.normalize("NFC", folder.strip()).lower(), [])
            if len(candidates) == 1:
                chosen_rel = candidates[0]
                disk_files = _collect_release_audio_files(
                    root_resolved / chosen_rel, root_resolved, expected_cnt, album or ""
                )
            elif len(candidates) > 1:
                scored: list[tuple[float, str, list[_DiskAudioFile]]] = []
                for cand_rel in candidates:
                    c_files = _collect_release_audio_files(
                        root_resolved / cand_rel, root_resolved, expected_cnt, album or ""
                    )
                    sc = _score_release_candidate(
                        cand_rel,
                        artist=artist_display or "",
                        album=album or "",
                        year=year or "",
                        track_count=expected_cnt,
                        audio_count=len(c_files),
                    )
                    scored.append((sc, cand_rel, c_files))
                scored.sort(key=lambda item: item[0], reverse=True)
                if scored[0][0] > 0 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
                    chosen_rel, disk_files = scored[0][1], scored[0][2]
                else:
                    stats.releases_ambiguous += 1
                    stats.tracks_ambiguous += len(pending_tracks)
                    if verbose:
                        print(f"  [AMBIGUOUS RELEASE] {artist_display} — {album} ({year}): {candidates}")
                    continue

        if not chosen_rel or not disk_files:
            stats.releases_missing += 1
            stats.tracks_unmatched += len(pending_tracks)
            if verbose:
                print(f"  [MISSING RELEASE] {artist_display} — {album} ({year}) | rel_path={rel_path!r} folder={folder!r}")
            continue

        stats.releases_located += 1
        if update_rel_path and chosen_rel != (rel_path or "").replace("\\", "/").strip("/"):
            conn.execute("UPDATE releases SET rel_path = ? WHERE id = ?", (chosen_rel, rid))
            stats.releases_rel_updated += 1

        already_used_keys = {
            _norm_rel_key(t.file_rel_path)
            for t in all_tracks
            if t.file_rel_path and not force_backfill
        }
        available_files = [fl for fl in disk_files if _norm_rel_key(fl.rel_path) not in already_used_keys]
        artist_norm = _norm_match(artist_display)

        # Фаза 1: быстрое сопоставление по именам файлов и путям (без чтения содержимого по SMB)
        matched_fn, amb_fn = _assign_one_to_one(
            pending_tracks,
            available_files,
            lambda tr, fl: _score_filename_match(tr, fl, artist_norm),
            min_score=85.0,
            min_margin=10.0,
        )
        used_rel_keys = {_norm_rel_key(fl.rel_path) for fl, _ in matched_fn.values()}
        updates: dict[int, tuple[_DiskAudioFile, str]] = {
            tid: (fl, "filename") for tid, (fl, _) in matched_fn.items()
        }
        stats.tracks_matched_filename += len(matched_fn)

        remaining_tracks = [t for t in pending_tracks if t.id not in matched_fn]
        remaining_files = [fl for fl in available_files if _norm_rel_key(fl.rel_path) not in used_rel_keys]
        amb_final = set(amb_fn)

        # Фаза 2: чтение тегов и длительности через mutagen только для оставшихся спорных треков
        if remaining_tracks and remaining_files and mutagen_available:
            for fl in remaining_files:
                if fl.abs_path not in tag_cache:
                    try:
                        tag_cache[fl.abs_path] = _read_audio_tags_optional(fl.abs_path)
                    except Exception:
                        tag_cache[fl.abs_path] = ("", None, None, None)

            def score_with_tags(tr: _DbTrackRow, fl: _DiskAudioFile) -> float:
                tag_title, tag_disc, tag_track, tag_dur = tag_cache.get(
                    fl.abs_path, ("", None, None, None)
                )
                raw_q_title = tr.title.strip()
                t_score = 0.0
                if tag_title:
                    if raw_q_title and tag_title.strip() == raw_q_title:
                        t_score = 110.0
                    else:
                        t_score = _title_similarity_score(tr.title, tag_title, artist_norm=artist_norm) * 1.1
                if t_score < 60.0:
                    t_score = max(
                        t_score,
                        _title_similarity_score(tr.title, fl.title_hint, artist_norm=artist_norm) * 0.85,
                        _title_similarity_score(tr.title, fl.stem_norm, artist_norm=artist_norm) * 0.83,
                    )

                score = t_score
                db_d, db_t = _parse_disc_track_pair(tr.disc, tr.track_num)
                eff_t = tag_track if tag_track is not None else fl.track_hint
                eff_d = tag_disc if tag_disc is not None else fl.disc_hint
                if db_t is not None and eff_t is not None:
                    score += 35.0 if db_t == eff_t else -20.0
                if db_d is not None and eff_d is not None:
                    score += 15.0 if db_d == eff_d else -25.0

                if tag_dur is not None and tr.duration_sec > 0:
                    diff = abs(tag_dur - tr.duration_sec)
                    if diff <= 1.5:
                        score += 40.0
                    elif diff <= 3.5:
                        score += 25.0
                    elif diff <= 6.0:
                        score += 5.0
                    elif diff > 10.0:
                        score -= 60.0

                # Для названий только из пунктуации (например, Billie Eilish — "!!!!!!!")
                if (
                    not _norm_match(raw_q_title)
                    and raw_q_title
                    and db_t is not None
                    and eff_t is not None
                    and db_t == eff_t
                    and (db_d is None or eff_d is None or db_d == eff_d)
                    and tag_dur is not None
                    and tr.duration_sec > 0
                    and abs(tag_dur - tr.duration_sec) <= 1.5
                ):
                    score = max(score, 100.0)

                return score

            matched_tags, amb_tags = _assign_one_to_one(
                remaining_tracks,
                remaining_files,
                score_with_tags,
                min_score=95.0,
                min_margin=10.0,
            )
            for tid, (fl, _) in matched_tags.items():
                updates[tid] = (fl, "tags")
            stats.tracks_matched_tags += len(matched_tags)
            amb_final = (amb_final - set(matched_tags.keys())) | amb_tags
            remaining_tracks = [t for t in remaining_tracks if t.id not in matched_tags]

        for tid, (fl, _) in updates.items():
            conn.execute(
                """
                UPDATE tracks
                SET file_rel_path = ?, file_size = ?, file_mtime = ?
                WHERE id = ?
                """,
                (fl.rel_path, fl.size_bytes, fl.mtime, tid),
            )

        for tr in remaining_tracks:
            if tr.id in amb_final:
                stats.tracks_ambiguous += 1
                if verbose:
                    print(f"  [AMBIGUOUS TRACK] {artist_display} — {album} | {tr.track_num}. {tr.title}")
            else:
                stats.tracks_unmatched += 1
                if verbose:
                    print(f"  [UNMATCHED TRACK] {artist_display} — {album} | {tr.track_num}. {tr.title}")

    if dry_run:
        conn.rollback()
    else:
        conn.commit()
    return stats


def print_backfill_stats(stats: _BackfillStats, *, dry_run: bool) -> None:
    mode_note = " (DRY RUN — изменения НЕ сохранены)" if dry_run else ""
    print(f"\nИтог backfill{mode_note}:")
    print(
        f"  Релизы: всего {stats.releases_total}, найдено {stats.releases_located}, "
        f"обновлено rel_path {stats.releases_rel_updated}, "
        f"не найдено {stats.releases_missing}, неоднозначных {stats.releases_ambiguous}"
    )
    print(
        f"  Треки : уже было {stats.tracks_already_filled}, "
        f"по имени файла {stats.tracks_matched_filename}, "
        f"по тегам/длительности {stats.tracks_matched_tags}, "
        f"неоднозначных {stats.tracks_ambiguous}, не найдено {stats.tracks_unmatched}"
    )


def rebuild_fts(conn: sqlite3.Connection) -> None:
    """Полная пересборка полнотекстового индекса tracks_fts."""
    conn.execute("DELETE FROM tracks_fts")
    conn.execute(
        """
        INSERT INTO tracks_fts (rowid, artist, album, title, year, category)
        SELECT
            t.id,
            COALESCE(t.artist, r.artist_display),
            COALESCE(t.album, r.album),
            t.title,
            COALESCE(t.year, r.year),
            COALESCE((
                SELECT GROUP_CONCAT(rc.category, ', ')
                FROM release_categories rc
                WHERE rc.release_id = r.id
            ), '')
        FROM tracks t
        JOIN releases r ON r.id = t.release_id
        """
    )


def print_stats(conn: sqlite3.Connection) -> None:
    """Вывод общей статистики по базе."""
    artists_cnt = conn.execute("SELECT COUNT(*) FROM artists").fetchone()[0]
    releases_cnt = conn.execute("SELECT COUNT(*) FROM releases").fetchone()[0]
    tracks_cnt = conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
    with_paths = conn.execute(
        "SELECT COUNT(*) FROM tracks WHERE file_rel_path IS NOT NULL AND TRIM(file_rel_path) <> ''"
    ).fetchone()[0]
    total_sec = conn.execute("SELECT COALESCE(SUM(total_sec), 0) FROM releases").fetchone()[0]
    editions_cnt = conn.execute("SELECT COUNT(*) FROM v_duplicate_editions").fetchone()[0]

    print("\nБаза готова:")
    print(f"  Исполнителей : {artists_cnt}")
    print(f"  Релизов      : {releases_cnt} (групп с несколькими изданиями: {editions_cnt})")
    print(f"  Треков       : {tracks_cnt} (с file_rel_path: {with_paths})")
    print(f"  Общее время  : {format_duration(total_sec)}")


def search_tracks(conn: sqlite3.Connection, query: str, limit: int = 30) -> None:
    """Полнотекстовый поиск FTS5 по трекам."""
    rows = conn.execute(
        """
        SELECT t.artist, t.album, t.year, t.track_num, t.title, t.duration,
               (SELECT GROUP_CONCAT(rc.category, ',') FROM release_categories rc WHERE rc.release_id = t.release_id) AS cats
        FROM tracks_fts f
        JOIN tracks t ON t.id = f.rowid
        WHERE tracks_fts MATCH ?
        ORDER BY t.artist, t.year, t.album, t.disc, t.track_num
        LIMIT ?
        """,
        (query, limit),
    ).fetchall()
    if not rows:
        print(f"Ничего не найдено по запросу: {query}")
        return
    for artist, album, year, num, title, dur, cats in rows:
        print(f"[{cats}] {artist} — {album} ({year}) | {num}. {title} ({dur})")


def export_artist_markdown(conn: sqlite3.Connection, artist_query: str) -> None:
    """Выгрузка точного Markdown-треклиста по имени артиста."""
    like_q = f"%{artist_query}%"
    releases = conn.execute(
        """
        SELECT r.id, r.artist_display, r.album, r.year, r.total_duration,
               r.track_count, r.tape_fit, r.formats_json,
               (SELECT GROUP_CONCAT(rc.category, ', ') FROM release_categories rc WHERE rc.release_id = r.id) AS cats
        FROM releases r
        WHERE r.artist_display LIKE ? OR r.folder LIKE ?
        ORDER BY r.year, r.album
        """,
        (like_q, like_q),
    ).fetchall()

    if not releases:
        print(f"Релизы для «{artist_query}» не найдены.")
        return

    for rid, artist, album, year, total_dur, tcnt, fit, formats_json, cats in releases:
        fmts = ", ".join(json.loads(formats_json or "[]"))
        print(f"### {artist} — {album} ({year})")
        print(f"Категории: **{cats}** | Время: **{total_dur}** | Треков: **{tcnt}** | Формат: {fmts} | {fit}")
        tracks = conn.execute(
            """
            SELECT disc, track_num, title, duration
            FROM tracks
            WHERE release_id = ?
            ORDER BY CASE WHEN disc = '' THEN '0' ELSE disc END, track_num
            """,
            (rid,),
        ).fetchall()
        for disc, num, title, dur in tracks:
            prefix = f"D{disc}-" if disc and disc != "1" else ""
            print(f"* **{prefix}{num}.** {title} — {dur}")
        print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Сборка и миграция SQLite каталога музыки")
    parser.add_argument("--db", default="music_catalog.db", help="Путь к файлу SQLite БД")
    parser.add_argument("--input-dir", help="Папка с JSON-файлами")
    parser.add_argument(
        "--files",
        nargs="*",
        help="Список файлов (можно с меткой: FAV=fav.json HiRes=hires.json)",
    )
    parser.add_argument("--rebuild", action="store_true", help="Пересоздать БД с нуля")
    parser.add_argument(
        "--backfill-paths",
        action="store_true",
        help="Мигрировать схему tracks и заполнить file_rel_path, file_size, file_mtime с диска",
    )
    parser.add_argument("--music-root", help="Корневая папка Music на SMB-шаре (для --backfill-paths)")
    parser.add_argument(
        "--update-rel-path",
        action="store_true",
        help="Также обновлять releases.rel_path, если путь пуст или папка была перенесена",
    )
    parser.add_argument(
        "--force-backfill",
        action="store_true",
        help="Перезаписывать file_rel_path даже для уже заполненных треков",
    )
    parser.add_argument("--max-depth", type=int, default=6, help="Макс. глубина индексации папок")
    parser.add_argument("--no-mutagen", action="store_true", help="Не читать аудиотеги при backfill")
    parser.add_argument("--dry-run", action="store_true", help="Показать результат backfill без записи в БД")
    parser.add_argument("--verbose", action="store_true", help="Подробный вывод ненайденных и спорных позиций")
    parser.add_argument("--search", help="Полнотекстовый поиск FTS5 по трекам")
    parser.add_argument("--export-md", help="Вывести Markdown-треклист по имени артиста")
    args = parser.parse_args()

    db_path = Path(args.db)
    if args.rebuild and db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(db_path)
    try:
        init_schema(conn)

        sources: list[tuple[str, Path]] = []
        if args.input_dir:
            for p in sorted(Path(args.input_dir).glob("*.json")):
                sources.append((infer_category(p), p))
        if args.files:
            for entry in args.files:
                if "=" in entry:
                    cat, path_str = entry.split("=", 1)
                    sources.append((cat.strip(), Path(path_str.strip())))
                else:
                    p = Path(entry.strip())
                    sources.append((infer_category(p), p))

        if sources:
            total_added = 0
            total_merged = 0
            for cat, path in sources:
                added, merged = ingest_json(conn, path, cat)
                total_added += added
                total_merged += merged
                print(f"  + {path.name} [{cat}]: добавлено {added}, объединено дублей {merged}")
            rebuild_fts(conn)
            conn.commit()
            print(f"Итого: добавлено релизов {total_added}, объединено точных дублей {total_merged}")
            print_stats(conn)

        if args.backfill_paths:
            if not args.music_root:
                parser.error("Для --backfill-paths необходимо указать --music-root <путь>")
            bf_stats = backfill_catalog_paths(
                conn,
                Path(args.music_root),
                dry_run=args.dry_run,
                force_backfill=args.force_backfill,
                update_rel_path=args.update_rel_path,
                max_depth=args.max_depth,
                use_mutagen=not args.no_mutagen,
                verbose=args.verbose,
            )
            print_backfill_stats(bf_stats, dry_run=args.dry_run)

        if args.search:
            search_tracks(conn, args.search)
        if args.export_md:
            export_artist_markdown(conn, args.export_md)
    finally:
        conn.close()


if __name__ == "__main__":
    main()