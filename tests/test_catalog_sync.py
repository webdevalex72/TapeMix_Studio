# tests/test_catalog_sync.py
"""Быстрые детерминированные тесты дельта-синка build_catalog_db.sync_catalog_from_disk."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unicodedata
import unittest
from pathlib import Path
from typing import Any

import build_catalog_db


def _make_meta_result(
    title: str,
    *,
    artist: str = "Test Artist",
    album_artist: str = "",
    album: str = "Test Album",
    year: str = "2020",
    disc: str = "",
    track: str = "01",
    duration: float = 200.0,
    fmt: str = "FLAC 24-bit/48 kHz",
    codec: str = "FLAC",
    bit_depth: int = 24,
    sample_rate: int = 48000,
    size_bytes: int = 100,
) -> tuple[dict[str, str], dict[str, Any], float]:
    meta = {
        "disc": disc,
        "track": track,
        "title": title,
        "artist": artist,
        "album_artist": album_artist,
        "album": album,
        "year": year,
    }
    tech: dict[str, Any] = {
        "codec": codec,
        "bit_depth": bit_depth,
        "sample_rate": sample_rate,
        "bitrate_kbps": 1500,
        "channels": 2,
        "format": fmt,
        "size_bytes": size_bytes,
    }
    return meta, tech, duration


class CatalogDeltaSyncTests(unittest.TestCase):
    """Проверка всех сценариев инкрементального обновления music_catalog.db."""

    def _create_db(self, path: Path) -> sqlite3.Connection:
        conn = sqlite3.connect(path)
        build_catalog_db.init_schema(conn)
        return conn

    def _write_audio(self, path: Path, content: bytes, mtime: float) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        os.utime(path, (mtime, mtime))

    def test_initial_sync_and_noop_resync_skips_tag_reads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir).resolve()
            music = tmp / "Music"
            f1 = music / "Hi-Res" / "Anette Askvik" / "Liberty" / "01. Liberty.flac"
            f2 = music / "Favorite" / "Erik Truffaz" / "Bending" / "01. Mirage.flac"
            self._write_audio(f1, b"aaa111", 1_700_000_100.0)
            self._write_audio(f2, b"bbb222", 1_700_000_200.0)

            # Служебные файлы и папки должны полностью игнорироваться
            self._write_audio(music / ".dlna_files.db", b"ignored", 1_700_000_300.0)
            self._write_audio(f1.parent / "._01. Liberty.flac", b"junk", 1_700_000_300.0)
            self._write_audio(music / "@eaDir" / "thumb.flac", b"junk", 1_700_000_300.0)

            calls: list[Path] = []
            meta_map = {
                f1.resolve(): _make_meta_result(
                    "Liberty", artist="Anette Askvik", album="Liberty", year="2011", size_bytes=6
                ),
                f2.resolve(): _make_meta_result(
                    "Mirage", artist="Erik Truffaz", album="Bending", year="1999", size_bytes=6
                ),
            }

            def reader(path: Path) -> tuple[dict[str, str], dict[str, Any], float] | None:
                calls.append(path)
                return meta_map.get(path.resolve())

            conn = self._create_db(tmp / "catalog.db")
            try:
                s1 = build_catalog_db.sync_catalog_from_disk(conn, music, audio_reader=reader)
                self.assertEqual(s1.disk_audio_files, 2)
                self.assertEqual(s1.tracks_added, 2)
                self.assertEqual(s1.releases_added, 2)
                self.assertTrue(s1.fts_rebuilt)
                self.assertEqual(len(calls), 2)

                cats = {
                    (r[0], r[1])
                    for r in conn.execute(
                        "SELECT r.album, rc.category FROM releases r "
                        "JOIN release_categories rc ON rc.release_id = r.id"
                    ).fetchall()
                }
                self.assertEqual(cats, {("Liberty", "HiRes"), ("Bending", "FAV")})

                # Повторный sync без изменений не должен читать ни одного файла
                calls.clear()
                s2 = build_catalog_db.sync_catalog_from_disk(conn, music, audio_reader=reader)
                self.assertEqual(s2.tracks_unchanged, 2)
                self.assertEqual(s2.tracks_added, 0)
                self.assertEqual(s2.tracks_modified, 0)
                self.assertEqual(s2.tracks_deleted, 0)
                self.assertFalse(s2.fts_rebuilt)
                self.assertEqual(calls, [])
            finally:
                conn.close()

    def test_modified_file_updates_track_release_and_fts_only_for_changed_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir).resolve()
            music = tmp / "Music"
            f1 = music / "Favorite" / "Artist" / "Album" / "01. First.flac"
            f2 = music / "Favorite" / "Artist" / "Album" / "02. OldTitle.flac"
            self._write_audio(f1, b"1111", 1_700_000_100.0)
            self._write_audio(f2, b"2222", 1_700_000_100.0)

            meta_map = {
                f1.resolve(): _make_meta_result("First", track="01", duration=100.0, size_bytes=4),
                f2.resolve(): _make_meta_result("OldTitle", track="02", duration=150.0, size_bytes=4),
            }
            calls: list[Path] = []

            def reader(path: Path) -> tuple[dict[str, str], dict[str, Any], float] | None:
                calls.append(path)
                return meta_map.get(path.resolve())

            conn = self._create_db(tmp / "catalog.db")
            try:
                build_catalog_db.sync_catalog_from_disk(conn, music, audio_reader=reader)
                calls.clear()

                # TagScanner изменил тег, размер и mtime только у второго файла
                self._write_audio(f2, b"2222-tagged", 1_700_000_500.0)
                meta_map[f2.resolve()] = _make_meta_result(
                    "NewTaggedTitle", track="02", duration=155.0, size_bytes=11
                )

                st = build_catalog_db.sync_catalog_from_disk(conn, music, audio_reader=reader)
                self.assertEqual(calls, [f2.resolve()])
                self.assertEqual(st.tracks_unchanged, 1)
                self.assertEqual(st.tracks_modified, 1)
                self.assertEqual(st.releases_updated, 1)
                self.assertTrue(st.fts_rebuilt)

                total_sec = conn.execute("SELECT total_sec FROM releases").fetchone()[0]
                self.assertEqual(total_sec, 255.0)

                old_hits = conn.execute(
                    "SELECT COUNT(*) FROM tracks_fts WHERE tracks_fts MATCH 'OldTitle'"
                ).fetchone()[0]
                new_hits = conn.execute(
                    "SELECT COUNT(*) FROM tracks_fts WHERE tracks_fts MATCH 'NewTaggedTitle'"
                ).fetchone()[0]
                self.assertEqual(old_hits, 0)
                self.assertEqual(new_hits, 1)
            finally:
                conn.close()

    def test_add_bonus_track_to_existing_release_move_and_delete_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir).resolve()
            music = tmp / "Music"
            f1 = music / "Fav_NEW" / "Band" / "Debut" / "01. Intro.flac"
            f_old = music / "Research" / "Gone" / "Old" / "01. Bye.flac"
            self._write_audio(f1, b"11", 1_700_000_100.0)
            self._write_audio(f_old, b"99", 1_700_000_100.0)

            meta_map = {
                f1.resolve(): _make_meta_result("Intro", artist="Band", album="Debut", track="01", duration=60.0),
                f_old.resolve(): _make_meta_result("Bye", artist="GoneArtist", album="Old", track="01", duration=90.0),
            }

            def reader(path: Path) -> tuple[dict[str, str], dict[str, Any], float] | None:
                return meta_map.get(path.resolve())

            conn = self._create_db(tmp / "catalog.db")
            try:
                build_catalog_db.sync_catalog_from_disk(conn, music, audio_reader=reader)

                # 1. Добавляем второй трек в существующую папку Debut -> должен войти в тот же релиз
                f2 = music / "Fav_NEW" / "Band" / "Debut" / "02. Bonus.flac"
                self._write_audio(f2, b"22", 1_700_000_200.0)
                meta_map[f2.resolve()] = _make_meta_result(
                    "Bonus", artist="Band", album="Debut", track="02", duration=120.0
                )
                # 2. Удаляем целый релиз Old
                f_old.unlink()

                s1 = build_catalog_db.sync_catalog_from_disk(conn, music, audio_reader=reader)
                self.assertEqual(s1.tracks_added, 1)
                self.assertEqual(s1.tracks_deleted, 1)
                self.assertEqual(s1.releases_deleted, 1)
                self.assertEqual(s1.artists_deleted, 1)

                rels = conn.execute("SELECT track_count, total_sec FROM releases").fetchall()
                self.assertEqual(rels, [(2, 180.0)])

                # 3. Перенос папки из Fav_NEW в Favorite
                moved1 = music / "Favorite" / "Band" / "Debut" / "01. Intro.flac"
                moved2 = music / "Favorite" / "Band" / "Debut" / "02. Bonus.flac"
                self._write_audio(moved1, b"11", 1_700_000_100.0)
                self._write_audio(moved2, b"22", 1_700_000_200.0)
                f1.unlink()
                f2.unlink()
                meta_map[moved1.resolve()] = meta_map[f1.resolve()]
                meta_map[moved2.resolve()] = meta_map[f2.resolve()]

                s2 = build_catalog_db.sync_catalog_from_disk(conn, music, audio_reader=reader)
                self.assertEqual(s2.tracks_deleted, 2)
                self.assertEqual(s2.tracks_added, 2)
                cat_rows = conn.execute("SELECT category FROM release_categories").fetchall()
                self.assertEqual(cat_rows, [("FAV",)])
            finally:
                conn.close()

    def test_exact_duplicate_folder_merges_categories_without_duplicate_tracks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir).resolve()
            music = tmp / "Music"
            a1 = music / "Hi-Res" / "Shankar" / "Song For Everyone" / "01. Track.flac"
            a2 = music / "Music Collection" / "Shankar" / "Song For Everyone" / "01. Track.flac"
            self._write_audio(a1, b"same", 1_700_000_100.0)
            self._write_audio(a2, b"same", 1_700_000_100.0)

            meta = _make_meta_result(
                "Track", artist="Shankar", album="Song For Everyone", year="1984", duration=300.0
            )
            calls: list[Path] = []

            def reader(path: Path) -> tuple[dict[str, str], dict[str, Any], float] | None:
                calls.append(path)
                return meta

            conn = self._create_db(tmp / "catalog.db")
            try:
                st = build_catalog_db.sync_catalog_from_disk(conn, music, audio_reader=reader)
                self.assertEqual(st.releases_added, 1)
                self.assertEqual(st.duplicate_releases_merged, 1)
                self.assertEqual(st.duplicate_releases_known, 0)
                self.assertTrue(st.fts_rebuilt)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0], 1)

                cats = {
                    r[0]
                    for r in conn.execute("SELECT category FROM release_categories").fetchall()
                }
                self.assertEqual(cats, {"HiRes", "Collection"})

                # Повторный sync не должен считать уже учтённый дубль изменением и пересобирать FTS5
                calls.clear()
                st2 = build_catalog_db.sync_catalog_from_disk(conn, music, audio_reader=reader)
                self.assertEqual(calls, [a2.resolve()])
                self.assertEqual(st2.tracks_unchanged, 1)
                self.assertEqual(st2.releases_added, 0)
                self.assertEqual(st2.duplicate_releases_merged, 0)
                self.assertEqual(st2.duplicate_releases_known, 1)
                self.assertFalse(st2.has_changes)
                self.assertFalse(st2.fts_rebuilt)
            finally:
                conn.close()

    def test_cue_single_image_added_kept_and_deleted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir).resolve()
            music = tmp / "Music"
            cue_dir = music / "Research" / "Silent Circle" / "Lost"
            img = cue_dir / "Lost.flac"
            cue_file = cue_dir / "Lost.cue"
            self._write_audio(img, b"x" * 2048, 1_700_000_100.0)
            self._write_audio(cue_file, b"cue", 1_700_000_100.0)

            parsed_cue: dict[str, Any] = {
                "file_ref": "Lost.flac",
                "album_meta": {
                    "title": "Lost",
                    "performer": "Silent Circle",
                    "year": "1994",
                },
                "tracks": [
                    {"track": 1, "title": "First", "performer": "Silent Circle", "index01": 0.0},
                    {"track": 2, "title": "Second", "performer": "Silent Circle", "index01": 120.0},
                ],
            }
            calls: list[Path] = []

            def reader(path: Path) -> tuple[dict[str, str], dict[str, Any], float] | None:
                calls.append(path)
                return _make_meta_result(
                    "Lost",
                    artist="Silent Circle",
                    album="Lost",
                    year="1994",
                    duration=250.0,
                    size_bytes=2048,
                )

            conn = self._create_db(tmp / "catalog.db")
            try:
                s1 = build_catalog_db.sync_catalog_from_disk(
                    conn,
                    music,
                    audio_reader=reader,
                    cue_parser=lambda p: parsed_cue,
                    cue_matcher=lambda c, files: files[0],
                )
                self.assertEqual(s1.disk_audio_files, 0)
                self.assertEqual(s1.disk_cue_images, 1)
                self.assertEqual(s1.cue_added, 1)
                self.assertEqual(s1.tracks_added, 2)

                null_paths = conn.execute(
                    "SELECT COUNT(*) FROM tracks WHERE file_rel_path IS NULL"
                ).fetchone()[0]
                self.assertEqual(null_paths, 2)

                # Повторный sync не должен перечитывать .cue-образ
                calls.clear()
                s2 = build_catalog_db.sync_catalog_from_disk(
                    conn,
                    music,
                    audio_reader=reader,
                    cue_parser=lambda p: parsed_cue,
                    cue_matcher=lambda c, files: files[0],
                )
                self.assertEqual(s2.cue_unchanged, 1)
                self.assertEqual(calls, [])

                # Удаление образа убирает cue-релиз
                img.unlink()
                cue_file.unlink()
                s3 = build_catalog_db.sync_catalog_from_disk(
                    conn,
                    music,
                    audio_reader=reader,
                    cue_parser=lambda p: None,
                    cue_matcher=lambda c, files: None,
                )
                self.assertEqual(s3.cue_deleted, 1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM releases").fetchone()[0], 0)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0], 0)
            finally:
                conn.close()

    def test_dry_run_rolls_back_all_changes_and_handles_errors_and_nfd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir).resolve()
            music = tmp / "Music"
            disk_name = unicodedata.normalize("NFD", "01. Rêve.flac")
            f_nfd = music / "Favorite" / "Erik Truffaz" / disk_name
            self._write_audio(f_nfd, b"abc", 1_700_000_100.0)

            conn = self._create_db(tmp / "catalog.db")
            try:
                # Сохраним NFC-путь вручную и проверим, что NFD на диске распознаётся как unchanged
                nfc_rel = unicodedata.normalize("NFC", "Favorite/Erik Truffaz/01. Rêve.flac")
                artist_id = build_catalog_db.get_or_create_artist(conn, "Erik Truffaz")
                conn.execute(
                    "INSERT INTO releases (id, dedup_key, edition_group_key, artist_id, artist_display, album, year, folder, rel_path, source, track_count, total_sec) "
                    "VALUES (1, 'k', 'eg', ?, 'Erik Truffaz', 'Album', '2000', 'Erik Truffaz', 'Favorite/Erik Truffaz', 'tracks', 1, 100.0)",
                    (artist_id,),
                )
                conn.execute(
                    "INSERT INTO tracks (id, release_id, track_num, title, duration_sec, file_rel_path, file_size, file_mtime) "
                    "VALUES (1, 1, '01', 'Rêve', 100.0, ?, 3, 1700000100.0)",
                    (nfc_rel,),
                )
                conn.commit()

                # Добавим новый файл и проверим dry_run
                f_new = music / "Research" / "New" / "01. Added.flac"
                self._write_audio(f_new, b"new", 1_700_000_200.0)
                f_bad = music / "Research" / "Bad" / "01. Corrupt.flac"
                self._write_audio(f_bad, b"bad", 1_700_000_200.0)

                calls: list[Path] = []

                def reader(path: Path) -> tuple[dict[str, str], dict[str, Any], float] | None:
                    calls.append(path)
                    if path.name == "01. Corrupt.flac":
                        return None
                    return _make_meta_result("Added", artist="NewArtist", album="New")

                dry_stats = build_catalog_db.sync_catalog_from_disk(
                    conn,
                    music,
                    dry_run=True,
                    audio_reader=reader,
                )
                self.assertEqual(dry_stats.tracks_unchanged, 1)
                self.assertEqual(dry_stats.tracks_added, 1)
                self.assertEqual(dry_stats.tracks_skipped_error, 1)
                self.assertFalse(dry_stats.fts_rebuilt)
                self.assertNotIn(f_nfd.resolve(), calls)

                # БД не изменилась после dry-run
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM releases").fetchone()[0], 1)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()