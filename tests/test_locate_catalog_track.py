# tests/test_locate_catalog_track.py
"""Мгновенные unit-тесты для LocateCatalogTrack (Шаг 7A) и backfill в build_catalog_db.py."""

from __future__ import annotations

import sqlite3
import tempfile
import unicodedata
import unittest
from pathlib import Path

import build_catalog_db
from backend.application.use_cases.catalog import LocateCatalogTrack
from backend.domain.errors import NotFoundError, SecurityBoundaryError
from backend.domain.models import LibraryScanResult, Track


def _make_track(
    rel_from_root: str,
    *,
    title: str,
    track_no: int = 1,
    disc_no: int | None = None,
    album: str = "Liberty",
    artist: str = "Anette Askvik",
) -> Track:
    filename = rel_from_root.rsplit("/", 1)[-1]
    folder = rel_from_root.rsplit("/", 2)[-2] if "/" in rel_from_root else ""
    rel_dir = rel_from_root.rsplit("/", 1)[0] if "/" in rel_from_root else ""
    return Track(
        id=rel_from_root,
        rel_from_target=filename,
        rel_from_root=rel_from_root,
        folder=folder,
        rel_dir=rel_dir,
        filename=filename,
        disc=disc_no,
        disc_raw=str(disc_no) if disc_no is not None else "",
        track=track_no,
        track_raw=f"{track_no:02d}",
        title=title,
        artist=artist,
        album=album,
        year="2011",
        duration_sec=345.0,
        duration="5:45",
        format="FLAC 24-bit/48 kHz",
    )


class _StubRoots:
    """Тестовый двойник MusicRootPort с контролем заблокированных подпапок (симлинков)."""

    def __init__(
        self,
        root: Path,
        *,
        valid_dirs: set[str],
        blocked_dirs: set[str] | None = None,
    ) -> None:
        self.root = root
        self.valid_dirs = valid_dirs
        self.blocked_dirs = blocked_dirs or set()

    def detect_roots(self) -> tuple[str, ...]:
        return (str(self.root),)

    def resolve_root(self, raw_root: str) -> Path:
        return self.root

    def resolve_subdir(self, root: Path, rel: str) -> Path:
        clean = rel.replace("\\", "/").strip("/")
        if clean in self.blocked_dirs:
            raise SecurityBoundaryError(f"Symlink escape blocked: {clean}")
        if clean not in self.valid_dirs:
            raise NotFoundError(f"Missing subdir: {clean}")
        return root / clean if clean else root

    def resolve_audio_file(self, root: Path, base_dir: Path, rel_item: str) -> Path:
        raise AssertionError(f"Unexpected resolve_audio_file call: {rel_item}")


class _StubLocator:
    """Тестовый двойник ReleaseDirLocatorPort, фиксирующий все вызовы fallback-поиска."""

    def __init__(self, result: str | None) -> None:
        self.result = result
        self.calls: list[tuple[str, str]] = []

    def find_release_dir(self, root: Path, *, rel_path: str = "", folder: str = "") -> str | None:
        self.calls.append((rel_path, folder))
        return self.result


class _StubScanner:
    """Тестовый двойник AudioScannerPort, фиксирующий список просканированных папок."""

    def __init__(self, by_dir: dict[str, tuple[Track, ...]]) -> None:
        self.by_dir = by_dir
        self.scanned_rels: list[str] = []

    def scan_directory(self, root: Path, target: Path, *, force: bool = False) -> LibraryScanResult:
        rel = "" if target == root else target.relative_to(root).as_posix()
        self.scanned_rels.append(rel)
        tracks = self.by_dir.get(rel, ())
        return LibraryScanResult(
            root=str(root),
            target_dir=str(target),
            rel=rel,
            track_count=len(tracks),
            album_count=1 if tracks else 0,
            total_sec=sum(t.duration_sec for t in tracks),
            total_duration="5:45",
            formats=("FLAC",),
            cue_only_dirs=(),
            tracks=tracks,
            cached=True,
        )

    def lookup_cached_duration(self, root: Path, rel_from_root: str) -> float | None:
        return None

    def read_duration(self, audio_path: Path) -> float:
        return 0.0


class LocateCatalogTrackTests(unittest.TestCase):
    """Тесты прямого поиска по file_rel_path, проверок безопасности и fallback."""

    def test_locate_uses_direct_file_rel_path_without_locator(self) -> None:
        root = Path("/virtual/music")
        rel_dir = "FAVNEW/Anette Askvik/Liberty"
        t1 = _make_track(f"{rel_dir}/01. Liberty.flac", title="Liberty", track_no=1)
        t2 = _make_track(f"{rel_dir}/02. Liberty (Live).flac", title="Liberty (Live)", track_no=2)

        roots = _StubRoots(root, valid_dirs={rel_dir})
        locator = _StubLocator(result="SHOULD_NOT_BE_CALLED")
        scanner = _StubScanner({rel_dir: (t1, t2)})

        use_case = LocateCatalogTrack(roots, locator, scanner)
        res = use_case.execute(
            str(root),
            rel_path="STALE/WRONG",
            folder="Wrong",
            title="Liberty",
            file_rel_path=f"{rel_dir}/02. Liberty (Live).flac",
        )

        self.assertEqual(locator.calls, [])
        self.assertEqual(res.rel, rel_dir)
        self.assertEqual(res.track, t2)

    def test_locate_handles_macos_nfd_vs_nfc_file_rel_path(self) -> None:
        root = Path("/virtual/music")
        rel_dir = "FAV/Erik Truffaz"
        disk_path_nfd = unicodedata.normalize("NFD", f"{rel_dir}/01. Rêve.flac")
        query_path_nfc = unicodedata.normalize("NFC", f"{rel_dir}/01. Rêve.flac")

        t = _make_track(disk_path_nfd, title="Rêve", artist="Erik Truffaz")
        roots = _StubRoots(root, valid_dirs={rel_dir})
        locator = _StubLocator(result=None)
        scanner = _StubScanner({rel_dir: (t,)})

        res = LocateCatalogTrack(roots, locator, scanner).execute(
            str(root),
            title="Rêve",
            file_rel_path=query_path_nfc,
        )

        self.assertEqual(locator.calls, [])
        self.assertEqual(res.track, t)

    def test_locate_rejects_traversal_and_absolute_file_rel_path(self) -> None:
        bad_paths = (
            "../secret/track.flac",
            "FAV/../../etc/passwd",
            "/etc/passwd",
            "C:\\Music\\track.flac",
            "FAV/bad\x00track.flac",
        )
        root = Path("/virtual/music")
        roots = _StubRoots(root, valid_dirs={"FAV/Album"})
        scanner = _StubScanner({})

        for bad_path in bad_paths:
            with self.subTest(bad_path=bad_path):
                # Отдельный locator на каждый кейс для независимой проверки вызовов
                locator = _StubLocator(result="FAV/Album")
                with self.assertRaises(SecurityBoundaryError):
                    LocateCatalogTrack(roots, locator, scanner).execute(
                        str(root),
                        folder="Album",
                        title="Track",
                        file_rel_path=bad_path,
                    )
                self.assertEqual(locator.calls, [])

    def test_locate_propagates_symlink_security_error_without_fallback(self) -> None:
        root = Path("/virtual/music")
        roots = _StubRoots(root, valid_dirs={"FAV/Safe"}, blocked_dirs={"FAV/EvilLink"})
        locator = _StubLocator(result="FAV/Safe")
        scanner = _StubScanner({})

        with self.assertRaises(SecurityBoundaryError):
            LocateCatalogTrack(roots, locator, scanner).execute(
                str(root),
                folder="Safe",
                title="Track",
                file_rel_path="FAV/EvilLink/01. Track.flac",
            )
        self.assertEqual(locator.calls, [])

    def test_locate_falls_back_when_file_rel_path_missing_or_moved(self) -> None:
        root = Path("/virtual/music")
        new_dir = "FAV/Anette Askvik/Liberty"
        t = _make_track(f"{new_dir}/01. Liberty.flac", title="Liberty", track_no=1)

        roots = _StubRoots(root, valid_dirs={new_dir})
        locator = _StubLocator(result=new_dir)
        scanner = _StubScanner({new_dir: (t,)})

        # Перенесённая папка (старый file_rel_path не найден -> fallback на locator)
        res_moved = LocateCatalogTrack(roots, locator, scanner).execute(
            str(root),
            rel_path=new_dir,
            folder="Liberty",
            title="Liberty",
            track_num="01",
            file_rel_path="OLD/Moved/01. Liberty.flac",
        )
        self.assertEqual(locator.calls, [(new_dir, "Liberty")])
        self.assertEqual(res_moved.track, t)

        # Старая запись без file_rel_path
        locator2 = _StubLocator(result=new_dir)
        res_old_db = LocateCatalogTrack(roots, locator2, scanner).execute(
            str(root),
            rel_path=new_dir,
            folder="Liberty",
            title="Liberty",
            file_rel_path=None,
        )
        self.assertEqual(locator2.calls, [(new_dir, "Liberty")])
        self.assertEqual(res_old_db.track, t)

    def test_locate_matches_renamed_file_in_same_parent_dir_without_duplicate_scan(self) -> None:
        root = Path("/virtual/music")
        rel_dir = "FAV/Anette Askvik/Liberty"
        t = _make_track(f"{rel_dir}/01 - Liberty (Remaster).flac", title="Liberty", track_no=1)

        roots = _StubRoots(root, valid_dirs={rel_dir})
        locator = _StubLocator(result=rel_dir)
        scanner = _StubScanner({rel_dir: (t,)})

        res = LocateCatalogTrack(roots, locator, scanner).execute(
            str(root),
            rel_path=rel_dir,
            folder="Liberty",
            title="Liberty",
            track_num="01",
            file_rel_path=f"{rel_dir}/01. Liberty.flac",
        )
        self.assertEqual(res.track, t)
        self.assertEqual(scanner.scanned_rels, [rel_dir])
        self.assertEqual(locator.calls, [])


class BackfillCatalogPathsTests(unittest.TestCase):
    """Тесты миграции схемы и сопоставления файлов в build_catalog_db.backfill_catalog_paths."""

    def test_backfill_migrates_legacy_schema_and_ignores_appledouble(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            music_root = tmp_path / "Music"
            album_dir = music_root / "FAVNEW" / "Anette Askvik" / "Liberty"
            album_dir.mkdir(parents=True)

            f1 = album_dir / "01. Liberty.flac"
            f1.write_bytes(b"fake-flac-1")
            f2 = album_dir / "02. The Bird Song.flac"
            f2.write_bytes(b"fake-flac-22")
            # AppleDouble от macOS должен игнорироваться
            (album_dir / "._01. Liberty.flac").write_bytes(b"junk")

            db_path = tmp_path / "legacy.db"
            conn = sqlite3.connect(db_path)
            try:
                # Старая 16-колоночная схема tracks (без file_rel_path / file_size / file_mtime)
                conn.executescript(
                    """
                    CREATE TABLE artists (id INTEGER PRIMARY KEY, norm_key TEXT UNIQUE, display_name TEXT);
                    CREATE TABLE releases (
                        id INTEGER PRIMARY KEY, dedup_key TEXT UNIQUE, edition_group_key TEXT,
                        artist_id INTEGER, artist_display TEXT, album TEXT, year TEXT, folder TEXT,
                        rel_path TEXT, source TEXT, formats_json TEXT, total_size_mb REAL,
                        track_count INTEGER, total_duration TEXT, total_sec REAL, tape_fit TEXT
                    );
                    CREATE TABLE tracks (
                        id INTEGER PRIMARY KEY, release_id INTEGER, disc TEXT, track_num TEXT,
                        title TEXT, artist TEXT, album TEXT, year TEXT, duration TEXT,
                        duration_sec REAL, codec TEXT, bit_depth INTEGER, sample_rate INTEGER,
                        bitrate_kbps INTEGER, channels INTEGER, format TEXT, size_mb REAL
                    );
                    INSERT INTO artists VALUES (1, 'anette askvik', 'Anette Askvik');
                    INSERT INTO releases VALUES (
                        1, 'k', 'eg', 1, 'Anette Askvik', 'Liberty', '2011', 'Liberty',
                        '', '', '[]', 10.0, 2, '9:26', 566.0, '1 сторона C60'
                    );
                    INSERT INTO tracks VALUES (1, 1, '', '01', 'Liberty', 'Anette Askvik', 'Liberty', '2011', '5:45', 345.0, 'FLAC', 24, 48000, 1400, 2, 'FLAC', 5.0);
                    INSERT INTO tracks VALUES (2, 1, '', '02', 'The Bird Song', 'Anette Askvik', 'Liberty', '2011', '3:41', 221.0, 'FLAC', 24, 48000, 1400, 2, 'FLAC', 5.0);
                    """
                )
                conn.commit()

                # Dry-run не должен сохранять изменения
                dry_stats = build_catalog_db.backfill_catalog_paths(
                    conn, music_root, dry_run=True, update_rel_path=True, use_mutagen=False
                )
                self.assertEqual(dry_stats.tracks_matched_filename, 2)
                self.assertIsNone(
                    conn.execute("SELECT file_rel_path FROM tracks WHERE id = 1").fetchone()[0]
                )

                # Реальный прогон с обновлением releases.rel_path
                stats = build_catalog_db.backfill_catalog_paths(
                    conn, music_root, dry_run=False, update_rel_path=True, use_mutagen=False
                )
                self.assertEqual(stats.releases_rel_updated, 1)
                self.assertEqual(stats.tracks_matched_filename, 2)

                row1 = conn.execute(
                    "SELECT file_rel_path, file_size FROM tracks WHERE id = 1"
                ).fetchone()
                row2 = conn.execute(
                    "SELECT file_rel_path, file_size FROM tracks WHERE id = 2"
                ).fetchone()
                self.assertEqual(
                    row1, ("FAVNEW/Anette Askvik/Liberty/01. Liberty.flac", len(b"fake-flac-1"))
                )
                self.assertEqual(
                    row2, ("FAVNEW/Anette Askvik/Liberty/02. The Bird Song.flac", len(b"fake-flac-22"))
                )
                self.assertEqual(
                    conn.execute("SELECT rel_path FROM releases WHERE id = 1").fetchone()[0],
                    "FAVNEW/Anette Askvik/Liberty",
                )
            finally:
                conn.close()

    def test_backfill_does_not_assign_single_cue_image_to_multiple_tracks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            music_root = tmp_path / "Music"
            album_dir = music_root / "Collection" / "Artist" / "Album"
            album_dir.mkdir(parents=True)
            (album_dir / "Album.flac").write_bytes(b"single-cue-image")

            db_path = tmp_path / "cue.db"
            conn = sqlite3.connect(db_path)
            try:
                build_catalog_db.init_schema(conn)
                conn.execute(
                    "INSERT INTO artists (id, norm_key, display_name) VALUES (1, 'artist', 'Artist')"
                )
                conn.execute(
                    "INSERT INTO releases (id, dedup_key, edition_group_key, artist_id, artist_display, album, year, folder, rel_path, track_count) "
                    "VALUES (1, 'k', 'eg', 1, 'Artist', 'Album', '2001', 'Album', 'Collection/Artist/Album', 2)"
                )
                conn.execute(
                    "INSERT INTO tracks (id, release_id, track_num, title, duration_sec) VALUES (1, 1, '01', 'First Song', 200.0)"
                )
                conn.execute(
                    "INSERT INTO tracks (id, release_id, track_num, title, duration_sec) VALUES (2, 1, '02', 'Second Song', 210.0)"
                )
                conn.commit()

                stats = build_catalog_db.backfill_catalog_paths(
                    conn, music_root, dry_run=False, use_mutagen=False
                )
                self.assertEqual(stats.tracks_matched_filename, 0)
                self.assertEqual(stats.tracks_unmatched, 2)
                paths = [
                    r[0] for r in conn.execute("SELECT file_rel_path FROM tracks ORDER BY id").fetchall()
                ]
                self.assertEqual(paths, [None, None])
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()