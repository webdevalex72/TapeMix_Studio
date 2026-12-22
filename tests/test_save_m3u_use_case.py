# tests/test_save_m3u_use_case.py
"""
Unit-тесты слоя application (`backend/application/use_cases/*`).
Проверяют бизнес-сценарии на in-memory заглушках: без SMB, SQLite и FastAPI.
"""

from __future__ import annotations

import unittest

from backend.application.ports import LegacyMakeM3UData, PlaylistDeleteOutcome
from backend.application.use_cases import (
    DeletePlaylists,
    ImportFromMakeM3U,
    LocateCatalogTrack,
    ParseAndMatchTracklist,
    ResolveTracklist,
    SaveM3USide,
    format_tuples_text,
)
from backend.domain.errors import (
    ConflictError,
    NotFoundError,
    SecurityBoundaryError,
    ValidationError,
)
from backend.domain.models import CatalogTrack, Track
from tests.fakes import (
    FakeAudioScannerPort,
    FakeCatalogRepositoryPort,
    FakeLegacyMakeM3UPort,
    FakeM3UWriterPort,
    FakeMusicRootPort,
    FakePlaylistRepositoryPort,
    FakeReleaseDirLocatorPort,
)


def _sample_track(
    rel_from_root: str,
    title: str,
    album: str,
    *,
    artist: str = "Artist",
    folder: str = "Album",
    track: int = 1,
    duration_sec: float = 180.0,
) -> Track:
    filename = rel_from_root.rsplit("/", 1)[-1]
    rel_dir = rel_from_root.rsplit("/", 1)[0] if "/" in rel_from_root else ""
    return Track(
        id=rel_from_root,
        rel_from_target=filename,
        rel_from_root=rel_from_root,
        folder=folder,
        rel_dir=rel_dir,
        filename=filename,
        disc=None,
        disc_raw="",
        track=track,
        track_raw=f"{track:02d}",
        title=title,
        artist=artist,
        album=album,
        year="2001",
        duration_sec=duration_sec,
        duration="3:00",
        format="FLAC 16/44",
    )


class SaveM3USideTests(unittest.TestCase):
    def setUp(self) -> None:
        self.roots = FakeMusicRootPort(
            roots=("/Music",),
            dirs=("/Music", "/Music/Jazz", "/Music/Jazz/Miles", "/Music/Jazz/Truffaz"),
            files=(
                "/Music/Jazz/Miles/01.flac",
                "/Music/Jazz/Miles/02.flac",
                "/Music/Jazz/Truffaz/04.flac",
                "/Music/Jazz/Miles/readme.txt",
            ),
            symlinks=("/Music/Jazz/Miles/link.flac",),
        )
        self.scanner = FakeAudioScannerPort(
            cached_durations={("/Music", "Jazz/Miles/01.flac"): 180.0},
            disk_durations={"/Music/Jazz/Miles/02.flac": 125.0, "/Music/Jazz/Truffaz/04.flac": 210.0},
        )
        self.writer = FakeM3UWriterPort(symlinks=("/Music/Jazz/Miles/symlink.m3u",))
        self.use_case = SaveM3USide(self.roots, self.scanner, self.writer)

    def test_saves_relative_utf8_m3u_and_uses_cache_plus_disk_fallback(self) -> None:
        saved = self.use_case.execute(
            "/Music",
            "Jazz/Miles",
            "00A - Miles C90.m3u8",
            ["01.flac", "02.flac"],
        )
        self.assertEqual(saved.filename, "00A - Miles C90.m3u")
        self.assertEqual(saved.path, "/Music/Jazz/Miles/00A - Miles C90.m3u")
        self.assertEqual(saved.save_rel, "Jazz/Miles")
        self.assertFalse(saved.moved_to_common_parent)
        self.assertEqual(saved.track_count, 2)
        self.assertEqual(saved.total_sec, 305.0)
        self.assertEqual(saved.total_duration, "5:05")
        self.assertEqual(self.writer.written[saved.path], "01.flac\n02.flac\n")
        # 01.flac пришёл из кэша, поэтому read_duration вызывался только для 02.flac
        self.assertEqual(self.scanner.read_calls, ["/Music/Jazz/Miles/02.flac"])

    def test_moves_playlist_to_common_parent_when_tracks_cross_folders(self) -> None:
        saved = self.use_case.execute(
            "/Music",
            "Jazz/Miles",
            "00A - Jazz Mix",
            ["Jazz/Miles/01.flac", "Jazz/Truffaz/04.flac"],
            tracks_from_root=True,
            save_in_common_parent=True,
        )
        self.assertTrue(saved.moved_to_common_parent)
        self.assertEqual(saved.save_rel, "Jazz")
        self.assertEqual(saved.path, "/Music/Jazz/00A - Jazz Mix.m3u")
        self.assertEqual(
            self.writer.written[saved.path],
            "Miles/01.flac\nTruffaz/04.flac\n",
        )

    def test_conflict_without_overwrite_and_success_with_overwrite(self) -> None:
        self.use_case.execute("/Music", "Jazz/Miles", "mix.m3u", ["01.flac"])
        with self.assertRaises(ConflictError):
            self.use_case.execute("/Music", "Jazz/Miles", "mix.m3u", ["02.flac"])
        saved = self.use_case.execute(
            "/Music", "Jazz/Miles", "mix.m3u", ["02.flac"], overwrite=True
        )
        self.assertEqual(self.writer.written[saved.path], "02.flac\n")

    def test_rejects_empty_list_traversal_symlink_and_non_audio(self) -> None:
        with self.assertRaises(ValidationError):
            self.use_case.execute("/Music", "Jazz/Miles", "mix.m3u", [])
        with self.assertRaises(SecurityBoundaryError):
            self.use_case.execute("/Music", "Jazz/Miles", "mix.m3u", ["../../../etc/passwd"])
        with self.assertRaises(ValidationError):
            self.use_case.execute("/Music", "Jazz/Miles", "mix.m3u", ["link.flac"])
        with self.assertRaises(ValidationError):
            self.use_case.execute("/Music", "Jazz/Miles", "mix.m3u", ["readme.txt"])
        with self.assertRaises(SecurityBoundaryError):
            self.use_case.execute("/Music", "Jazz/Miles", "symlink.m3u", ["01.flac"])


class BuilderAndCatalogUseCasesTests(unittest.TestCase):
    def test_import_from_make_m3u_and_escape_quotes(self) -> None:
        text = format_tuples_text([('Album "X" \\ 1', "04", "Always You")])
        self.assertEqual(text, '("Album \\"X\\" \\\\ 1", "04", "Always You"),')

        missing = ImportFromMakeM3U(FakeLegacyMakeM3UPort(LegacyMakeM3UData(exists=False)))
        with self.assertRaises(NotFoundError):
            missing.execute()

        present = ImportFromMakeM3U(
            FakeLegacyMakeM3UPort(
                LegacyMakeM3UData(
                    exists=True,
                    default_root="/Volumes/MediaServer-1/Music/Zelmani",
                    rel_from_root="Zelmani",
                    side_a=(("Zelmani (1995)", "04", "Always You"),),
                    side_b=(("Dreams", "02", "I Can't Change"),),
                )
            )
        ).execute()
        self.assertEqual(present.rel_from_root, "Zelmani")
        self.assertIn("Always You", present.text_a)
        self.assertIn("I Can't Change", present.text_b)

    def test_parse_and_match_auto_splits_single_block(self) -> None:
        t1 = _sample_track("Artist/A/01.flac", "Always You", "Debut", folder="Debut", track=1)
        t2 = _sample_track("Artist/B/02.flac", "Quiet Rain", "Second", folder="Second", track=2)
        roots = FakeMusicRootPort(dirs=("/Music", "/Music/Artist"))
        scanner = FakeAudioScannerPort(tracks_by_dir={"/Music/Artist": [t1, t2]})

        res = ParseAndMatchTracklist(roots, scanner).execute(
            "/Music",
            "Artist",
            text_a="SIDE A\n01. Always You\nSIDE B\n02. Quiet Rain\n",
            text_b="",
        )
        self.assertTrue(res.detected_split)
        self.assertEqual(res.side_a[0].track, t1)
        self.assertEqual(res.side_b[0].track, t2)
        self.assertEqual(res.split_text_a, "01. Always You")
        self.assertEqual(res.split_text_b, "02. Quiet Rain")

    def test_resolve_tracklist_via_catalog_with_gaps(self) -> None:
        c1 = CatalogTrack(
            id=1, release_id=10, artist="Erik Truffaz", album="Bending New Corners",
            year="1999", disc="", track_num="01", title="Siegfried",
            duration="5:00", duration_sec=300.0, format="FLAC 24-bit/96 kHz",
            bit_depth=24, sample_rate=96000, folder="Truffaz", rel_path="Jazz/Truffaz",
            categories=("FAV", "HiRes"),
        )
        c2 = CatalogTrack(
            id=2, release_id=10, artist="Erik Truffaz", album="Bending New Corners",
            year="1999", disc="", track_num="02", title="Bending New Corners",
            duration="4:00", duration_sec=240.0, format="FLAC 24-bit/96 kHz",
            bit_depth=24, sample_rate=96000, folder="Truffaz", rel_path="Jazz/Truffaz",
            categories=("FAV", "HiRes"),
        )
        res = ResolveTracklist(FakeCatalogRepositoryPort([c1, c2])).execute(
            "SIDE A\nSiegfried\nBending New Corners\nSIDE B\nMissing Song\n",
            hires_only=True,
            gap_sec=3.0,
        )
        self.assertTrue(res.detected_split)
        self.assertEqual(res.side_a.found_count, 2)
        self.assertEqual(res.side_a.items[0].track, c1)
        self.assertEqual(res.side_a.items[1].track, c2)
        self.assertEqual(res.side_a.pure_duration, "9:00")
        self.assertEqual(res.side_a.with_gaps_duration, "9:03")
        self.assertEqual(res.side_b.found_count, 0)
        self.assertEqual(res.side_b.items[0].status, "not_found")

    def test_locate_catalog_track_uses_file_rel_path_hint_and_handles_missing(self) -> None:
        tr = _sample_track(
            "Jazz/Truffaz/04.flac", "Bending", "Bending New Corners",
            artist="Erik Truffaz", folder="Truffaz", track=4,
        )
        roots = FakeMusicRootPort(dirs=("/Music", "/Music/Jazz/Truffaz"))
        locator = FakeReleaseDirLocatorPort(by_rel={"Jazz/Truffaz": "Jazz/Truffaz"})
        scanner = FakeAudioScannerPort(tracks_by_dir={"/Music/Jazz/Truffaz": [tr]})
        uc = LocateCatalogTrack(roots, locator, scanner)

        located = uc.execute(
            "/Music",
            title="Bending",
            artist="Erik Truffaz",
            folder="Truffaz",
            track_num="04",
            file_rel_path="Jazz/Truffaz/04.flac",
        )
        self.assertEqual(located.rel, "Jazz/Truffaz")
        self.assertEqual(located.track, tr)

        with self.assertRaises(NotFoundError):
            uc.execute("/Music", title="Ghost", folder="UnknownFolder")


class DeletePlaylistsTests(unittest.TestCase):
    def test_requires_confirmation_and_aggregates_partial_errors(self) -> None:
        roots = FakeMusicRootPort(dirs=("/Music",))
        repo = FakePlaylistRepositoryPort(
            outcomes={
                "old.m3u": PlaylistDeleteOutcome(ok=True, sidecar_deleted=True),
                "bad.m3u": PlaylistDeleteOutcome(ok=False, error="Нет доступа"),
            }
        )
        uc = DeletePlaylists(roots, repo)

        with self.assertRaises(ValidationError):
            uc.execute("/Music", ["old.m3u"], confirmed=False)

        res = uc.execute("/Music", ["old.m3u", "  ", "bad.m3u"], confirmed=True)
        self.assertEqual(res.deleted, ("old.m3u",))
        self.assertEqual(res.sidecars_deleted, 1)
        self.assertEqual(len(res.errors), 2)
        self.assertEqual(res.errors[0].error, "Пустой путь.")
        self.assertEqual(res.errors[1].error, "Нет доступа")


if __name__ == "__main__":
    unittest.main()