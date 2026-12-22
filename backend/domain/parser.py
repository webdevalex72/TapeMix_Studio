"""
Парсер вставленных пользователем списков треков.

Умеет разбирать в единый формат `ParsedEntry`:
  1. Python-присваивания `SIDE_A = [...]`, `SIDE_B = [...]` (через безопасный `ast.parse`).
  2. Отдельные Python-кортежи `("Album", "04", "Title")`, (через безопасный `ast.literal_eval`).
  3. Markdown-таблицы (с автоопределением колонок по заголовку).
  4. Строки с табуляцией (копипаст из таблиц / Excel).
  5. Пронумерованные строки и J-card (`01. Always You  2:53`).
  6. Простые названия по одному на строку.

ПОЧЕМУ ЭТО ОТДЕЛЬНЫЙ МОДУЛЬ В domain/:
  Это одна из самых сложных частей приложения (много веток и регулярных выражений).
  Вынеся её в чистый модуль без FastAPI и SMB, мы на Шаге 2 сможем покрыть её
  десятками мгновенных unit-тестов (выполняются за миллисекунды).
"""

from __future__ import annotations

import ast
import re

from .models import ParsedEntry, ParsedTracklist
from .text_norm import norm_loose, parse_disc_track, strip_trailing_duration

# Строки-метаданные из шапки J-card или комментариев, которые не являются треками.
_IGNORED_PREFIXES = (
    "[SPINE]",
    "[FRONT]",
    "Source:",
    "Chain:",
    "Tape:",
    "NR:",
    "Date:",
)

_HEADER_KEYWORDS = (
    "трек",
    "название",
    "альбом",
    "длительность",
    "исполнитель",
    "title",
    "album",
    "duration",
    "track",
    "artist",
)


def _make_entry(
    raw: str,
    album_hint: str = "",
    disc_hint: int | None = None,
    track_hint: int | None = None,
    title_hint: str = "",
    artist_hint: str = "",
) -> ParsedEntry:
    """Короткая фабрика: подчищает пробелы и собирает неизменяемый ParsedEntry."""
    return ParsedEntry(
        raw=raw.strip(),
        album_hint=album_hint.strip(),
        disc_hint=disc_hint,
        track_hint=track_hint,
        title_hint=title_hint.strip(),
        artist_hint=artist_hint.strip(),
    )


def _try_parse_python_assignments(
    text: str,
) -> tuple[list[ParsedEntry], list[ParsedEntry]] | None:
    """
    Если вставлен фрагмент кода вида `SIDE_A = [...]` / `SIDE_B = [...]`,
    безопасно разбирает его через AST (код пользователя НЕ выполняется!).
    """
    if not re.search(r"\bSIDE_[AB]\s*=", text):
        return None
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None

    sides: dict[str, list[ParsedEntry]] = {"SIDE_A": [], "SIDE_B": []}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name) or target.id not in sides:
            continue
        if not isinstance(node.value, (ast.List, ast.Tuple)):
            continue

        for elt in node.value.elts:
            if not isinstance(elt, (ast.List, ast.Tuple)):
                continue
            vals = [
                str(item.value).strip()
                for item in elt.elts
                if isinstance(item, ast.Constant)
                and isinstance(item.value, (str, int, float))
            ]
            if len(vals) >= 3:
                d_no, t_no = parse_disc_track(vals[1])
                raw = f'("{vals[0]}", "{vals[1]}", "{vals[2]}")'
                sides[target.id].append(
                    _make_entry(
                        raw,
                        album_hint=vals[0],
                        disc_hint=d_no,
                        track_hint=t_no,
                        title_hint=vals[2],
                    )
                )
            elif len(vals) == 2:
                d_no, t_no = parse_disc_track(vals[0])
                raw = f'("{vals[0]}", "{vals[1]}")'
                if t_no is not None:
                    sides[target.id].append(
                        _make_entry(
                            raw, disc_hint=d_no, track_hint=t_no, title_hint=vals[1]
                        )
                    )
                else:
                    sides[target.id].append(
                        _make_entry(raw, album_hint=vals[0], title_hint=vals[1])
                    )

    if sides["SIDE_A"] or sides["SIDE_B"]:
        return sides["SIDE_A"], sides["SIDE_B"]
    return None


def _detect_side_marker(line: str) -> str | None:
    """Распознаёт заголовки сторон 'SIDE A', 'Сторона А', '## Side B' и т.п."""
    low = norm_loose(line)
    low_clean = re.sub(r"^[#*\-\s=]+", "", low)
    # В символьных классах специально стоят и латинские (a/b), и кириллические (а/в) буквы.
    if re.match(r"^(?:side|сторона)\s*[aа]\b", low_clean):
        return "A"
    if re.match(r"^(?:side|сторона)\s*[bв]\b", low_clean):
        return "B"
    return None


def _parse_tuple_line(line: str) -> ParsedEntry | None:
    """Разбирает одиночную строку-кортеж или список вроде ("Album", "04", "Title"),."""
    s = line.strip().rstrip(",")
    is_tuple_or_list = (s.startswith("(") and s.endswith(")")) or (
        s.startswith("[") and s.endswith("]")
    )
    if not is_tuple_or_list:
        return None
    try:
        val = ast.literal_eval(s)
    except (SyntaxError, ValueError):
        return None
    if not isinstance(val, (tuple, list)) or len(val) < 2:
        return None

    parts = [str(x).strip() for x in val]
    if len(parts) >= 3:
        d_no, t_no = parse_disc_track(parts[1])
        return _make_entry(
            line,
            album_hint=parts[0],
            disc_hint=d_no,
            track_hint=t_no,
            title_hint=parts[2],
        )

    d_no, t_no = parse_disc_track(parts[0])
    if t_no is not None:
        return _make_entry(line, disc_hint=d_no, track_hint=t_no, title_hint=parts[1])
    return _make_entry(line, album_hint=parts[0], title_hint=parts[1])


def _is_md_separator(cells: list[str]) -> bool:
    """Проверяет строку-разделитель Markdown-таблицы вроде `| --- | :---: |`."""
    return all(bool(re.match(r"^:?-{2,}:?$", c.strip())) for c in cells if c.strip())


def _is_md_header(cells: list[str]) -> bool:
    """Проверяет, похожа ли строка таблицы на шапку с названиями колонок."""
    joined = " ".join(norm_loose(c) for c in cells)
    hits = sum(1 for word in _HEADER_KEYWORDS if word in joined)
    return hits >= 2


def _extract_col_map(cells: list[str]) -> dict[str, int]:
    """Определяет индексы колонок (title, album, track, artist) по заголовку таблицы."""
    col_map: dict[str, int] = {}
    for idx, cell in enumerate(cells):
        low = norm_loose(cell)
        # Важно: номер трека проверяем ДО "альбом" и "трек", иначе "№ в альбоме"
        # или "номер трека" ошибочно попадут в ветки album / title.
        if any(k in low for k in ("№ в альбоме", "track no", "no.", "номер")):
            col_map["track"] = idx
        elif any(k in low for k in ("название", "трек", "title")):
            col_map.setdefault("title", idx)
        elif any(k in low for k in ("альбом", "релиз", "album")):
            col_map.setdefault("album", idx)
        elif any(k in low for k in ("исполнитель", "artist")):
            col_map.setdefault("artist", idx)
        elif low == "#" and "track" not in col_map:
            col_map["track"] = idx
    return col_map


def _parse_md_row(
    cells: list[str],
    col_map: dict[str, int] | None,
    raw_line: str,
) -> ParsedEntry | None:
    """Разбирает одну строку Markdown-таблицы с учётом известной карты колонок (или без неё)."""
    if not cells or _is_md_separator(cells):
        return None

    cleaned = [c.strip() for c in cells]
    if col_map:
        title = (
            cleaned[col_map["title"]]
            if "title" in col_map and col_map["title"] < len(cleaned)
            else ""
        )
        album = (
            cleaned[col_map["album"]]
            if "album" in col_map and col_map["album"] < len(cleaned)
            else ""
        )
        artist = (
            cleaned[col_map["artist"]]
            if "artist" in col_map and col_map["artist"] < len(cleaned)
            else ""
        )
        tr_raw = (
            cleaned[col_map["track"]]
            if "track" in col_map and col_map["track"] < len(cleaned)
            else ""
        )
        d_no, t_no = parse_disc_track(tr_raw)
        if title:
            return _make_entry(
                raw_line,
                album_hint=album,
                disc_hint=d_no,
                track_hint=t_no,
                title_hint=title,
                artist_hint=artist,
            )

    if len(cleaned) == 3:
        d_no, t_no = parse_disc_track(cleaned[1])
        if t_no is not None:
            return _make_entry(
                raw_line,
                album_hint=cleaned[0],
                disc_hint=d_no,
                track_hint=t_no,
                title_hint=cleaned[2],
            )
        d_no0, t_no0 = parse_disc_track(cleaned[0])
        if t_no0 is not None and re.match(r"^\d{1,2}:\d{2}$", cleaned[2]):
            return _make_entry(
                raw_line, disc_hint=d_no0, track_hint=t_no0, title_hint=cleaned[1]
            )
        return _make_entry(raw_line, album_hint=cleaned[0], title_hint=cleaned[2])

    non_time = [c for c in cleaned if c and not re.match(r"^\d{1,2}:\d{2}(?::\d{2})?$", c)]
    if not non_time:
        return None
    idx_start = 1 if len(non_time) >= 2 and re.match(r"^\d{1,2}$", non_time[0]) else 0
    rest = non_time[idx_start:]
    if not rest:
        return None

    title = rest[0]
    album = ""
    d_no, t_no = None, None
    for cell in rest[1:]:
        if re.match(r"^(?:\d+[-./])?\d{1,2}$", cell):
            d_no, t_no = parse_disc_track(cell)
        elif not album:
            album = cell
    return _make_entry(
        raw_line, album_hint=album, disc_hint=d_no, track_hint=t_no, title_hint=title
    )


def _parse_tsv_line(line: str) -> ParsedEntry | None:
    """Разбирает строку, разделённую символом табуляции."""
    cells = [c.strip() for c in line.split("\t") if c.strip()]
    if len(cells) >= 3:
        d_no, t_no = parse_disc_track(cells[1])
        if t_no is not None:
            return _make_entry(
                line,
                album_hint=cells[0],
                disc_hint=d_no,
                track_hint=t_no,
                title_hint=cells[2],
            )
        return _make_entry(line, album_hint=cells[0], title_hint=cells[1])
    if len(cells) == 2:
        d_no, t_no = parse_disc_track(cells[0])
        if t_no is not None:
            return _make_entry(line, disc_hint=d_no, track_hint=t_no, title_hint=cells[1])
        return _make_entry(line, title_hint=strip_trailing_duration(cells[1])[0])
    return None


def parse_single_block(text: str) -> ParsedTracklist:
    """
    Разбирает текстовый блок и при наличии маркеров SIDE A / SIDE B сам делит его.

    Возвращает `ParsedTracklist(side_a=..., side_b=..., was_split=...)`.
    """
    py_assign = _try_parse_python_assignments(text)
    if py_assign is not None:
        return ParsedTracklist(
            side_a=tuple(py_assign[0]),
            side_b=tuple(py_assign[1]),
            was_split=True,
        )

    side_a: list[ParsedEntry] = []
    side_b: list[ParsedEntry] = []
    current_side = "A"
    saw_side_b = False
    col_map: dict[str, int] | None = None
    in_jcard_header = False

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            col_map = None
            continue

        marker = _detect_side_marker(line)
        if marker:
            current_side = marker
            if marker == "B":
                saw_side_b = True
            col_map = None
            in_jcard_header = False
            continue

        if line.startswith(("[SPINE]", "[FRONT]")):
            in_jcard_header = True
            continue

        if in_jcard_header:
            continue

        if line.startswith(("```", "//", "# ")) or line.startswith(_IGNORED_PREFIXES):
            continue

        target = side_b if current_side == "B" else side_a

        tup = _parse_tuple_line(line)
        if tup is not None:
            target.append(tup)
            continue

        if "|" in line:
            cells = [c.strip() for c in line.strip("|").split("|")]
            if _is_md_separator(cells):
                continue
            if _is_md_header(cells):
                col_map = _extract_col_map(cells)
                continue
            row = _parse_md_row(cells, col_map, line)
            if row is not None:
                target.append(row)
            continue

        if "\t" in line:
            tsv_entry = _parse_tsv_line(line)
            if tsv_entry is not None:
                target.append(tsv_entry)
                continue

        cleaned, _ = strip_trailing_duration(line)
        m_num = re.match(r"^(?:(\d+)[-./])?(\d{1,2})[.)\s-]+(.+)$", cleaned)
        if m_num:
            d_no = int(m_num.group(1)) if m_num.group(1) else None
            t_no = int(m_num.group(2))
            rest, _ = strip_trailing_duration(m_num.group(3).strip())
            target.append(
                _make_entry(line, disc_hint=d_no, track_hint=t_no, title_hint=rest)
            )
        else:
            target.append(_make_entry(line, title_hint=cleaned))

    return ParsedTracklist(
        side_a=tuple(side_a),
        side_b=tuple(side_b),
        was_split=saw_side_b,
    )