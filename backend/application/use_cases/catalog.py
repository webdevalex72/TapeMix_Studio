# backend/application/use_cases/catalog.py
"""Сценарии работы с локальным индексом коллекции music_catalog.db (FTS5)."""

from __future__ import annotations

import re
import unicodedata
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
    SingleFileScannerPort,
)
from backend.domain.errors import NotFoundError, SecurityBoundaryError
from backend.domain.m3u_rules import estimate_total_duration
from backend.domain.matcher import match_entries
from backend.domain.models import CatalogStatus, CatalogTrack, ParsedEntry, Track
from backend.domain.parser import parse_single_block
from backend.domain.text_norm import (
    fmt_time,
    norm_compact,
    norm_loose,
    parse_disc_track,
    parse_track_no,
)

_WIN_DRIVE_RE = re.compile(r"^[a-zA-Z]:")


def _validate_file_rel_path(raw_path: str) -> str:
    """
    Синтаксически проверяет относительный путь `file_rel_path` без обращения к ФС,
    чтобы Use Case оставался полностью чистым и тестировался в памяти.
    """
    if "\x00" in raw_path:
        raise SecurityBoundaryError("Недопустимый нулевой байт в пути file_rel_path.")
    normalized = raw_path.replace("\\", "/").strip()
    if not normalized:
        return ""
    if _WIN_DRIVE_RE.match(normalized) or normalized.startswith("/"):
        raise SecurityBoundaryError(
            f"Ожидался относительный путь внутри корня Music: {raw_path}"
        )
    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise SecurityBoundaryError(
            f"Выход за пределы корня Music запрещён: {raw_path}"
        )
    return "/".join(parts)


def _norm_rel_key(rel_path: str) -> str:
    """Нормализует путь (включая macOS NFD -> NFC) для точного сравнения."""
    return unicodedata.normalize("NFC", rel_path.replace("\\", "/").strip("/"))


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


def _find_exact_track_by_rel(tracks: Sequence[Track], norm_file_rel: str) -> Track | None:
    target_key = _norm_rel_key(norm_file_rel)
    for track in tracks:
        if _norm_rel_key(track.rel_from_root) == target_key:
            return track
    return None


class LocateCatalogTrack:
    """
    Находит реальный аудиофайл на диске для записи из music_catalog.db,
    чтобы кнопку «+ A / + B» можно было сразу использовать для сборки .m3u.

    Порядок поиска (Шаг 7A / ADR-001 + SingleFileScannerPort):
      1. Если задан `file_rel_path`: валидируем путь и проверяем родительскую папку
         через `roots.resolve_subdir` (без обхода сети через `locator`).
      2. Если передан `single_scanner`: читаем строго один целевой файл без обхода
         соседних треков папки.
      3. Если `single_scanner` не задан или вернул `None` (переименование / NFD):
         сканируем родительскую папку, ищем точное совпадение (NFC/NFD) или матчим
         трек через `match_entries`.
      4. Если `file_rel_path` отсутствует или папка была перенесена (`NotFoundError`) —
         используем fallback через `locator.find_release_dir(rel_path, folder)`.
      Нарушения безопасности (`SecurityBoundaryError`) никогда не подавляются.
    """

    def __init__(
        self,
        roots: MusicRootPort,
        locator: ReleaseDirLocatorPort,
        scanner: AudioScannerPort,
        *,
        single_scanner: SingleFileScannerPort | None = None,
    ) -> None:
        self._roots = roots
        self._locator = locator
        self._scanner = scanner
        self._single_scanner = single_scanner

    def _build_entry(
        self,
        *,
        folder: str,
        artist: str,
        album: str,
        title: str,
        track_num: str,
        disc: str,
    ) -> ParsedEntry:
        d_no, t_no = parse_disc_track(track_num)
        if d_no is None and disc:
            d_no = parse_track_no(disc)
        return ParsedEntry(
            raw=f"{artist} — {title}".strip(" —"),
            album_hint=(folder or album).strip(),
            disc_hint=d_no,
            track_hint=t_no,
            title_hint=title.strip(),
            artist_hint=artist.strip(),
        )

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
        entry = self._build_entry(
            folder=folder,
            artist=artist,
            album=album,
            title=title,
            track_num=track_num,
            disc=disc,
        )

        tried_dir_key: str | None = None
        if file_rel_path is not None and file_rel_path.strip():
            norm_file_rel = _validate_file_rel_path(file_rel_path)
            parent_obj = PurePosixPath(norm_file_rel).parent
            direct_dir_rel = "" if str(parent_obj) in ("", ".") else str(parent_obj)
            tried_dir_key = _norm_rel_key(direct_dir_rel)

            try:
                target = self._roots.resolve_subdir(root_path, direct_dir_rel)
            except NotFoundError:
                target = None

            if target is not None:
                if self._single_scanner is not None:
                    filename = PurePosixPath(norm_file_rel).name
                    exact_single = self._single_scanner.scan_file(root_path, target / filename)
                    if exact_single is not None:
                        return LocatedTrackResult(rel=direct_dir_rel, track=exact_single)

                scanned = self._scanner.scan_directory(root_path, target, force=False)
                exact = _find_exact_track_by_rel(scanned.tracks, norm_file_rel)
                if exact is not None:
                    return LocatedTrackResult(rel=direct_dir_rel, track=exact)

                # Если файл внутри той же папки переименовали — пробуем сматчить по тегам.
                matched_in_dir = match_entries([entry], scanned.tracks, side_prefix="cat")[0]
                if matched_in_dir.track is not None:
                    return LocatedTrackResult(rel=direct_dir_rel, track=matched_in_dir.track)

        # Fallback для старой БД (file_rel_path=None) или после переноса папки релиза.
        eff_rel_path = (rel_path or "").strip().strip("/")
        candidate_rel = self._locator.find_release_dir(
            root_path,
            rel_path=eff_rel_path,
            folder=folder,
        )
        if not candidate_rel:
            raise NotFoundError(
                f"Папка релиза не найдена на диске: {eff_rel_path or folder or file_rel_path}"
            )

        if tried_dir_key is not None and _norm_rel_key(candidate_rel) == tried_dir_key:
            raise NotFoundError(
                f"Трек «{title}» не найден в папке «{candidate_rel}»."
            )

        target = self._roots.resolve_subdir(root_path, candidate_rel)
        scanned = self._scanner.scan_directory(root_path, target, force=False)
        matched = match_entries([entry], scanned.tracks, side_prefix="cat")[0]
        if matched.track is None:
            raise NotFoundError(
                f"Трек «{title}» не найден в папке «{candidate_rel}»."
            )

        return LocatedTrackResult(rel=candidate_rel, track=matched.track)