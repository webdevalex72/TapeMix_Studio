# tests/test_dlna_index.py
"""Unit-тесты адаптера MiniDLNA PLAYLISTS, классификатора статусов и ScanPlaylists."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unicodedata
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest.mock import patch

from backend.adapters.outbound.dlna_index import (
    SqliteDlnaPlaylistIndex,
    extract_dlna_rel_path,
)
from backend.application.ports import (
    PlaylistDeleteOutcome,
    PlaylistPreviewResult,
    PlaylistScanResult,
)
from backend.application.use_cases.playlists import ScanPlaylists
from backend.domain.models import (
    DlnaPlaylistEntry,
    PlaylistInfo,
    classify_dlna_playlist_status,
)


def _create_minidlna_db(
    db_path: Path,
    rows: Sequence[tuple[str, str, int, int, int | None]],
) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE PLAYLISTS (
                ID INTEGER PRIMARY KEY AUTOINCREMENT,
                NAME TEXT,
                PATH TEXT,
                ITEMS INTEGER DEFAULT 0,
                FOUND INTEGER DEFAULT 0,
                TIMESTAMP INTEGER DEFAULT 0
            )
            """
        )
        conn.executemany(
            "INSERT INTO PLAYLISTS (NAME, PATH, ITEMS, FOUND, TIMESTAMP) VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()


def _make_playlist_info(rel_path: str) -> PlaylistInfo:
    name = rel_path.rsplit("/", 1)[-1]
    folder = rel_path.rsplit("/", 1)[0] if "/" in rel_path else ""
    return PlaylistInfo(
        rel_path=rel_path,
        name=name,
        folder=folder,
        size_bytes=512,
        size="512 B",
        mtime="2026-12-21 14:16",
        entry_count=10,
        has_appledouble=False,
    )


class _StubRoots:
    def __init__(self, root: Path) -> None:
        self.root = root

    def detect_roots(self) -> tuple[str, ...]:
        return (str(self.root),)

    def resolve_root(self, raw_root: str) -> Path:
        return self.root

    def resolve_subdir(self, root: Path, rel: str) -> Path:
        return root / rel if rel else root

    def resolve_audio_file(self, root: Path, base_dir: Path, rel_item: str) -> Path:
        raise AssertionError("Unexpected resolve_audio_file call")


class _StubPlaylistRepo:
    def __init__(self, items: Sequence[PlaylistInfo]) -> None:
        self._items = tuple(items)

    def get_default_root_candidates(self) -> tuple[str, ...]:
        return ()

    def get_skip_dirs(self) -> frozenset[str]:
        return frozenset()

    def get_supported_extensions(self) -> tuple[str, ...]:
        return (".m3u",)

    def normalize_extensions(self, extensions: Sequence[str] | None) -> tuple[str, ...]:
        return tuple(extensions) if extensions else (".m3u",)

    def scan(self, root: Path, scan_dir: Path, extensions: Sequence[str]) -> PlaylistScanResult:
        return PlaylistScanResult(
            scan_dir=str(scan_dir),
            rel="",
            count=len(self._items),
            total_bytes=512 * len(self._items),
            total_size="1 KB",
            items=self._items,
        )

    def preview(self, root: Path, rel_path: str) -> PlaylistPreviewResult:
        raise AssertionError("Unexpected preview call")

    def delete_one(self, root: Path, rel_path: str) -> PlaylistDeleteOutcome:
        raise AssertionError("Unexpected delete_one call")


class _StubDlnaIndex:
    def __init__(
        self,
        entries: dict[str, DlnaPlaylistEntry] | None,
        mtimes: dict[str, float | None] | None = None,
    ) -> None:
        self._entries = entries
        self._mtimes = mtimes or {}

    def load_playlists(self, root: Path) -> dict[str, DlnaPlaylistEntry] | None:
        return self._entries

    def get_file_mtime(self, root: Path, rel_path: str) -> float | None:
        return self._mtimes.get(rel_path)


class ExtractDlnaRelPathTests(unittest.TestCase):
    def test_strips_keenetic_prefix_and_preserves_raw_spaces(self) -> None:
        raw = (
            "/tmp/mnt/b713f484-1194-406a-b002-c1999c100143/Music/"
            "Favorite/Yello -  Timelab (2026)/( 546 706-2 )/00B - Erik Truffaz & Murcof C90.m3u"
        )
        self.assertEqual(
            extract_dlna_rel_path(raw, root_name="Music"),
            "Favorite/Yello -  Timelab (2026)/( 546 706-2 )/00B - Erik Truffaz & Murcof C90.m3u",
        )

    def test_keeps_nested_music_folder_name(self) -> None:
        raw = "/tmp/mnt/uuid/Music/Artist/Music/mix.m3u"
        self.assertEqual(extract_dlna_rel_path(raw, root_name="Music"), "Artist/Music/mix.m3u")

    def test_ignores_paths_outside_music_root(self) -> None:
        self.assertIsNone(extract_dlna_rel_path("/tmp/mnt/uuid/Video/movie.m3u", root_name="Music"))
        self.assertIsNone(extract_dlna_rel_path("/tmp/mnt/uuid/Music/../secret.m3u", root_name="Music"))


class ClassifyDlnaStatusTests(unittest.TestCase):
    def test_all_five_statuses_and_tolerance(self) -> None:
        self.assertEqual(
            classify_dlna_playlist_status(None, dlna_available=False).state,
            "unavailable",
        )
        self.assertEqual(
            classify_dlna_playlist_status(None, dlna_available=True).state,
            "missing",
        )

        ok_entry = DlnaPlaylistEntry(
            rel_path="Fav/a.m3u",
            name="a",
            items=10,
            found=10,
            timestamp=1000.0,
        )
        # Ровно на границе допуска (-2.0 c) ещё считается актуальным.
        self.assertEqual(
            classify_dlna_playlist_status(ok_entry, dlna_available=True, file_mtime=1002.0).state,
            "indexed_ok",
        )
        # Старше порога -> stale.
        self.assertEqual(
            classify_dlna_playlist_status(ok_entry, dlna_available=True, file_mtime=1002.5).state,
            "stale",
        )

        partial_entry = DlnaPlaylistEntry(
            rel_path="Fav/b.m3u",
            name="00B - Erik Truffaz &amp;amp; Murcof C90",
            items=10,
            found=8,
            timestamp=1000.0,
        )
        st_partial = classify_dlna_playlist_status(
            partial_entry, dlna_available=True, file_mtime=1000.0
        )
        self.assertEqual(st_partial.state, "partial")
        self.assertTrue(st_partial.has_amp_escape)

        # Если файл одновременно и неполный, и перезаписан позже индекса -> stale с сохранением found/items.
        st_stale_partial = classify_dlna_playlist_status(
            partial_entry, dlna_available=True, file_mtime=2000.0
        )
        self.assertEqual(st_stale_partial.state, "stale")
        self.assertEqual(st_stale_partial.found, 8)
        self.assertEqual(st_stale_partial.items, 10)

        empty_entry = DlnaPlaylistEntry(
            rel_path="Fav/empty.m3u",
            name="empty",
            items=0,
            found=0,
            timestamp=1000.0,
        )
        self.assertEqual(
            classify_dlna_playlist_status(empty_entry, dlna_available=True, file_mtime=1000.0).state,
            "partial",
        )


class SqliteDlnaPlaylistIndexTests(unittest.TestCase):
    def test_reads_playlists_ro_handles_amp_and_leaves_no_wal_sidecars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            music_root = Path(tmp_dir).resolve() / "Music"
            music_root.mkdir(parents=True)
            db_path = music_root / ".dlna_files.db"
            nfc_path = unicodedata.normalize(
                "NFC",
                "/tmp/mnt/b713f484-1194-406a-b002-c1999c100143/Music/"
                "Favorite/00B - Erik Truffaz & Murcof Rêve C90.m3u",
            )
            _create_minidlna_db(
                db_path,
                [
                    ("00B - Erik Truffaz &amp;amp; Murcof Rêve C90", nfc_path, 10, 10, 1_797_855_385),
                    ("VideoList", "/tmp/mnt/b713f484-1194-406a-b002-c1999c100143/Video/list.m3u", 3, 3, 1_797_855_385),
                ],
            )

            adapter = SqliteDlnaPlaylistIndex()
            entries = adapter.load_playlists(music_root)
            assert entries is not None
            self.assertEqual(len(entries), 1)
            key = unicodedata.normalize("NFC", "Favorite/00B - Erik Truffaz & Murcof Rêve C90.m3u")
            self.assertIn(key, entries)
            self.assertEqual(entries[key].name, "00B - Erik Truffaz &amp;amp; Murcof Rêve C90")
            self.assertEqual(entries[key].found, 10)
            self.assertFalse((music_root / ".dlna_files.db-wal").exists())
            self.assertFalse((music_root / ".dlna_files.db-shm").exists())

            # Проверка get_file_mtime и границ пути.
            pl_file = music_root / "Favorite" / "test.m3u"
            pl_file.parent.mkdir(parents=True)
            pl_file.write_text("#EXTM3U\n", encoding="utf-8")
            os.utime(pl_file, (1_700_000_000.0, 1_700_000_000.0))
            self.assertEqual(adapter.get_file_mtime(music_root, "Favorite/test.m3u"), 1_700_000_000.0)
            self.assertIsNone(adapter.get_file_mtime(music_root, "../secret.m3u"))

    def test_falls_back_to_immutable_on_operational_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            music_root = Path(tmp_dir).resolve() / "Music"
            music_root.mkdir(parents=True)
            db_path = music_root / ".dlna_files.db"
            _create_minidlna_db(
                db_path,
                [("Mix", "/tmp/mnt/uuid/Music/Fav/Mix.m3u", 5, 5, 1_797_753_251)],
            )

            seen_uris: list[str] = []
            real_connect = sqlite3.connect

            def fake_connect(database: str, *args, **kwargs):
                seen_uris.append(database)
                if "immutable=1" not in database:
                    raise sqlite3.OperationalError("locking protocol")
                return real_connect(database, *args, **kwargs)

            with patch("backend.adapters.outbound.dlna_index.sqlite3.connect", side_effect=fake_connect):
                entries = SqliteDlnaPlaylistIndex().load_playlists(music_root)

            assert entries is not None
            self.assertIn("Fav/Mix.m3u", entries)
            self.assertEqual(len(seen_uris), 2)
            self.assertTrue(seen_uris[0].endswith("?mode=ro"))
            self.assertTrue(seen_uris[1].endswith("?mode=ro&immutable=1"))

    def test_returns_none_for_missing_corrupt_no_table_and_symlink(self) -> None:
        adapter = SqliteDlnaPlaylistIndex()
        with tempfile.TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir).resolve()
            music_root = base / "Music"
            music_root.mkdir(parents=True)

            # Отсутствует
            self.assertIsNone(adapter.load_playlists(music_root))

            # Битый файл
            db_path = music_root / ".dlna_files.db"
            db_path.write_bytes(b"not a sqlite database")
            self.assertIsNone(adapter.load_playlists(music_root))

            # Валидная БД без таблицы PLAYLISTS
            db_path.unlink()
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE OTHER (id INTEGER)")
            conn.commit()
            conn.close()
            self.assertIsNone(adapter.load_playlists(music_root))

            # Симлинк за пределы Music
            outside_db = base / "outside.db"
            _create_minidlna_db(
                outside_db,
                [("Mix", "/tmp/mnt/uuid/Music/Fav/Mix.m3u", 5, 5, 1_797_753_251)],
            )
            db_path.unlink()
            try:
                db_path.symlink_to(outside_db)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"Симлинки недоступны: {exc}")
            self.assertIsNone(adapter.load_playlists(music_root))


class ScanPlaylistsDlnaEnrichmentTests(unittest.TestCase):
    def test_enriches_statuses_nfd_summary_and_casefold_collision_guard(self) -> None:
        root = Path("/virtual/Music")
        nfd_rel = unicodedata.normalize("NFD", "Fav/Rêve.m3u")
        nfc_rel = unicodedata.normalize("NFC", "Fav/Rêve.m3u")

        items = [
            _make_playlist_info(nfd_rel),
            _make_playlist_info("Fav/Partial.m3u"),
            _make_playlist_info("Fav/Stale.m3u"),
            _make_playlist_info("Fav/Missing.m3u"),
            _make_playlist_info("Fav/AMBIG.M3U"),
        ]
        entries = {
            nfc_rel: DlnaPlaylistEntry(nfc_rel, "Rêve &amp;amp; Co", 10, 10, 1000.0),
            "Fav/Partial.m3u": DlnaPlaylistEntry("Fav/Partial.m3u", "Partial", 10, 8, 1000.0),
            "Fav/Stale.m3u": DlnaPlaylistEntry("Fav/Stale.m3u", "Stale", 6, 6, 1000.0),
            # Коллизия по регистру: AMBIG.M3U не должен случайно сматчиться.
            "Fav/ambig.m3u": DlnaPlaylistEntry("Fav/ambig.m3u", "a1", 5, 5, 1000.0),
            "Fav/Ambig.m3u": DlnaPlaylistEntry("Fav/Ambig.m3u", "a2", 5, 5, 1000.0),
        }
        mtimes = {
            nfd_rel: 1000.0,
            "Fav/Partial.m3u": 1000.0,
            "Fav/Stale.m3u": 1200.0,
        }

        res = ScanPlaylists(
            _StubRoots(root),
            _StubPlaylistRepo(items),
            dlna_index=_StubDlnaIndex(entries, mtimes),
        ).execute(str(root))

        self.assertTrue(res.dlna_available)
        assert res.dlna_summary is not None
        self.assertEqual(res.dlna_summary.indexed_ok, 1)
        self.assertEqual(res.dlna_summary.partial, 1)
        self.assertEqual(res.dlna_summary.stale, 1)
        self.assertEqual(res.dlna_summary.missing, 2)
        self.assertEqual(res.dlna_summary.unavailable, 0)

        by_rel = {item.rel_path: item.dlna for item in res.items}
        assert by_rel[nfd_rel] is not None
        self.assertEqual(by_rel[nfd_rel].state, "indexed_ok")
        self.assertTrue(by_rel[nfd_rel].has_amp_escape)
        assert by_rel["Fav/Partial.m3u"] is not None
        self.assertEqual(by_rel["Fav/Partial.m3u"].state, "partial")
        assert by_rel["Fav/Stale.m3u"] is not None
        self.assertEqual(by_rel["Fav/Stale.m3u"].state, "stale")
        assert by_rel["Fav/Missing.m3u"] is not None
        self.assertEqual(by_rel["Fav/Missing.m3u"].state, "missing")
        assert by_rel["Fav/AMBIG.M3U"] is not None
        self.assertEqual(by_rel["Fav/AMBIG.M3U"].state, "missing")

    def test_unavailable_and_legacy_none_adapter_modes(self) -> None:
        root = Path("/virtual/Music")
        items = [_make_playlist_info("Fav/One.m3u")]

        # Адаптер не передан (совместимость со старыми тестами).
        legacy_res = ScanPlaylists(_StubRoots(root), _StubPlaylistRepo(items)).execute(str(root))
        self.assertFalse(legacy_res.dlna_available)
        self.assertIsNone(legacy_res.dlna_summary)
        self.assertIsNone(legacy_res.items[0].dlna)

        # Адаптер передан, но .dlna_files.db недоступна.
        unavail_res = ScanPlaylists(
            _StubRoots(root),
            _StubPlaylistRepo(items),
            dlna_index=_StubDlnaIndex(None),
        ).execute(str(root))
        self.assertFalse(unavail_res.dlna_available)
        assert unavail_res.dlna_summary is not None
        self.assertEqual(unavail_res.dlna_summary.unavailable, 1)
        assert unavail_res.items[0].dlna is not None
        self.assertEqual(unavail_res.items[0].dlna.state, "unavailable")


if __name__ == "__main__":
    unittest.main()