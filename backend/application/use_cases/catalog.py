# backend/application/use_cases/catalog.py
"""Сценарии работы с локальным индексом коллекции music_catalog.db (FTS5)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import PurePosixPath

from backend.application.ports import (
    AudioScannerPort,
    CatalogRepositoryPort,
    CatalogResolveResult,
    CatalogResolveRow,
    CatalogResolveSide,
    LocatedTrackResult,
    MusicRootPort,
    ReleaseDirLocatorPort,
)
from backend.domain.errors import NotFoundError
from backend.domain.m3u_rules import estimate_total_duration
from backend.domain.matcher import match_entries
from backend.domain.models import CatalogStatus, CatalogTrack, ParsedEntry
from backend.domain.parser import parse_single_block
from backend.domain.text_norm import (
    fmt_time,
    norm_compact,
    norm_loose,
    parse_disc_track,
    parse_track_no,
)


class GetCatalogStatus:
    """Возвращает статус подключения и сводную статистику базы music_catalog.db."""

    def __init__(self, catalog: CatalogRepositoryPort) -> None:
        self._catalog = catalog

    def execute(self) -> CatalogStatus:
        return self._catalog.get_status()


class SearchCatalog:
    """Выполняет полнотекстовый поиск треков по базе music_catalog.db."""

    def __init__(self, catalog: CatalogRepositoryPort) -> None:
        self._catalog = catalog

    def execute(
        self,
        query: str,
        *,
        category: str = "",
        hires_only: bool = False,
        limit: int = 50,
    ) -> tuple[CatalogTrack, ...]:
        clean_query = (query or "").strip()
        if not clean_query:
            return ()
        clamped_limit = max(1, min(limit, 200))
        return self._catalog.search(
            clean_query,
            category=category,
            hires_only=hires_only,
            limit=clamped_limit,
        )


def _candidate_score(entry: ParsedEntry, cand: CatalogTrack) -> float:
    """
    Ранжирует кандидатов из каталога БД, чтобы заглавный трек альбома
    (например, 'Bending New Corners' на одноимённом альбоме) всегда
    побеждал другие треки этого же релиза, попавшие в выборку по имени альбома.
    """
    score = 0.0
    title_q = norm_loose(entry.title_hint or entry.raw)
    title_qc = norm_compact(title_q)
    cand_title = norm_loose(cand.title)
    cand_title_c = norm_compact(cand.title)

    if title_q:
        title_score = 0.0
        if cand_title == title_q:
            title_score = 100.0
        elif title_qc and cand_title_c == title_qc:
            title_score = 90.0
        else:
            if " - " in title_q:
                after_dash = title_q.split(" - ", 1)[1].strip()
                if after_dash and (
                    cand_title == after_dash
                    or (cand_title_c and norm_compact(after_dash) == cand_title_c)
                ):
                    title_score = 85.0
            if title_score == 0.0 and title_qc and cand_title_c and (
                title_qc in cand_title_c or cand_title_c in title_qc
            ):
                title_score = 50.0
        score += title_score

    artist_q = norm_loose(entry.artist_hint)
    if artist_q:
        cand_artist = norm_loose(cand.artist)
        if cand_artist == artist_q:
            score += 25.0
        elif cand_artist and (artist_q in cand_artist or cand_artist in artist_q):
            score += 15.0

    album_q = norm_loose(entry.album_hint)
    if album_q:
        cand_album = norm_loose(cand.album)
        cand_folder = norm_loose(cand.folder)
        if cand_album == album_q or cand_folder == album_q:
            score += 25.0
        elif (cand_album and (album_q in cand_album or cand_album in album_q)) or (
            cand_folder and (album_q in cand_folder or cand_folder in album_q)
        ):
            score += 15.0

    d_no, t_no = parse_disc_track(cand.track_num)
    if d_no is None and cand.disc:
        d_no = parse_track_no(cand.disc)
    if entry.track_hint is not None and t_no == entry.track_hint:
        score += 20.0
    if entry.disc_hint is not None and d_no == entry.disc_hint:
        score += 10.0

    return score


class ResolveTracklist:
    """
    Сопоставляет вставленный треклист с music_catalog.db без обращения к SMB.
    Удобно для мгновенной прикидки хронометража кассеты C-90.
    """

    def __init__(self, catalog: CatalogRepositoryPort) -> None:
        self._catalog = catalog

    def _resolve_side(
        self,
        entries: Sequence[ParsedEntry],
        side_label: str,
        *,
        category: str,
        hires_only: bool,
        gap_sec: float,
    ) -> CatalogResolveSide:
        rows: list[CatalogResolveRow] = []
        matched_durations: list[float] = []

        for idx, entry in enumerate(entries, start=1):
            hint_parts = (entry.artist_hint, entry.title_hint, entry.album_hint)
            q_str = " ".join(p for p in hint_parts if p).strip() or entry.raw
            raw_candidates = self._catalog.search(
                q_str,
                category=category,
                hires_only=hires_only,
                limit=25,
            )
            candidates = tuple(
                sorted(
                    raw_candidates,
                    key=lambda cand: -_candidate_score(entry, cand),
                )
            )
            best = candidates[0] if candidates else None
            if best is not None:
                matched_durations.append(float(best.duration_sec or 0.0))

            rows.append(
                CatalogResolveRow(
                    row_id=f"{side_label}-{idx}",
                    raw=entry.raw,
                    status="found" if best is not None else "not_found",
                    track=best,
                    alternatives=candidates[1:5],
                )
            )

        pure_sec, with_gaps_sec = estimate_total_duration(
            matched_durations, gap_sec=gap_sec
        )
        return CatalogResolveSide(
            items=tuple(rows),
            found_count=len(matched_durations),
            total_count=len(rows),
            pure_sec=pure_sec,
            pure_duration=fmt_time(pure_sec),
            with_gaps_sec=with_gaps_sec,
            with_gaps_duration=fmt_time(with_gaps_sec),
        )

    def execute(
        self,
        text: str,
        *,
        category: str = "",
        hires_only: bool = False,
        gap_sec: float = 2.0,
    ) -> CatalogResolveResult:
        parsed = parse_single_block(text)
        side_a = self._resolve_side(
            parsed.side_a,
            "A",
            category=category,
            hires_only=hires_only,
            gap_sec=gap_sec,
        )
        side_b = self._resolve_side(
            parsed.side_b,
            "B",
            category=category,
            hires_only=hires_only,
            gap_sec=gap_sec,
        )
        return CatalogResolveResult(
            detected_split=parsed.was_split and bool(parsed.side_b),
            side_a=side_a,
            side_b=side_b,
            total_input_lines=len(parsed.side_a) + len(parsed.side_b),
        )


class LocateCatalogTrack:
    """
    Находит реальный аудиофайл на диске для записи из music_catalog.db,
    чтобы кнопку «+ A / + B» можно было сразу использовать для сборки .m3u.
    """

    def __init__(
        self,
        roots: MusicRootPort,
        locator: ReleaseDirLocatorPort,
        scanner: AudioScannerPort,
    ) -> None:
        self._roots = roots
        self._locator = locator
        self._scanner = scanner

    def execute(
        self,
        raw_root: str,
        *,
        rel_path: str = "",
        folder: str = "",
        artist: str = "",
        album: str = "",
        title: str = "",
        track_num: str = "",
        disc: str = "",
        file_rel_path: str | None = None,
    ) -> LocatedTrackResult:
        root_path = self._roots.resolve_root(raw_root)

        # Задел по ADR-001: если в БД уже записан точный file_rel_path,
        # берём его родительскую папку как подсказку без обхода сети.
        eff_rel_path = (rel_path or "").strip().strip("/")
        if not eff_rel_path and file_rel_path:
            parent = PurePosixPath(file_rel_path.replace("\\", "/").strip("/")).parent
            if str(parent) not in ("", "."):
                eff_rel_path = str(parent)

        candidate_rel = self._locator.find_release_dir(
            root_path,
            rel_path=eff_rel_path,
            folder=folder,
        )
        if not candidate_rel:
            raise NotFoundError(
                f"Папка релиза не найдена на диске: {eff_rel_path or folder}"
            )

        target = self._roots.resolve_subdir(root_path, candidate_rel)
        scanned = self._scanner.scan_directory(root_path, target, force=False)

        d_no, t_no = parse_disc_track(track_num)
        if d_no is None and disc:
            d_no = parse_track_no(disc)

        entry = ParsedEntry(
            raw=f"{artist} — {title}".strip(" —"),
            album_hint=(folder or album).strip(),
            disc_hint=d_no,
            track_hint=t_no,
            title_hint=title.strip(),
            artist_hint=artist.strip(),
        )
        matched = match_entries([entry], scanned.tracks, side_prefix="cat")[0]
        if matched.track is None:
            raise NotFoundError(
                f"Трек «{title}» не найден в папке «{candidate_rel}»."
            )

        return LocatedTrackResult(rel=candidate_rel, track=matched.track)