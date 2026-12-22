#!/usr/bin/env python3
"""
Экспорт music_catalog.db в ультра-компактный текстовый файл catalog_compact.txt
для загрузки в чат / Gem / блокнот целиком (все альбомы и треки с точными длительностями).

Запуск:
  python3 export_compact_catalog.py --db music_catalog.db --out catalog_compact.txt
"""

import argparse
import json
import sqlite3
from pathlib import Path


def short_format(formats_json: str | None) -> str:
    """Сжимает строку формата (например, FLAC 24-bit/96 kHz -> 24/96)."""
    try:
        items = json.loads(formats_json or "[]")
    except Exception:
        return ""
    if not items:
        return ""
    first = items[0]
    if "24-bit" in first:
        rate = first.split("/")[-1].replace(" kHz", "").strip()
        return f"24/{rate}"
    if "16-bit" in first:
        return "16/44"
    return first[:12]


def export_compact(db_path: Path, out_path: Path) -> None:
    """Выгружает все релизы и треки в компактный формат по 1 строке на альбом + 1 строка на треки."""
    conn = sqlite3.connect(db_path)
    try:
        releases = conn.execute(
            """
            SELECT
                r.id,
                r.artist_display,
                r.album,
                COALESCE(r.year, ''),
                r.total_duration,
                r.formats_json,
                COALESCE((
                    SELECT GROUP_CONCAT(rc.category, ',')
                    FROM release_categories rc
                    WHERE rc.release_id = r.id
                ), '') AS cats
            FROM releases r
            ORDER BY r.artist_display COLLATE NOCASE, r.year, r.album COLLATE NOCASE
            """
        ).fetchall()

        lines: list[str] = [
            "# Компактный каталог: Исполнитель | Альбом (Год) | Длительность | Категории | Формат",
            "# Треки: номер:название(время); ...",
            "",
        ]

        total_tracks = 0
        for rid, artist, album, year, total_dur, formats_json, cats in releases:
            fmt = short_format(formats_json)
            meta = f"{artist} | {album} ({year}) | {total_dur}"
            if cats:
                meta += f" | {cats}"
            if fmt:
                meta += f" | {fmt}"
            lines.append(meta)

            tracks = conn.execute(
                """
                SELECT disc, track_num, title, duration
                FROM tracks
                WHERE release_id = ?
                ORDER BY CASE WHEN disc = '' THEN '0' ELSE disc END,
                         CAST(track_num AS INTEGER), track_num
                """,
                (rid,),
            ).fetchall()

            track_parts: list[str] = []
            for disc, num, title, dur in tracks:
                prefix = f"D{disc}-" if disc and disc != "1" else ""
                clean_title = title.replace(";", ",").replace("\n", " ").strip()
                track_parts.append(f"{prefix}{num}:{clean_title}({dur})")
                total_tracks += 1

            lines.append("  " + "; ".join(track_parts))

        text = "\n".join(lines) + "\n"
        out_path.write_text(text, encoding="utf-8")

        size_kb = out_path.stat().st_size / 1024
        print(f"Готово: {out_path}")
        print(f"  Релизов : {len(releases)}")
        print(f"  Треков  : {total_tracks}")
        print(f"  Размер  : {size_kb:.1f} КБ")
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Компактный экспорт music_catalog.db")
    parser.add_argument("--db", default="music_catalog.db", help="Путь к SQLite БД")
    parser.add_argument("--out", default="catalog_compact.txt", help="Выходной .txt файл")
    args = parser.parse_args()
    export_compact(Path(args.db), Path(args.out))


if __name__ == "__main__":
    main()