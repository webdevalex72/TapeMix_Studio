"""
app_2.py — локальное веб-приложение для сборки, экспорта и удаления .m3u-плейлистов
на базе clean_playlists.py, export_tracklist.py и make_m3u.py.

Запуск:
  pip install fastapi uvicorn mutagen
  python3 app_2.py
После запуска откройте http://127.0.0.1:8000
(при замене основного файла переименуйте в app.py).
"""

from __future__ import annotations

import argparse
import ast
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import clean_playlists as cp
import export_tracklist as et
import make_m3u as mm

STATIC_DIR = BASE_DIR / "static"
INDEX_HTML = STATIC_DIR / "index.html"

app = FastAPI(title="TapeMix Studio (.m3u)", docs_url="/docs", redoc_url=None)

# Кэш индексации папок: resolved_target_dir -> payload
_SCAN_CACHE: dict[str, dict[str, Any]] = {}


# ---------------------------------------------------------------------------
# Утилиты путей и нормализации
# ---------------------------------------------------------------------------

def detect_music_roots() -> list[str]:
    """Возвращает существующие варианты сетевой папки Music без sys.exit()."""
    found: list[str] = []
    for candidate in cp.DEFAULT_ROOT_CANDIDATES:
        try:
            if candidate.is_dir():
                found.append(str(candidate))
        except OSError:
            continue
    return found


def resolve_root_or_400(raw_root: str) -> Path:
    """Проверяет и нормализует корневую папку Music."""
    root = Path(raw_root).expanduser()
    if not raw_root.strip() or not root.exists() or not root.is_dir():
        raise HTTPException(status_code=400, detail=f"Папка Music не найдена: {raw_root}")
    return root.resolve()


def resolve_subdir_or_400(root: Path, rel: str) -> Path:
    """Проверяет, что подпапка находится внутри root и существует."""
    rel_clean = (rel or "").strip().lstrip("/")
    target = (root / rel_clean).resolve(strict=False)
    if not cp.is_within_root(target, root):
        raise HTTPException(status_code=403, detail="Доступ за пределами корневой папки запрещён.")
    if not target.exists() or not target.is_dir():
        raise HTTPException(status_code=404, detail=f"Папка не найдена: {rel_clean or root}")
    return target


def strip_mount_prefix(raw_path: str) -> str | None:
    """Извлекает относительный путь внутри Music из /Volumes/MediaServer(-1)/Music/..."""
    norm_path = raw_path.replace("\\", "/")
    m = re.match(r"^/Volumes/MediaServer(?:-\d+)?/Music(?:/(.*))?$", norm_path, re.IGNORECASE)
    if m:
        return (m.group(1) or "").strip("/")
    return None


def norm_loose(s: str) -> str:
    """Нормализация строки для устойчивого сопоставления тегов и названий."""
    s = unicodedata.normalize("NFC", s or "").lower()
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("`", "'")
    s = s.replace("\u2013", "-").replace("\u2014", "-")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def norm_compact(s: str) -> str:
    """Максимально упрощённая строка (буквы и цифры)."""
    return re.sub(r"[^a-zа-яё0-9]+", "", norm_loose(s))


def strip_trailing_duration(s: str) -> tuple[str, str]:
    """Отрезает длительность в конце строки (включая разделители —, –, - и скобки)."""
    m = re.search(
        r"(?:\s+[—–-]\s+|\s*[—–]\s*|\s+)(?:\(\s*)?(\d{1,2}:\d{2}(?::\d{2})?)(?:\s*\))?\s*$",
        s,
    )
    if m:
        return s[: m.start()].strip(), m.group(1)
    return s.strip(), ""


def parse_disc_track(raw: str) -> tuple[int | None, int | None]:
    """Разбирает '04', '4/12', '1-01', '2.03' -> (disc, track)."""
    s = (raw or "").strip()
    if not s:
        return None, None
    m = re.match(r"^(\d+)\s*[-./]\s*(\d+)(?:\s*/\s*\d+)?$", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.match(r"^(\d+)(?:\s*/\s*\d+)?$", s)
    if m:
        return None, int(m.group(1))
    return None, None


def sanitize_m3u_filename(raw_name: str) -> str:
    """Проверяет имя файла плейлиста и приводит расширение к .m3u."""
    name = (raw_name or "").strip()
    if (
        not name
        or "/" in name
        or "\\" in name
        or name in {".", ".."}
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in name)
    ):
        raise HTTPException(status_code=400, detail="Некорректное имя файла плейлиста.")
    if name.startswith("."):
        raise HTTPException(status_code=400, detail="Имя плейлиста не должно начинаться с точки.")
    # Для Keenetic Giga MiniDLNA строго используем расширение .m3u
    lower = name.lower()
    if lower.endswith(".m3u8"):
        name = name[:-1]
    elif not lower.endswith(".m3u"):
        name = f"{name}.m3u"
    return name


# ---------------------------------------------------------------------------
# Индексация выбранной папки медиатеки и работа с кэшем
# ---------------------------------------------------------------------------

def scan_target_dir(root: Path, rel: str, force: bool = False) -> dict[str, Any]:
    """Рекурсивно сканирует выбранную папку и кэширует метаданные треков."""
    target = resolve_subdir_or_400(root, rel)
    cache_key = str(target)
    if not force and cache_key in _SCAN_CACHE:
        cached = dict(_SCAN_CACHE[cache_key])
        cached["cached"] = True
        return cached

    tracks: list[dict[str, Any]] = []
    cue_only_dirs: list[str] = []
    albums_seen: set[str] = set()
    formats_seen: set[str] = set()
    total_sec = 0.0

    for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
        dirnames[:] = sorted(
            (d for d in dirnames if d.lower() not in cp.SKIP_DIRS),
            key=str.lower,
        )
        filenames.sort(key=str.lower)

        current_dir = Path(dirpath)
        audio_files: list[Path] = []
        has_cue = False

        for fname in filenames:
            if fname.startswith("._"):
                continue
            ext = Path(fname).suffix.lower()
            if ext == ".cue":
                has_cue = True
            elif ext in et.AUDIO_EXTS:
                candidate = current_dir / fname
                try:
                    if not candidate.is_symlink() and candidate.is_file():
                        audio_files.append(candidate)
                except OSError:
                    continue

        if has_cue and len(audio_files) <= 2 and current_dir != target:
            cue_only_dirs.append(str(current_dir.relative_to(target)).replace(os.sep, "/"))

        for af in audio_files:
            res = et.read_audio_file(af)
            if not res:
                continue
            meta, tech, dur = res
            rel_from_target = os.path.relpath(af, start=target).replace(os.sep, "/")
            rel_from_root = os.path.relpath(af, start=root).replace(os.sep, "/")
            rel_dir = os.path.relpath(current_dir, start=target).replace(os.sep, "/")
            if rel_dir == ".":
                rel_dir = ""

            disc_no = mm.parse_track_no(meta["disc"])
            track_no = mm.parse_track_no(meta["track"])
            album_label = meta["album"] or current_dir.name
            albums_seen.add(rel_dir or album_label)
            if tech["format"]:
                formats_seen.add(tech["format"])
            total_sec += dur

            tracks.append({
                "id": rel_from_root,
                "rel_from_target": rel_from_target,
                "rel_from_root": rel_from_root,
                "folder": current_dir.name,
                "rel_dir": rel_dir,
                "filename": af.name,
                "disc": disc_no,
                "disc_raw": meta["disc"],
                "track": track_no,
                "track_raw": meta["track"],
                "title": meta["title"] or af.stem,
                "artist": meta["artist"] or meta["album_artist"],
                "album": album_label,
                "year": meta["year"],
                "duration_sec": round(dur, 2),
                "duration": et.fmt_time(dur),
                "format": tech["format"],
                "bitrate_kbps": tech["bitrate_kbps"],
                "sample_rate": tech["sample_rate"],
                "bit_depth": tech["bit_depth"],
                # Служебные поля (удаляются перед отправкой в JSON)
                "_n_title": norm_loose(meta["title"] or af.stem),
                "_c_title": norm_compact(meta["title"] or af.stem),
                "_n_album": norm_loose(album_label),
                "_n_folder": norm_loose(current_dir.name),
                "_n_rel_dir": norm_loose(rel_dir),
                "_n_stem": norm_loose(af.stem),
                "_n_artist": norm_loose(meta["artist"] or meta["album_artist"]),
            })

    tracks.sort(
        key=lambda t: (
            t["year"] or "9999",
            t["rel_dir"].lower(),
            t["disc"] if t["disc"] is not None else 999,
            t["track"] if t["track"] is not None else 999,
            t["filename"].lower(),
        )
    )

    payload = {
        "root": str(root),
        "target_dir": str(target),
        "rel": "" if target == root else os.path.relpath(target, start=root).replace(os.sep, "/"),
        "track_count": len(tracks),
        "album_count": len(albums_seen),
        "total_sec": round(total_sec, 2),
        "total_duration": et.fmt_time(total_sec),
        "formats": sorted(formats_seen),
        "cue_only_dirs": cue_only_dirs,
        "tracks": tracks,
        "cached": False,
    }
    _SCAN_CACHE[cache_key] = payload
    return payload


def _lookup_cached_duration(root_path: Path, rel_from_root: str) -> float | None:
    """Ищет длительность трека в кэше строго в рамках указанного root_path."""
    root_str = str(root_path)
    for payload in _SCAN_CACHE.values():
        if payload.get("root") != root_str:
            continue
        for t in payload.get("tracks", []):
            if t.get("rel_from_root") == rel_from_root:
                return float(t.get("duration_sec", 0.0))
    return None


def public_track(t: dict[str, Any]) -> dict[str, Any]:
    """Удаляет внутренние служебные поля (с префиксом '_') перед сериализацией."""
    return {k: v for k, v in t.items() if not k.startswith("_")}


# ---------------------------------------------------------------------------
# Безопасное чтение make_m3u.py через AST (без exec/eval)
# ---------------------------------------------------------------------------

def read_make_m3u_data() -> dict[str, Any]:
    """Читает DEFAULT_ROOT, SIDE_A и SIDE_B из make_m3u.py без выполнения кода."""
    path = BASE_DIR / "make_m3u.py"
    if not path.is_file():
        return {"exists": False, "default_root": None, "rel_from_root": None, "side_a": [], "side_b": []}

    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    default_root: str | None = None
    side_a: list[tuple[str, ...]] = []
    side_b: list[tuple[str, ...]] = []

    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name):
            continue

        if target.id == "DEFAULT_ROOT":
            val = node.value
            if (
                isinstance(val, ast.Call)
                and isinstance(val.func, ast.Name)
                and val.func.id == "Path"
                and val.args
                and isinstance(val.args[0], ast.Constant)
                and isinstance(val.args[0].value, str)
            ):
                default_root = val.args[0].value
            elif isinstance(val, ast.Constant) and isinstance(val.value, str):
                default_root = val.value

        elif target.id in {"SIDE_A", "SIDE_B"} and isinstance(node.value, (ast.List, ast.Tuple)):
            parsed_list: list[tuple[str, ...]] = []
            for elt in node.value.elts:
                if isinstance(elt, (ast.List, ast.Tuple)):
                    row: list[str] = []
                    for item in elt.elts:
                        if isinstance(item, ast.Constant) and isinstance(item.value, (str, int, float)):
                            row.append(str(item.value))
                    if len(row) >= 2:
                        parsed_list.append(tuple(row))
            if target.id == "SIDE_A":
                side_a = parsed_list
            else:
                side_b = parsed_list

    return {
        "exists": True,
        "default_root": default_root,
        "rel_from_root": strip_mount_prefix(default_root) if default_root else None,
        "side_a": side_a,
        "side_b": side_b,
    }


def format_tuples_text(rows: list[tuple[str, ...]]) -> str:
    """Форматирует список кортежей в текст для вставки в поле редактора."""
    out = []
    for r in rows:
        quoted = ", ".join(f'"{x.replace(chr(34), chr(92) + chr(34))}"' for x in r)
        out.append(f"({quoted}),")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Парсер вставленных списков (Python-кортежи, Markdown, J-card, текст)
# ---------------------------------------------------------------------------

def _make_entry(
    raw: str,
    album_hint: str = "",
    disc_hint: int | None = None,
    track_hint: int | None = None,
    title_hint: str = "",
    artist_hint: str = "",
) -> dict[str, Any]:
    return {
        "raw": raw.strip(),
        "album_hint": album_hint.strip(),
        "disc_hint": disc_hint,
        "track_hint": track_hint,
        "title_hint": title_hint.strip(),
        "artist_hint": artist_hint.strip(),
    }


def _try_parse_python_assignments(text: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    if not re.search(r"\bSIDE_[AB]\s*=", text):
        return None
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None

    sides: dict[str, list[dict[str, Any]]] = {"SIDE_A": [], "SIDE_B": []}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        t = node.targets[0]
        if not isinstance(t, ast.Name) or t.id not in sides:
            continue
        if not isinstance(node.value, (ast.List, ast.Tuple)):
            continue
        for elt in node.value.elts:
            if not isinstance(elt, (ast.List, ast.Tuple)):
                continue
            vals = [
                str(item.value).strip()
                for item in elt.elts
                if isinstance(item, ast.Constant) and isinstance(item.value, (str, int, float))
            ]
            if len(vals) >= 3:
                d_no, t_no = parse_disc_track(vals[1])
                raw = f'("{vals[0]}", "{vals[1]}", "{vals[2]}")'
                sides[t.id].append(
                    _make_entry(raw, album_hint=vals[0], disc_hint=d_no, track_hint=t_no, title_hint=vals[2])
                )
            elif len(vals) == 2:
                d_no, t_no = parse_disc_track(vals[0])
                raw = f'("{vals[0]}", "{vals[1]}")'
                if t_no is not None:
                    sides[t.id].append(_make_entry(raw, disc_hint=d_no, track_hint=t_no, title_hint=vals[1]))
                else:
                    sides[t.id].append(_make_entry(raw, album_hint=vals[0], title_hint=vals[1]))
    if sides["SIDE_A"] or sides["SIDE_B"]:
        return sides["SIDE_A"], sides["SIDE_B"]
    return None


def _detect_side_marker(line: str) -> str | None:
    low = norm_loose(line)
    low_clean = re.sub(r"^[#*\-\s=]+", "", low)
    if re.match(r"^(?:side|сторона)\s*[aа]\b", low_clean):
        return "A"
    if re.match(r"^(?:side|сторона)\s*[bв]\b", low_clean):
        return "B"
    return None


def _parse_tuple_line(line: str) -> dict[str, Any] | None:
    s = line.strip().rstrip(",")
    if not ((s.startswith("(") and s.endswith(")")) or (s.startswith("[") and s.endswith("]"))):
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
        return _make_entry(line, album_hint=parts[0], disc_hint=d_no, track_hint=t_no, title_hint=parts[2])
    d_no, t_no = parse_disc_track(parts[0])
    if t_no is not None:
        return _make_entry(line, disc_hint=d_no, track_hint=t_no, title_hint=parts[1])
    return _make_entry(line, album_hint=parts[0], title_hint=parts[1])


def _is_md_separator(cells: list[str]) -> bool:
    return all(bool(re.match(r"^:?-{2,}:?$", c.strip())) for c in cells if c.strip())


def _is_md_header(cells: list[str]) -> bool:
    joined = " ".join(norm_loose(c) for c in cells)
    header_words = ("трек", "название", "альбом", "длительность", "исполнитель", "title", "album", "duration", "track", "artist")
    hits = sum(1 for w in header_words if w in joined)
    return hits >= 2


def _parse_md_row(cells: list[str], col_map: dict[str, int] | None, raw_line: str) -> dict[str, Any] | None:
    if not cells or _is_md_separator(cells):
        return None

    cleaned = [c.strip() for c in cells]
    # Если явно известны заголовки колонок
    if col_map:
        title = cleaned[col_map["title"]] if "title" in col_map and col_map["title"] < len(cleaned) else ""
        album = cleaned[col_map["album"]] if "album" in col_map and col_map["album"] < len(cleaned) else ""
        artist = cleaned[col_map["artist"]] if "artist" in col_map and col_map["artist"] < len(cleaned) else ""
        tr_raw = cleaned[col_map["track"]] if "track" in col_map and col_map["track"] < len(cleaned) else ""
        d_no, t_no = parse_disc_track(tr_raw)
        if title:
            return _make_entry(raw_line, album_hint=album, disc_hint=d_no, track_hint=t_no, title_hint=title, artist_hint=artist)

    # Эвристика без заголовка
    if len(cleaned) == 3:
        # Folder | 04 | Title
        d_no, t_no = parse_disc_track(cleaned[1])
        if t_no is not None:
            return _make_entry(raw_line, album_hint=cleaned[0], disc_hint=d_no, track_hint=t_no, title_hint=cleaned[2])
        # # | Title | Duration
        d_no0, t_no0 = parse_disc_track(cleaned[0])
        if t_no0 is not None and re.match(r"^\d{1,2}:\d{2}$", cleaned[2]):
            return _make_entry(raw_line, disc_hint=d_no0, track_hint=t_no0, title_hint=cleaned[1])
        return _make_entry(raw_line, album_hint=cleaned[0], title_hint=cleaned[2])

    # Убираем колонки-тайминги (2:53, 45:45)
    non_time = [c for c in cleaned if c and not re.match(r"^\d{1,2}:\d{2}(?::\d{2})?$", c)]
    if not non_time:
        return None
    # Если первая ячейка — порядковый номер (1..99), выкидываем его
    idx_start = 1 if len(non_time) >= 2 and re.match(r"^\d{1,2}$", non_time[0]) else 0
    rest = non_time[idx_start:]
    if not rest:
        return None

    title = rest[0]
    album = ""
    d_no, t_no = None, None
    for c in rest[1:]:
        if re.match(r"^(?:\d+[-./])?\d{1,2}$", c):
            d_no, t_no = parse_disc_track(c)
        elif not album:
            album = c
    return _make_entry(raw_line, album_hint=album, disc_hint=d_no, track_hint=t_no, title_hint=title)


def _extract_col_map(cells: list[str]) -> dict[str, int]:
    col_map: dict[str, int] = {}
    for idx, c in enumerate(cells):
        low = norm_loose(c)
        if any(k in low for k in ("название", "трек", "title")):
            col_map.setdefault("title", idx)
        elif any(k in low for k in ("альбом", "релиз", "album")):
            col_map.setdefault("album", idx)
        elif any(k in low for k in ("№ в альбоме", "track no", "no.", "номер")):
            col_map["track"] = idx
        elif any(k in low for k in ("исполнитель", "artist")):
            col_map.setdefault("artist", idx)
        elif low == "#" and "track" not in col_map:
            col_map["track"] = idx
    return col_map


def parse_single_block(text: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], bool]:
    """Разбирает текстовый блок; возвращает (side_a, side_b, was_split)."""
    py_assign = _try_parse_python_assignments(text)
    if py_assign is not None:
        return py_assign[0], py_assign[1], True

    side_a: list[dict[str, Any]] = []
    side_b: list[dict[str, Any]] = []
    current_side = "A"
    saw_side_b = False
    col_map: dict[str, int] | None = None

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
            continue

        # Пропускаем блоки кода, комментарии и заголовки Markdown (строки вида '#1 Track' не затрагиваются)
        if line.startswith(("```", "//", "# ")):
            continue
        if line.startswith(("[SPINE]", "[FRONT]", "Source:", "Chain:", "Tape:", "NR:", "Date:")):
            continue

        target = side_b if current_side == "B" else side_a

        # 1) Python-кортеж в строке
        tup = _parse_tuple_line(line)
        if tup:
            target.append(tup)
            continue

        # 2) Markdown-таблица или разделитель '|'
        if "|" in line:
            inner = line.strip("|")
            cells = [c.strip() for c in inner.split("|")]
            if _is_md_separator(cells):
                continue
            if _is_md_header(cells):
                col_map = _extract_col_map(cells)
                continue
            row = _parse_md_row(cells, col_map, line)
            if row:
                target.append(row)
            continue

        # 3) Табуляция (из Excel/таблицы)
        if "\t" in line:
            cells = [c.strip() for c in line.split("\t") if c.strip()]
            if len(cells) >= 3:
                d_no, t_no = parse_disc_track(cells[1])
                if t_no is not None:
                    target.append(_make_entry(line, album_hint=cells[0], disc_hint=d_no, track_hint=t_no, title_hint=cells[2]))
                else:
                    target.append(_make_entry(line, album_hint=cells[0], title_hint=cells[1]))
                continue
            if len(cells) == 2:
                d_no, t_no = parse_disc_track(cells[0])
                if t_no is not None:
                    target.append(_make_entry(line, disc_hint=d_no, track_hint=t_no, title_hint=cells[1]))
                else:
                    target.append(_make_entry(line, title_hint=strip_trailing_duration(cells[1])[0]))
                continue

        # 4) Простой текст / J-card: "01. Always You   2:53", "1. Noise 1 — 4:43" или "Always You"
        cleaned, _ = strip_trailing_duration(line)
        m_num = re.match(r"^(?:(\d+)[-./])?(\d{1,2})[.)\s-]+(.+)$", cleaned)
        if m_num:
            d_no = int(m_num.group(1)) if m_num.group(1) else None
            t_no = int(m_num.group(2))
            rest = m_num.group(3).strip()
            rest, _ = strip_trailing_duration(rest)
            target.append(_make_entry(line, disc_hint=d_no, track_hint=t_no, title_hint=rest))
        else:
            target.append(_make_entry(line, title_hint=cleaned))

    return side_a, side_b, saw_side_b


# ---------------------------------------------------------------------------
# Сопоставление записей с реальными аудиофайлами
# ---------------------------------------------------------------------------

def _album_match_score(entry: dict[str, Any], tr: dict[str, Any]) -> float:
    hint = norm_loose(entry.get("album_hint", ""))
    if not hint:
        return 0.0

    # Точное совпадение с именем папки или относительным путём
    if hint == tr["_n_folder"] or hint == tr["_n_rel_dir"]:
        return 50.0
    if hint in tr["_n_folder"] or tr["_n_folder"] in hint:
        return 40.0

    # Проверяем год в скобках, например "Sophie Zelmani (1995)"
    year_m = re.search(r"\b(19\d{2}|20\d{2})\b", hint)
    hint_no_year = norm_compact(re.sub(r"\(\s*(?:19\d{2}|20\d{2})\s*\)", "", hint))
    album_c = norm_compact(tr["album"])
    folder_c = norm_compact(tr["folder"])

    score = 0.0
    if hint_no_year and (hint_no_year == album_c or hint_no_year in folder_c):
        score += 34.0
    elif hint_no_year and (hint_no_year in album_c or album_c in hint_no_year):
        score += 22.0

    if year_m and tr["year"] and year_m.group(1) == tr["year"]:
        score += 12.0
    elif year_m and year_m.group(1) in tr["folder"]:
        score += 10.0

    # Общие слова (fallback)
    if score == 0.0:
        hw = {w for w in re.findall(r"[a-zа-яё0-9]{3,}", hint)}
        fw = {w for w in re.findall(r"[a-zа-яё0-9]{3,}", f"{tr['_n_folder']} {tr['_n_album']} {tr['year']}")}
        if hw and fw:
            overlap = len(hw & fw) / len(hw)
            if overlap >= 0.5:
                score += 24.0 * overlap
    return score


def _title_match_score(entry: dict[str, Any], tr: dict[str, Any]) -> float:
    hint = norm_loose(entry.get("title_hint", ""))
    if not hint:
        return 0.0

    # Прямое совпадение
    if hint == tr["_n_title"]:
        return 60.0

    hc = norm_compact(hint)
    if hc and hc == tr["_c_title"]:
        return 56.0

    # Если передано "Artist - Title"
    if " - " in hint:
        part_after = hint.split(" - ", 1)[1].strip()
        if part_after == tr["_n_title"] or (norm_compact(part_after) == tr["_c_title"]):
            return 54.0

    # Совпадение по вхождению (с осторожностью, чтобы "So Long" не победило "So Long (Aranjuez Version)")
    if hc and tr["_c_title"] and (hc in tr["_c_title"] or tr["_c_title"] in hc):
        ratio = min(len(hc), len(tr["_c_title"])) / max(len(hc), len(tr["_c_title"]))
        return 30.0 + 18.0 * ratio

    # Совпадение с именем файла
    if hint in tr["_n_stem"]:
        return 38.0

    # Доля совпадающих слов
    hw = set(re.findall(r"[a-zа-яё0-9]{2,}", hint))
    tw = set(re.findall(r"[a-zа-яё0-9]{2,}", tr["_n_title"]))
    if hw and tw:
        overlap = len(hw & tw) / len(hw)
        if overlap >= 0.6:
            return 28.0 * overlap
    return 0.0


def match_entry(entry: dict[str, Any], index_tracks: list[dict[str, Any]], row_id: str) -> dict[str, Any]:
    """Подбирает лучший трек из проиндексированного списка для распознанной строки."""
    scored: list[tuple[float, dict[str, Any]]] = []
    has_album_hint = bool(entry.get("album_hint"))
    has_title_hint = bool(entry.get("title_hint"))
    want_disc = entry.get("disc_hint")
    want_track = entry.get("track_hint")

    for tr in index_tracks:
        a_score = _album_match_score(entry, tr)
        t_score = _title_match_score(entry, tr)
        tr_score = 0.0
        if want_track is not None and tr["track"] == want_track:
            tr_score += 20.0 if has_album_hint else 6.0
        if want_disc is not None and tr["disc"] == want_disc:
            tr_score += 8.0

        total = a_score + t_score + tr_score
        # Отсекаем совсем посторонние файлы
        if has_title_hint and t_score == 0.0 and not (has_album_hint and a_score >= 30.0 and tr_score >= 20.0):
            continue
        if total < 25.0:
            continue
        scored.append((total, tr))

    scored.sort(key=lambda item: (-item[0], item[1]["year"] or "9999", item[1]["rel_from_root"].lower()))
    alternatives = [public_track(tr) for _, tr in scored[:8]]

    if not scored:
        status = "not_found"
        best_track = None
        best_score = 0.0
    else:
        best_score, best_raw = scored[0]
        best_track = public_track(best_raw)
        if len(scored) == 1:
            status = "exact" if best_score >= 48.0 else "ambiguous"
        else:
            second_score = scored[1][0]
            if best_score >= 52.0 and (best_score - second_score) >= 8.0:
                status = "exact"
            else:
                status = "ambiguous"

    return {
        "row_id": row_id,
        "raw": entry["raw"],
        "album_hint": entry["album_hint"],
        "disc_hint": want_disc,
        "track_hint": want_track,
        "title_hint": entry["title_hint"],
        "status": status,
        "track": best_track,
        "alternatives": alternatives,
        "score": round(best_score, 1),
    }


# ---------------------------------------------------------------------------
# Модели запросов Pydantic
# ---------------------------------------------------------------------------

class ScanRequest(BaseModel):
    root: str
    rel: str = ""
    force: bool = False


class ParseMatchRequest(BaseModel):
    root: str
    rel: str
    text_a: str = ""
    text_b: str = ""


class SaveM3URequest(BaseModel):
    root: str
    rel: str = ""
    filename: str
    track_rels: list[str] = Field(default_factory=list)
    tracks_from_root: bool = False
    save_in_common_parent: bool = True
    overwrite: bool = False


class PlaylistScanRequest(BaseModel):
    root: str
    rel: str = ""
    extensions: list[str] | None = None


class PlaylistPreviewRequest(BaseModel):
    root: str
    rel_path: str


class PlaylistDeleteRequest(BaseModel):
    root: str
    rel_paths: list[str] = Field(default_factory=list)
    confirmed: bool = False


# ---------------------------------------------------------------------------
# HTTP-маршруты API
# ---------------------------------------------------------------------------

@app.get("/")
def serve_index():
    if not INDEX_HTML.is_file():
        return JSONResponse(status_code=500, content={"detail": "Файл static/index.html не найден."})
    return FileResponse(INDEX_HTML)


@app.get("/api/config")
def api_config():
    roots = detect_music_roots()
    active_root = roots[0] if roots else None
    mm_data = read_make_m3u_data()
    rel_ok = None
    if active_root and mm_data["rel_from_root"]:
        cand = Path(active_root) / mm_data["rel_from_root"]
        if cand.is_dir():
            rel_ok = mm_data["rel_from_root"]
    return {
        "roots": roots,
        "active_root": active_root,
        "extensions": sorted(cp.DEFAULT_EXTENSIONS),
        "has_make_m3u": bool(mm_data["exists"] and (mm_data["side_a"] or mm_data["side_b"])),
        "make_m3u_root": mm_data["default_root"],
        "make_m3u_rel_root": rel_ok or mm_data["rel_from_root"],
    }


@app.get("/api/browse")
def api_browse(root: str = Query(...), rel: str = Query("")):
    root_path = resolve_root_or_400(root)
    target = resolve_subdir_or_400(root_path, rel)
    norm_rel = "" if target == root_path else os.path.relpath(target, start=root_path).replace(os.sep, "/")
    parent_rel: str | None = None
    if target != root_path:
        parent = target.parent
        parent_rel = "" if parent == root_path else os.path.relpath(parent, start=root_path).replace(os.sep, "/")

    dirs: list[dict[str, Any]] = []
    has_audio = False
    has_cue = False
    has_json = False

    try:
        entries = sorted(target.iterdir(), key=lambda p: p.name.lower())
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Ошибка чтения каталога: {exc}")

    for p in entries:
        if p.name.startswith("._"):
            continue
        try:
            if p.is_symlink():
                continue
            if p.is_dir():
                if p.name.lower() in cp.SKIP_DIRS:
                    continue
                d_rel = os.path.relpath(p, start=root_path).replace(os.sep, "/")
                dirs.append({"name": p.name, "rel": d_rel})
            elif p.is_file():
                ext = p.suffix.lower()
                if ext in et.AUDIO_EXTS:
                    has_audio = True
                elif ext == ".cue":
                    has_cue = True
                elif p.name.lower() == "tracklists.json":
                    has_json = True
        except OSError:
            continue

    return {
        "root": str(root_path),
        "rel": norm_rel,
        "parent_rel": parent_rel,
        "dirs": dirs,
        "has_audio_files": has_audio,
        "has_cue_files": has_cue,
        "has_tracklists_json": has_json,
    }


@app.post("/api/scan")
def api_scan(req: ScanRequest):
    root_path = resolve_root_or_400(req.root)
    data = scan_target_dir(root_path, req.rel, force=req.force)
    return {
        "target_dir": data["target_dir"],
        "rel": data["rel"],
        "track_count": data["track_count"],
        "album_count": data["album_count"],
        "total_sec": data["total_sec"],
        "total_duration": data["total_duration"],
        "formats": data["formats"],
        "cue_only_dirs": data["cue_only_dirs"],
        "cached": data["cached"],
        "tracks": [public_track(t) for t in data["tracks"]],
    }


@app.post("/api/export-tracklist")
def api_export_tracklist(req: ScanRequest):
    root_path = resolve_root_or_400(req.root)
    target = resolve_subdir_or_400(root_path, req.rel)
    script = BASE_DIR / "export_tracklist.py"
    if not script.is_file():
        raise HTTPException(status_code=404, detail="Скрипт export_tracklist.py не найден.")

    res = subprocess.run(
        [sys.executable, str(script), str(target)],
        cwd=str(BASE_DIR),
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise HTTPException(status_code=500, detail=(res.stderr or res.stdout or "Ошибка export_tracklist.py").strip())

    json_path = BASE_DIR / "tracklists.json"
    md_path = BASE_DIR / "tracklists.md"
    md_text = md_path.read_text(encoding="utf-8") if md_path.is_file() else ""
    return {
        "ok": True,
        "stdout": res.stdout.strip(),
        "stderr": res.stderr.strip(),
        "json_path": str(json_path),
        "md_path": str(md_path),
        "md_text": md_text,
    }


@app.get("/api/import-make-m3u")
def api_import_make_m3u():
    data = read_make_m3u_data()
    if not data["exists"]:
        raise HTTPException(status_code=404, detail="Файл make_m3u.py не найден.")
    return {
        "default_root": data["default_root"],
        "rel_from_root": data["rel_from_root"],
        "text_a": format_tuples_text(data["side_a"]),
        "text_b": format_tuples_text(data["side_b"]),
    }


@app.post("/api/parse-and-match")
def api_parse_and_match(req: ParseMatchRequest):
    root_path = resolve_root_or_400(req.root)
    scanned = scan_target_dir(root_path, req.rel, force=False)
    index_tracks = scanned["tracks"]

    detected_split = False
    split_text_a = None
    split_text_b = None

    if req.text_a.strip() and not req.text_b.strip():
        a_entries, b_entries, was_split = parse_single_block(req.text_a)
        if was_split and b_entries:
            detected_split = True
            split_text_a = "\n".join(e["raw"] for e in a_entries)
            split_text_b = "\n".join(e["raw"] for e in b_entries)
    else:
        a_a, a_b, _ = parse_single_block(req.text_a)
        b_a, b_b, _ = parse_single_block(req.text_b)
        a_entries = a_a + a_b
        b_entries = b_a + b_b

    matched_a = [match_entry(e, index_tracks, f"A-{i}") for i, e in enumerate(a_entries, start=1)]
    matched_b = [match_entry(e, index_tracks, f"B-{i}") for i, e in enumerate(b_entries, start=1)]

    return {
        "side_a": matched_a,
        "side_b": matched_b,
        "detected_split": detected_split,
        "split_text_a": split_text_a,
        "split_text_b": split_text_b,
    }


@app.post("/api/save-m3u")
def api_save_m3u(req: SaveM3URequest):
    root_path = resolve_root_or_400(req.root)
    target = resolve_subdir_or_400(root_path, req.rel)
    if not req.track_rels:
        raise HTTPException(status_code=400, detail="Список треков пуст.")

    filename = sanitize_m3u_filename(req.filename)
    base_dir = root_path if req.tracks_from_root else target

    resolved_audio: list[tuple[Path, str]] = []
    for rel_item in req.track_rels:
        item_clean = (rel_item or "").strip().lstrip("/")
        if not item_clean:
            raise HTTPException(status_code=400, detail="Пустой путь к аудиофайлу.")

        # Сначала резолвим для проверки выхода за root_path, затем проверяем симлинк на исходном пути
        raw_audio_path = base_dir / item_clean
        audio_path = raw_audio_path.resolve(strict=False)
        if not cp.is_within_root(audio_path, root_path):
            raise HTTPException(status_code=403, detail=f"Путь к аудиофайлу вне корневой папки: {rel_item}")
        try:
            if raw_audio_path.is_symlink() or not audio_path.is_file():
                raise HTTPException(status_code=400, detail=f"Аудиофайл не найден: {rel_item}")
        except OSError as exc:
            raise HTTPException(status_code=400, detail=f"Ошибка доступа к аудиофайлу ({rel_item}): {exc}")

        if audio_path.suffix.lower() not in et.AUDIO_EXTS:
            raise HTTPException(status_code=400, detail=f"Неподдерживаемый формат аудиофайла: {rel_item}")

        rel_from_root = os.path.relpath(audio_path, start=root_path).replace(os.sep, "/")
        resolved_audio.append((audio_path, rel_from_root))

    # Если все треки внутри target — пишем в target;
    # если есть треки из других папок — сохраняем в их общую родительскую папку (без ../).
    all_inside_target = all(cp.is_within_root(p, target) for p, _ in resolved_audio)
    if req.save_in_common_parent and not all_inside_target:
        try:
            common_dir = Path(os.path.commonpath([str(p.parent) for p, _ in resolved_audio])).resolve()
            save_dir = (
                common_dir
                if cp.is_within_root(common_dir, root_path) and common_dir.is_dir()
                else root_path
            )
        except ValueError:
            save_dir = root_path
    else:
        save_dir = target

    raw_out_path = save_dir / filename
    out_path = raw_out_path.resolve(strict=False)
    if not cp.is_within_root(out_path, root_path):
        raise HTTPException(status_code=403, detail="Недопустимый путь сохранения.")
    try:
        if raw_out_path.is_symlink():
            raise HTTPException(status_code=403, detail=f"Нельзя перезаписать симлинк «{filename}».")
        if out_path.exists() and not req.overwrite:
            raise HTTPException(
                status_code=409,
                detail=f"Файл «{filename}» уже существует в «{save_dir}». Подтвердите перезапись.",
            )
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Ошибка проверки пути сохранения: {exc}")

    lines: list[str] = []
    total_sec = 0.0
    for audio_path, rel_from_root in resolved_audio:
        rel_line = os.path.relpath(audio_path, start=out_path.parent).replace(os.sep, "/")
        lines.append(rel_line)
        dur = _lookup_cached_duration(root_path, rel_from_root)
        if dur is None:
            res = et.read_audio_file(audio_path)
            dur = res[2] if res else 0.0
        total_sec += dur

    # Пишем чистый UTF-8 (LF) без #EXTM3U и без файлов тишины — для Keenetic Giga MiniDLNA / Pioneer N-50A
    try:
        with open(out_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(lines) + "\n")
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Ошибка записи файла: {exc}")

    save_rel = "" if save_dir == root_path else os.path.relpath(save_dir, start=root_path).replace(os.sep, "/")
    return {
        "ok": True,
        "path": str(out_path),
        "filename": filename,
        "save_dir": str(save_dir),
        "save_rel": save_rel,
        "moved_to_common_parent": save_dir != target,
        "track_count": len(lines),
        "total_sec": round(total_sec, 2),
        "total_duration": et.fmt_time(total_sec),
    }


@app.post("/api/playlists/scan")
def api_playlists_scan(req: PlaylistScanRequest):
    root_path = resolve_root_or_400(req.root)
    scan_dir = resolve_subdir_or_400(root_path, req.rel) if req.rel.strip() else root_path
    exts = (
        cp.parse_extensions(",".join(req.extensions))
        if req.extensions
        else set(cp.DEFAULT_EXTENSIONS)
    )
    if not exts:
        raise HTTPException(status_code=400, detail="Не выбрано ни одного расширения плейлиста.")

    found = cp.find_playlists_iterative(scan_dir, exts)
    items: list[dict[str, Any]] = []
    total_bytes = 0

    for info in found:
        rel_from_root = os.path.relpath(info.path, start=root_path).replace(os.sep, "/")
        folder = os.path.dirname(rel_from_root)
        total_bytes += info.size_bytes
        items.append({
            "rel_path": rel_from_root,
            "name": info.path.name,
            "folder": folder or "/",
            "size_bytes": info.size_bytes,
            "size": cp.format_size(info.size_bytes),
            "mtime": info.mtime_str,
            "entry_count": info.entry_count,
            "has_appledouble": info.appledouble is not None,
        })

    return {
        "scan_dir": str(scan_dir),
        "rel": "" if scan_dir == root_path else os.path.relpath(scan_dir, start=root_path).replace(os.sep, "/"),
        "count": len(items),
        "total_bytes": total_bytes,
        "total_size": cp.format_size(total_bytes),
        "items": items,
    }


@app.post("/api/playlists/preview")
def api_playlists_preview(req: PlaylistPreviewRequest):
    root_path = resolve_root_or_400(req.root)
    rel_clean = (req.rel_path or "").strip().lstrip("/")
    raw_target = root_path / rel_clean
    target = raw_target.resolve(strict=False)
    if not cp.is_within_root(target, root_path):
        raise HTTPException(status_code=403, detail="Путь вне корневой папки Music.")
    if raw_target.is_symlink() or not target.is_file():
        raise HTTPException(status_code=404, detail="Файл плейлиста не найден.")
    if target.suffix.lower() not in cp.DEFAULT_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Неподдерживаемое расширение файла.")

    info = cp.inspect_playlist(target, root_path)
    try:
        content, truncated = cp.read_head_text(target, cp.MAX_PREVIEW_BYTES)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Ошибка чтения файла: {exc}")

    return {
        "rel_path": rel_clean,
        "name": target.name,
        "content": content,
        "truncated": truncated,
        "size": cp.format_size(info.size_bytes) if info else "н/д",
        "entry_count": info.entry_count if info else None,
    }


@app.post("/api/playlists/delete")
def api_playlists_delete(req: PlaylistDeleteRequest):
    if not req.confirmed:
        raise HTTPException(status_code=400, detail="Удаление требует явного подтверждения.")
    root_path = resolve_root_or_400(req.root)

    deleted: list[str] = []
    sidecars_deleted = 0
    errors: list[dict[str, str]] = []

    for rel_item in req.rel_paths:
        rel_clean = (rel_item or "").strip().lstrip("/")
        if not rel_clean:
            errors.append({"rel_path": rel_item, "error": "Пустой путь."})
            continue
        raw_target = root_path / rel_clean
        target = raw_target.resolve(strict=False)
        if not cp.is_within_root(target, root_path):
            errors.append({"rel_path": rel_clean, "error": "Путь вне корневой папки."})
            continue
        if target.suffix.lower() not in cp.DEFAULT_EXTENSIONS:
            errors.append({"rel_path": rel_clean, "error": "Расширение не относится к плейлистам."})
            continue
        if raw_target.is_symlink() or not target.is_file():
            errors.append({"rel_path": rel_clean, "error": "Файл не найден или является симлинком."})
            continue

        info = cp.inspect_playlist(target, root_path)
        if info is None:
            errors.append({"rel_path": rel_clean, "error": "Не удалось прочитать свойства файла."})
            continue

        ok, sidecar_ok, err = cp.delete_playlist(info, root_path)
        if ok:
            deleted.append(rel_clean)
            sidecars_deleted += int(sidecar_ok)
        else:
            errors.append({"rel_path": rel_clean, "error": err or "Неизвестная ошибка."})

    return {
        "deleted": deleted,
        "sidecars_deleted": sidecars_deleted,
        "errors": errors,
    }


if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description="TapeMix Studio — локальное веб-приложение для .m3u")
    parser.add_argument("--host", default="127.0.0.1", help="Адрес привязки (по умолчанию 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Порт (по умолчанию 8000)")
    args = parser.parse_args()

    print(f"TapeMix Studio: http://{args.host}:{args.port}")
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()