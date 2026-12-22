# tests/test_matcher.py
"""Unit-тесты для алгоритма сопоставления треков (`backend/domain/matcher.py`)."""

from __future__ import annotations

import unicodedata
import unittest
from dataclasses import FrozenInstanceError

from backend.domain import ParsedEntry, Track, index_tracks, match_entries, match_entry


def make_track(
    title: str,
    album: str = "Album One",
    *,
    artist: str = "Artist",
    year: str = "2000",
    folder: str | None = None,
    rel_dir: str | None = None,
    filename: str = "01 - Track.flac",
    disc: int | None = None,
    track: int | None = 1,
    duration_sec: float = 200.0,
) -> Track:
    """Короткая фабрика чистых доменных Track для тестов без SMB."""
    eff_folder = album if folder is None else folder
    eff_rel_dir = eff_folder if rel_dir is None else rel_dir
    rel_root = f"{eff_rel_dir}/{filename}" if eff_rel_dir else filename
    return Track(
        id=rel_root,
        rel_from_target=rel_root,
        rel_from_root=rel_root,
        folder=eff_folder,
        rel_dir=eff_rel_dir,
        filename=filename,
        disc=disc,
        disc_raw=str(disc) if disc is not None else "",
        track=track,
        track_raw=f"{track:02d}" if track is not None else "",
        title=title,
        artist=artist,
        album=album,
        year=year,
        duration_sec=duration_sec,
        duration="3:20",
        format="FLAC 16/44",
    )


class MatcherTests(unittest.TestCase):
    def test_exact_match_returns_clean_frozen_track(self) -> None:
        t = make_track(
            "Always You",
            album="Sophie Zelmani",
            artist="Sophie Zelmani",
            year="1995",
            folder="Sophie Zelmani - Sophie Zelmani (1995) [FLAC]",
            filename="04 - Always You.flac",
            track=4,
        )
        entry = ParsedEntry(
            raw='("Sophie Zelmani - Sophie Zelmani (1995) [FLAC]", "04", "Always You")',
            album_hint="Sophie Zelmani - Sophie Zelmani (1995) [FLAC]",
            track_hint=4,
            title_hint="Always You",
        )
        result = match_entries([entry], [t], side_prefix="A")[0]
        self.assertEqual(result.row_id, "A-1")
        self.assertEqual(result.status, "exact")
        self.assertEqual(result.track, t)
        self.assertEqual(result.score, 130.0)
        self.assertFalse(any(k.startswith("_") for k in vars(result.track)))
        with self.assertRaises(FrozenInstanceError):
            result.track.title = "Mutated"  # type: ignore[misc]

    def test_parenthetical_edition_selection(self) -> None:
        regular = make_track("Concierto", album="Originals", year="1998", filename="01 - Concierto.flac")
        special = make_track(
            "Concierto (Aranjuez Version)",
            album="Sessions",
            year="2005",
            filename="02 - Concierto (Aranjuez Version).flac",
        )
        entry = ParsedEntry(raw="Concierto (Aranjuez Version)", title_hint="Concierto (Aranjuez Version)")
        result = match_entries([entry], [regular, special])[0]
        self.assertEqual(result.status, "exact")
        self.assertEqual(result.track, special)

    def test_ambiguous_when_same_title_exists_on_two_albums_without_hint(self) -> None:
        old = make_track("Teardrop", album="Mezzanine", year="1998", filename="03 - Teardrop.flac")
        new = make_track("Teardrop", album="Collected", year="2010", filename="05 - Teardrop.flac")
        entry = ParsedEntry(raw="Teardrop", title_hint="Teardrop")
        result = match_entries([entry], [new, old])[0]
        self.assertEqual(result.status, "ambiguous")
        self.assertEqual(result.track, old)  # при равном скоре первым идёт более ранний год
        self.assertEqual(len(result.alternatives), 2)

    def test_disambiguates_same_title_by_album_and_year(self) -> None:
        e1998 = make_track("Blue", album="Echoes", year="1998", folder="Artist - Echoes (1998)", filename="01 - Blue.flac")
        e2005 = make_track("Blue", album="Echoes", year="2005", folder="Artist - Echoes (2005)", filename="01 - Blue.flac")
        entry = ParsedEntry(raw="Echoes (2005) Blue", album_hint="Echoes (2005)", title_hint="Blue")
        result = match_entries([entry], [e1998, e2005])[0]
        self.assertEqual(result.status, "exact")
        self.assertEqual(result.track, e2005)

    def test_matches_by_album_and_track_no_even_with_mismatched_title(self) -> None:
        t = make_track(
            "Real Name",
            album="Night Drive",
            year="2001",
            folder="Artist - Night Drive (2001)",
            filename="04 - Real Name.flac",
            track=4,
        )
        entry = ParsedEntry(
            raw='("Artist - Night Drive (2001)", "04", "Completely Different")',
            album_hint="Artist - Night Drive (2001)",
            track_hint=4,
            title_hint="Completely Different",
        )
        result = match_entries([entry], [t])[0]
        self.assertEqual(result.status, "exact")
        self.assertEqual(result.track, t)

    def test_apostrophe_punctuation_artist_prefix_and_nfd_cyrillic(self) -> None:
        eng = make_track("I Can't Change", album="Dreams", filename="02.flac", track=2)
        rus = make_track(unicodedata.normalize("NFC", "Мой путь"), album="Альбом", filename="03.flac", track=3)
        indexed = index_tracks([eng, rus])

        r_apos = match_entry(ParsedEntry(raw="I Cant Change", title_hint="I Cant Change"), indexed, "A-1")
        self.assertEqual(r_apos.status, "exact")
        self.assertEqual(r_apos.track, eng)

        r_pref = match_entry(
            ParsedEntry(raw="Sophie Zelmani - I Can't Change", title_hint="Sophie Zelmani - I Can't Change"),
            indexed,
            "A-2",
        )
        self.assertEqual(r_pref.status, "exact")
        self.assertEqual(r_pref.track, eng)

        nfd_query = unicodedata.normalize("NFD", "Мой путь")
        r_cyr = match_entry(ParsedEntry(raw=nfd_query, title_hint=nfd_query), indexed, "A-3")
        self.assertEqual(r_cyr.status, "exact")
        self.assertEqual(r_cyr.track, rus)

    def test_empty_folder_does_not_get_false_album_bonus(self) -> None:
        empty_folder_track = make_track("Song", album="Other", folder="", rel_dir="", filename="01.flac")
        target = make_track("Song", album="Target Album", folder="Target Album", filename="02.flac")
        entry = ParsedEntry(raw="Target Album / Song", album_hint="Target Album", title_hint="Song")
        result = match_entries([entry], [empty_folder_track, target])[0]
        self.assertEqual(result.status, "exact")
        self.assertEqual(result.track, target)

    def test_disc_hint_breaks_tie_in_multi_disc_album(self) -> None:
        d1 = make_track("Intro", album="Boxset", disc=1, track=2, filename="D1-02.flac")
        d2 = make_track("Intro", album="Boxset", disc=2, track=2, filename="D2-02.flac")
        entry = ParsedEntry(raw="2-02 Intro", disc_hint=2, track_hint=2, title_hint="Intro")
        result = match_entries([entry], [d1, d2])[0]
        self.assertEqual(result.status, "exact")
        self.assertEqual(result.track, d2)

    def test_stem_fallback_and_not_found(self) -> None:
        t = make_track("Untitled", album="Demo", filename="04 - Hidden Gem.flac", track=4)
        found = match_entries([ParsedEntry(raw="Hidden Gem", title_hint="Hidden Gem")], [t], side_prefix="B")[0]
        self.assertEqual(found.row_id, "B-1")
        self.assertEqual(found.status, "ambiguous")  # score=38.0 (< 48.0)
        self.assertEqual(found.track, t)

        missing = match_entries([ParsedEntry(raw="No Such Track", title_hint="No Such Track")], [t])[0]
        self.assertEqual(missing.status, "not_found")
        self.assertIsNone(missing.track)
        self.assertEqual(missing.score, 0.0)

    def test_alternatives_capped_at_eight(self) -> None:
        tracks = [
            make_track("Echo", album=f"Album {i}", year=str(2000 + i), filename=f"{i:02d}.flac")
            for i in range(10)
        ]
        result = match_entries([ParsedEntry(raw="Echo", title_hint="Echo")], tracks)[0]
        self.assertEqual(result.status, "ambiguous")
        self.assertEqual(len(result.alternatives), 8)


if __name__ == "__main__":
    unittest.main()