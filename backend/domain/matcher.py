"""
Алгоритм сопоставления распознанных строк (`ParsedEntry`) с реальными треками (`Track`).

КАКОЕ АРХИТЕКТУРНОЕ УЛУЧШЕНИЕ ЗДЕСЬ СДЕЛАНО:
  Раньше при сканировании папки в каждый словарь трека дописывались временные ключи
  `_n_title`, `_c_title`, `_n_folder`, чтобы матчер не пересчитывал нормализацию по 100 раз.
  Потом их приходилось вручную вычищать костылём `public_track()`.

  Теперь:
  - Снаружи всегда живёт чистый и неизменяемый `Track`.
  - Нормализованные строки живут только внутри приватной обёртки `IndexedTrack`,
    созданной специально для поиска.
  - В `MatchResult` наружу снова возвращается чистый `Track` — никаких костылей!
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from .models import MatchResult, MatchStatus, ParsedEntry, Track
from .text_norm import norm_compact, norm_loose


@dataclass(frozen=True)
class IndexedTrack:
    """
    Внутренний индекс для быстрого скоринга одного трека.
    Мы один раз приводим строки к нормализованному виду и дальше сравниваем без лишней работы.
    """

    track: Track
    norm_title: str
    compact_title: str
    norm_album: str
    compact_album: str
    norm_folder: str
    compact_folder: str
    norm_rel_dir: str
    norm_stem: str
    norm_artist: str


def index_track(track: Track) -> IndexedTrack:
    """Оборачивает чистый `Track` в поисковый индекс `IndexedTrack`."""
    # PurePosixPath считает .stem чисто в памяти — без единого обращения к диску.
    stem = PurePosixPath(track.filename).stem
    return IndexedTrack(
        track=track,
        norm_title=norm_loose(track.title),
        compact_title=norm_compact(track.title),
        norm_album=norm_loose(track.album),
        compact_album=norm_compact(track.album),
        norm_folder=norm_loose(track.folder),
        compact_folder=norm_compact(track.folder),
        norm_rel_dir=norm_loose(track.rel_dir),
        norm_stem=norm_loose(stem),
        norm_artist=norm_loose(track.artist),
    )


def index_tracks(tracks: Sequence[Track]) -> tuple[IndexedTrack, ...]:
    """Строит индекс сразу для списка треков."""
    return tuple(index_track(t) for t in tracks)


def _album_match_score(entry: ParsedEntry, item: IndexedTrack) -> float:
    """Оценивает совпадение по альбому, папке и году выпуска."""
    hint = norm_loose(entry.album_hint)
    if not hint:
        return 0.0

    if item.norm_folder and hint == item.norm_folder:
        return 50.0
    if item.norm_rel_dir and hint == item.norm_rel_dir:
        return 50.0

    year_m = re.search(r"\b(19\d{2}|20\d{2})\b", hint)
    score = 0.0

    # Защита от пустого norm_folder: иначе `"" in hint` всегда было бы True.
    # Не делаем ранний return, чтобы год из подсказки дал бонус и отделил нужное издание.
    if item.norm_folder and (hint in item.norm_folder or item.norm_folder in hint):
        score = 40.0
    else:
        hint_no_year = norm_compact(re.sub(r"\(\s*(?:19\d{2}|20\d{2})\s*\)", "", hint))
        if hint_no_year and (
            (item.compact_album and hint_no_year == item.compact_album)
            or (item.compact_folder and hint_no_year in item.compact_folder)
        ):
            score += 34.0
        elif hint_no_year and item.compact_album and (
            hint_no_year in item.compact_album or item.compact_album in hint_no_year
        ):
            score += 22.0

    if year_m and item.track.year and year_m.group(1) == item.track.year:
        score += 12.0
    elif year_m and year_m.group(1) in item.track.folder:
        score += 10.0

    if score == 0.0:
        hint_words = set(re.findall(r"[a-zа-яё0-9]{3,}", hint))
        folder_words = set(
            re.findall(
                r"[a-zа-яё0-9]{3,}",
                f"{item.norm_folder} {item.norm_album} {item.track.year}",
            )
        )
        if hint_words and folder_words:
            overlap = len(hint_words & folder_words) / len(hint_words)
            if overlap >= 0.5:
                score += 24.0 * overlap

    return min(50.0, score)
def _title_match_score(entry: ParsedEntry, item: IndexedTrack) -> float:
    """Оценивает совпадение по названию трека и имени файла."""
    hint = norm_loose(entry.title_hint)
    if not hint:
        return 0.0

    if hint == item.norm_title:
        return 60.0

    hc = norm_compact(hint)
    if hc and item.compact_title and hc == item.compact_title:
        return 56.0

    # Случай, когда пользователь вставил строку формата "Исполнитель - Название".
    if " - " in hint:
        part_after = hint.split(" - ", 1)[1].strip()
        if part_after == item.norm_title or (
            item.compact_title and norm_compact(part_after) == item.compact_title
        ):
            return 54.0

    if hc and item.compact_title and (hc in item.compact_title or item.compact_title in hc):
        ratio = min(len(hc), len(item.compact_title)) / max(len(hc), len(item.compact_title))
        return 30.0 + 18.0 * ratio

    if hint in item.norm_stem:
        return 38.0

    hint_words = set(re.findall(r"[a-zа-яё0-9]{2,}", hint))
    title_words = set(re.findall(r"[a-zа-яё0-9]{2,}", item.norm_title))
    if hint_words and title_words:
        overlap = len(hint_words & title_words) / len(hint_words)
        if overlap >= 0.6:
            return 28.0 * overlap

    return 0.0


def match_entry(
    entry: ParsedEntry,
    indexed_tracks: Sequence[IndexedTrack],
    row_id: str,
) -> MatchResult:
    """Подбирает лучший трек и до 8 альтернатив для одной распознанной строки."""
    scored: list[tuple[float, Track]] = []
    has_album_hint = bool(entry.album_hint)
    has_title_hint = bool(entry.title_hint)
    want_disc = entry.disc_hint
    want_track = entry.track_hint

    for item in indexed_tracks:
        tr = item.track
        a_score = _album_match_score(entry, item)
        t_score = _title_match_score(entry, item)

        tr_score = 0.0
        if want_track is not None and tr.track == want_track:
            tr_score += 20.0 if has_album_hint else 6.0
        if want_disc is not None and tr.disc == want_disc:
            tr_score += 8.0

        total = a_score + t_score + tr_score

        # Если название указано, но вообще не совпало, принимаем кандидат только когда
        # почти точно совпали и альбом, и номер трека.
        if has_title_hint and t_score == 0.0 and not (
            has_album_hint and a_score >= 30.0 and tr_score >= 20.0
        ):
            continue
        if total < 25.0:
            continue

        scored.append((total, tr))

    scored.sort(
        key=lambda pair: (-pair[0], pair[1].year or "9999", pair[1].rel_from_root.lower())
    )
    alternatives = tuple(tr for _, tr in scored[:8])

    status: MatchStatus
    if not scored:
        status = "not_found"
        best_track = None
        best_score = 0.0
    else:
        best_score, best_track = scored[0]
        if len(scored) == 1:
            status = "exact" if best_score >= 48.0 else "ambiguous"
        else:
            second_score = scored[1][0]
            if best_score >= 52.0 and (best_score - second_score) >= 8.0:
                status = "exact"
            else:
                status = "ambiguous"

    return MatchResult(
        row_id=row_id,
        raw=entry.raw,
        album_hint=entry.album_hint,
        disc_hint=want_disc,
        track_hint=want_track,
        title_hint=entry.title_hint,
        status=status,
        track=best_track,
        alternatives=alternatives,
        score=round(best_score, 1),
    )


def match_entries(
    entries: Sequence[ParsedEntry],
    tracks: Sequence[Track],
    side_prefix: str = "A",
) -> tuple[MatchResult, ...]:
    """
    Удобный вход для Use Case и тестов: строит индекс один раз
    и сопоставляет все строки стороны.
    """
    indexed = index_tracks(tracks)
    return tuple(
        match_entry(entry, indexed, f"{side_prefix}-{idx}")
        for idx, entry in enumerate(entries, start=1)
    )