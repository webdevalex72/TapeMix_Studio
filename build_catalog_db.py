#!/usr/bin/env python3
"""
Сборка единой SQLite-базы music_catalog.db из JSON-файлов коллекции
для поиска (FTS5) и точного подбора компиляций под кассеты и катушки.

Примеры запуска:
  # Автоматически собрать все .json из папки json_lists/
  python3 build_catalog_db.py --input-dir json_lists --db music_catalog.db

  # Явно задать метки категорий для конкретных файлов
  python3 build_catalog_db.py --files FAV=fav.json HiRes=hires.json Truffaz=tracklists_Truffaz_new.json

  # Быстрый поиск по готовой базе
  python3 build_catalog_db.py --db music_catalog.db --search "Truffaz"

  # Выгрузить точный Markdown-треклист артиста (чтобы не терять треки)
  python3 build_catalog_db.py --db music_catalog.db --export-md "Erik Truffaz"
"""

import argparse
import json
import re
import sqlite3
from pathlib import Path
from typing import Any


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


def format_duration(seconds: float) -> str:
    """Форматирование секунд в M:SS или H:MM:SS."""
    total = int(round(seconds or 0))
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
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            release_id   INTEGER NOT NULL REFERENCES releases(id) ON DELETE CASCADE,
            disc         TEXT,
            track_num    TEXT,
            title        TEXT NOT NULL,
            artist       TEXT,
            album        TEXT,
            year         TEXT,
            duration     TEXT,
            duration_sec REAL,
            codec        TEXT,
            bit_depth    INTEGER,
            sample_rate  INTEGER,
            bitrate_kbps INTEGER,
            channels     INTEGER,
            format       TEXT,
            size_mb      REAL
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
    return cur.lastrowid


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
        dedup_key = f"{edition_group_key}||{year_raw}||{track_count}||{int(round(total_sec))}"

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
                conn.execute(
                    """
                    INSERT INTO tracks (
                        release_id, disc, track_num, title, artist, album, year,
                        duration, duration_sec, codec, bit_depth, sample_rate,
                        bitrate_kbps, channels, format, size_mb
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
    total_sec = conn.execute("SELECT COALESCE(SUM(total_sec), 0) FROM releases").fetchone()[0]
    editions_cnt = conn.execute("SELECT COUNT(*) FROM v_duplicate_editions").fetchone()[0]

    print("\nБаза готова:")
    print(f"  Исполнителей : {artists_cnt}")
    print(f"  Релизов      : {releases_cnt} (групп с несколькими изданиями: {editions_cnt})")
    print(f"  Треков       : {tracks_cnt}")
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
    parser = argparse.ArgumentParser(description="Сборка SQLite каталога музыки из JSON")
    parser.add_argument("--db", default="music_catalog.db", help="Путь к файлу SQLite БД")
    parser.add_argument("--input-dir", help="Папка с JSON-файлами")
    parser.add_argument(
        "--files",
        nargs="*",
        help="Список файлов (можно с меткой: FAV=fav.json HiRes=hires.json)",
    )
    parser.add_argument("--rebuild", action="store_true", help="Пересоздать БД с нуля")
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

        if args.search:
            search_tracks(conn, args.search)
        if args.export_md:
            export_artist_markdown(conn, args.export_md)
    finally:
        conn.close()


if __name__ == "__main__":
    main()