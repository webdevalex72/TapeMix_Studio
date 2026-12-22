# tests/test_parser.py
"""Unit-тесты для нормализации текста (`text_norm.py`) и парсера (`parser.py`)."""

from __future__ import annotations

import unicodedata
import unittest

from backend.domain import (
    fmt_time,
    norm_compact,
    norm_loose,
    parse_disc_track,
    parse_single_block,
    parse_track_no,
    strip_trailing_duration,
)


class TextNormTests(unittest.TestCase):
    def test_norm_loose_handles_macos_nfd_and_typography(self) -> None:
        nfd = unicodedata.normalize("NFD", "Мой путь — I\u2019ll\u00a0Wait\u2014Here")
        self.assertEqual(norm_loose(nfd), "мой путь - i'll wait-here")

    def test_norm_compact_removes_punctuation_keeps_cyrillic(self) -> None:
        self.assertEqual(norm_compact("I Can't Change! (Ёж-1)"), "icantchangeёж1")

    def test_strip_trailing_duration_variants(self) -> None:
        self.assertEqual(strip_trailing_duration("Always You — 2:53"), ("Always You", "2:53"))
        self.assertEqual(strip_trailing_duration("Always You - 2:53"), ("Always You", "2:53"))
        self.assertEqual(strip_trailing_duration("Long Suite (12:04)"), ("Long Suite", "12:04"))
        self.assertEqual(strip_trailing_duration("Live Set — 1:02:03"), ("Live Set", "1:02:03"))
        self.assertEqual(strip_trailing_duration("Track 1999"), ("Track 1999", ""))

    def test_parse_disc_track_distinguishes_total_slash_from_disc(self) -> None:
        self.assertEqual(parse_disc_track("04"), (None, 4))
        self.assertEqual(parse_disc_track("4/12"), (None, 4))
        self.assertEqual(parse_disc_track("1-01"), (1, 1))
        self.assertEqual(parse_disc_track("2.03"), (2, 3))
        self.assertEqual(parse_disc_track("1-04/12"), (1, 4))
        self.assertEqual(parse_disc_track(""), (None, None))
        self.assertEqual(parse_disc_track("abc"), (None, None))

    def test_parse_track_no(self) -> None:
        self.assertEqual(parse_track_no(None), None)
        self.assertEqual(parse_track_no(7), 7)
        self.assertEqual(parse_track_no("04"), 4)
        self.assertEqual(parse_track_no("4/12"), 4)
        self.assertEqual(parse_track_no("A1"), None)

    def test_fmt_time(self) -> None:
        self.assertEqual(fmt_time(0), "0:00")
        self.assertEqual(fmt_time(59.6), "1:00")
        self.assertEqual(fmt_time(173), "2:53")
        self.assertEqual(fmt_time(3661), "1:01:01")
        self.assertEqual(fmt_time(-10), "0:00")


class ParserTests(unittest.TestCase):
    def test_python_assignments_side_a_and_b(self) -> None:
        text = '''
SIDE_A = [
    ("Album One (1995) [FLAC]", "04", "Always You"),
    ("05", "Track Five"),
]
SIDE_B = [
    ("Album Two", "Second Song"),
]
'''
        parsed = parse_single_block(text)
        self.assertTrue(parsed.was_split)
        self.assertEqual(len(parsed.side_a), 2)
        self.assertEqual(len(parsed.side_b), 1)

        a0, a1 = parsed.side_a
        self.assertEqual(a0.album_hint, "Album One (1995) [FLAC]")
        self.assertIsNone(a0.disc_hint)
        self.assertEqual(a0.track_hint, 4)
        self.assertEqual(a0.title_hint, "Always You")

        self.assertEqual(a1.album_hint, "")
        self.assertEqual(a1.track_hint, 5)
        self.assertEqual(a1.title_hint, "Track Five")

        b0 = parsed.side_b[0]
        self.assertEqual(b0.album_hint, "Album Two")
        self.assertIsNone(b0.track_hint)
        self.assertEqual(b0.title_hint, "Second Song")

    def test_python_assignments_ignores_non_constant_calls(self) -> None:
        text = '''
SIDE_A = [
    ("Album", "01", "Safe Track"),
    __import__("os").system("echo nope"),
]
'''
        parsed = parse_single_block(text)
        self.assertEqual(len(parsed.side_a), 1)
        self.assertEqual(parsed.side_a[0].title_hint, "Safe Track")

    def test_single_tuple_and_list_lines(self) -> None:
        text = '\n'.join([
            '("Artist - Album (2020)", "2.04", "Ночь и тишина"),',
            '["03", "I Can\'t Change"],',
            '("Album A", "Track B")',
        ])
        parsed = parse_single_block(text)
        self.assertFalse(parsed.was_split)
        self.assertEqual(len(parsed.side_a), 3)

        first = parsed.side_a[0]
        self.assertEqual(first.album_hint, "Artist - Album (2020)")
        self.assertEqual(first.disc_hint, 2)
        self.assertEqual(first.track_hint, 4)
        self.assertEqual(first.title_hint, "Ночь и тишина")

        second = parsed.side_a[1]
        self.assertIsNone(second.disc_hint)
        self.assertEqual(second.track_hint, 3)
        self.assertEqual(second.title_hint, "I Can't Change")

        third = parsed.side_a[2]
        self.assertEqual(third.album_hint, "Album A")
        self.assertEqual(third.title_hint, "Track B")

    def test_markdown_table_with_russian_headers(self) -> None:
        text = """
| # | Название | Альбом | № в альбоме | Длительность |
| --- | :--- | :--- | :---: | ---: |
| 1 | Always You | Sophie Zelmani (1995) | 04 | 2:53 |
| 2 | I Can't Change | A Decade Of Dreams (2005) | 1-02 | 3:44 |
"""
        parsed = parse_single_block(text)
        self.assertEqual(len(parsed.side_a), 2)

        r0, r1 = parsed.side_a
        self.assertEqual(r0.title_hint, "Always You")
        self.assertEqual(r0.album_hint, "Sophie Zelmani (1995)")
        self.assertEqual(r0.track_hint, 4)

        self.assertEqual(r1.title_hint, "I Can't Change")
        self.assertEqual(r1.album_hint, "A Decade Of Dreams (2005)")
        self.assertEqual(r1.disc_hint, 1)
        self.assertEqual(r1.track_hint, 2)

    def test_markdown_table_with_english_headers_and_slash_track_total(self) -> None:
        text = """
| Artist | Title | Album | Track No | Duration |
| --- | --- | --- | --- | --- |
| Erik Truffaz | Bending New Corners | Bending New Corners (1999) | 4/12 | 5:10 |
"""
        parsed = parse_single_block(text)
        self.assertEqual(len(parsed.side_a), 1)
        entry = parsed.side_a[0]
        self.assertEqual(entry.artist_hint, "Erik Truffaz")
        self.assertEqual(entry.title_hint, "Bending New Corners")
        self.assertEqual(entry.album_hint, "Bending New Corners (1999)")
        self.assertIsNone(entry.disc_hint)
        self.assertEqual(entry.track_hint, 4)

    def test_markdown_rows_without_headers_and_column_reset_after_blank_line(self) -> None:
        text = """
| Album | Title |
| --- | --- |
| First Album | Opening |

| Album X | 03 | Song Three |
| 07 | Song Seven | 4:02 |
| 1 | Always You | Sophie Zelmani (1995) | 04 | 2:53 |
"""
        parsed = parse_single_block(text)
        self.assertEqual(len(parsed.side_a), 4)
        self.assertEqual((parsed.side_a[0].album_hint, parsed.side_a[0].title_hint), ("First Album", "Opening"))
        self.assertEqual((parsed.side_a[1].album_hint, parsed.side_a[1].track_hint, parsed.side_a[1].title_hint), ("Album X", 3, "Song Three"))
        self.assertEqual((parsed.side_a[2].track_hint, parsed.side_a[2].title_hint), (7, "Song Seven"))
        self.assertEqual((parsed.side_a[3].album_hint, parsed.side_a[3].track_hint, parsed.side_a[3].title_hint), ("Sophie Zelmani (1995)", 4, "Always You"))

    def test_jcard_russian_side_split_and_ignored_metadata(self) -> None:
        text = """
[SPINE]
SOPHIE ZELMANI — 1995–2005  C-90
[FRONT]
Source: Lossless / FLAC
Chain:  Pioneer N-50A -> Sony TC-K970ES
Tape:   Maxell XLII
NR:     Dolby B
Date:   2026-12-22
# Подборка
// комментарий
```
## Сторона А
01. Always You                  2:53
1-02. Quiet Rain — 4:15

=== Сторона В ===
01. Dreams (1999) (3:40)
2000 Years — 5:10
```
"""
        parsed = parse_single_block(text)
        self.assertTrue(parsed.was_split)
        self.assertEqual(len(parsed.side_a), 2)
        self.assertEqual(len(parsed.side_b), 2)

        self.assertEqual((parsed.side_a[0].track_hint, parsed.side_a[0].title_hint), (1, "Always You"))
        self.assertEqual((parsed.side_a[1].disc_hint, parsed.side_a[1].track_hint, parsed.side_a[1].title_hint), (1, 2, "Quiet Rain"))

        self.assertEqual((parsed.side_b[0].track_hint, parsed.side_b[0].title_hint), (1, "Dreams (1999)"))
        self.assertIsNone(parsed.side_b[1].track_hint)
        self.assertEqual(parsed.side_b[1].title_hint, "2000 Years")

    def test_tsv_lines(self) -> None:
        text = "\n".join([
            "Album T\t02\tSong Two",
            "1-05\tSong Five",
            "Some Artist\tSong Six 3:21",
        ])
        parsed = parse_single_block(text)
        self.assertEqual(len(parsed.side_a), 3)
        self.assertEqual((parsed.side_a[0].album_hint, parsed.side_a[0].track_hint, parsed.side_a[0].title_hint), ("Album T", 2, "Song Two"))
        self.assertEqual((parsed.side_a[1].disc_hint, parsed.side_a[1].track_hint, parsed.side_a[1].title_hint), (1, 5, "Song Five"))
        self.assertEqual(parsed.side_a[2].title_hint, "Song Six")


if __name__ == "__main__":
    unittest.main()