# tests/test_m3u_rules.py
"""Unit-тесты для чистых правил .m3u-плейлистов (`backend/domain/m3u_rules.py`)."""

from __future__ import annotations

import unittest
from pathlib import Path

from backend.domain import (
    ValidationError,
    build_m3u_lines,
    choose_save_directory,
    estimate_total_duration,
    is_path_within_root,
    render_m3u_content,
    sanitize_m3u_filename,
    validate_audio_extension,
)


class M3URulesTests(unittest.TestCase):
    def test_sanitize_m3u_filename_normalizes_extension(self) -> None:
        self.assertEqual(sanitize_m3u_filename("00A - Artist C90"), "00A - Artist C90.m3u")
        self.assertEqual(sanitize_m3u_filename("  mix.m3u8  "), "mix.m3u")
        self.assertEqual(sanitize_m3u_filename("MIX.M3U8"), "MIX.m3u")
        self.assertEqual(sanitize_m3u_filename("ready.m3u"), "ready.m3u")
        self.assertEqual(sanitize_m3u_filename("00B - Кино C90"), "00B - Кино C90.m3u")

    def test_sanitize_m3u_filename_rejects_unsafe_names(self) -> None:
        bad_names = ["", "   ", "dir/mix.m3u", "dir\\mix.m3u", ".", "..", ".hidden.m3u", "bad\n.m3u", "a\x7fb"]
        for bad in bad_names:
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    sanitize_m3u_filename(bad)

    def test_validate_audio_extension(self) -> None:
        validate_audio_extension("01.FLAC")
        validate_audio_extension(Path("/Music/track.dsf"))
        for bad in ["notes.txt", "album.cue", "list.m3u", "README"]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    validate_audio_extension(bad)
        validate_audio_extension("track.custom", allowed_extensions=frozenset({".custom"}))

    def test_is_path_within_root_blocks_traversal_and_prefix_trick(self) -> None:
        root = Path("/Music")
        self.assertTrue(is_path_within_root(Path("/Music"), root))
        self.assertTrue(is_path_within_root(Path("/Music/Jazz/01.flac"), root))
        self.assertTrue(is_path_within_root(Path("/Music/Jazz/../Rock/02.flac"), root))
        self.assertFalse(is_path_within_root(Path("/Music/../etc/passwd"), root))
        self.assertFalse(is_path_within_root(Path("/Music2/Jazz/01.flac"), root))

    def test_choose_save_directory_common_parent_logic(self) -> None:
        root = Path("/Music")
        target = Path("/Music/Jazz/Miles")

        inside = [
            Path("/Music/Jazz/Miles/Kind Of Blue/01.flac"),
            Path("/Music/Jazz/Miles/Sketches/02.flac"),
        ]
        self.assertEqual(choose_save_directory(root, target, inside), target)

        cross_artist = [
            Path("/Music/Jazz/Miles/Kind Of Blue/01.flac"),
            Path("/Music/Jazz/Truffaz/Bending/04.flac"),
        ]
        self.assertEqual(choose_save_directory(root, target, cross_artist), Path("/Music/Jazz"))
        self.assertEqual(
            choose_save_directory(root, target, cross_artist, save_in_common_parent=False),
            target,
        )

        cross_genre = [
            Path("/Music/Jazz/Miles/01.flac"),
            Path("/Music/Rock/Pink Floyd/02.flac"),
        ]
        self.assertEqual(choose_save_directory(root, target, cross_genre), root)

        with self.assertRaises(ValidationError):
            choose_save_directory(root, target, [])

    def test_build_m3u_lines_and_render_content(self) -> None:
        playlist_dir = Path("/Music/Jazz")
        audio_paths = [
            Path("/Music/Jazz/Miles/01.flac"),
            Path("/Music/Rock/Track 02.flac"),
        ]
        lines = build_m3u_lines(playlist_dir, audio_paths)
        self.assertEqual(lines, ("Miles/01.flac", "../Rock/Track 02.flac"))
        self.assertEqual(render_m3u_content(lines), "Miles/01.flac\n../Rock/Track 02.flac\n")

        with self.assertRaises(ValidationError):
            render_m3u_content([])

    def test_estimate_total_duration(self) -> None:
        self.assertEqual(estimate_total_duration([], gap_sec=2.0), (0.0, 0.0))
        self.assertEqual(estimate_total_duration([180.0], gap_sec=2.0), (180.0, 180.0))
        self.assertEqual(estimate_total_duration([180.0, 200.0, 120.0], gap_sec=2.0), (500.0, 504.0))
        self.assertEqual(estimate_total_duration([-5.0, 10.256], gap_sec=-3.0), (10.26, 10.26))


if __name__ == "__main__":
    unittest.main()