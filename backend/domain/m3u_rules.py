"""
Чистые бизнес-правила создания .m3u-плейлистов (под Keenetic MiniDLNA / Pioneer N-50A).

ПОЧЕМУ ЭТО ОТДЕЛЕНО ОТ ЗАПИСИ ФАЙЛОВ:
  Обрати внимание: здесь НЕТ `open()`, `os.walk()`, `is_file()`, `is_symlink()` или `resolve()`.
  Вся проверка путей ниже — чистая строковая арифметика над путями (`os.path.normpath`).

  Разницу легко запомнить так:
  - `os.path.normpath("/a/b/../c")` -> чистая математика в памяти -> живёт в `domain/`.
  - `Path("/a/b").resolve()`        -> лезет на диск/SMB проверять симлинки -> живёт в `adapters/`.

  Благодаря этому мы можем протестировать правила именования и подъёма плейлиста
  в общую родительскую папку без реального сетевого диска.
"""

from __future__ import annotations

import os.path
from collections.abc import Collection, Sequence
from pathlib import Path

from .errors import ValidationError

DEFAULT_AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".flac",
        ".alac",
        ".m4a",
        ".mp3",
        ".wav",
        ".aiff",
        ".aif",
        ".ape",
        ".wv",
        ".dsf",
        ".dff",
        ".ogg",
        ".opus",
        ".aac",
        ".wma",
    }
)


def sanitize_m3u_filename(raw_name: str) -> str:
    """
    Проверяет имя файла плейлиста и приводит расширение к `.m3u`.

    MiniDLNA на Keenetic надёжнее работает с обычным `.m3u` (UTF-8, LF),
    поэтому `.m3u8` автоматически переводим в `.m3u`.
    """
    name = (raw_name or "").strip()
    if (
        not name
        or "/" in name
        or "\\" in name
        or name in {".", ".."}
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in name)
    ):
        raise ValidationError("Некорректное имя файла плейлиста.")
    if name.startswith("."):
        raise ValidationError("Имя плейлиста не должно начинаться с точки.")

    lower = name.lower()
    if lower.endswith(".m3u8"):
        name = f"{name[:-5]}.m3u"
    elif lower.endswith(".m3u"):
        name = f"{name[:-4]}.m3u"
    else:
        name = f"{name}.m3u"
    return name


def validate_audio_extension(
    path_or_name: str | Path,
    allowed_extensions: Collection[str] = DEFAULT_AUDIO_EXTENSIONS,
) -> None:
    """Проверяет, что расширение файла входит в разрешённый список аудиоформатов."""
    ext = Path(path_or_name).suffix.lower()
    if ext not in allowed_extensions:
        raise ValidationError(f"Неподдерживаемый формат аудиофайла: {path_or_name}")


def is_path_within_root(candidate: Path, root: Path) -> bool:
    """
    Чисто строковая проверка (без обращения к диску): лежит ли `candidate` внутри `root`.
    Защищает от выхода на уровень выше через `../../etc/passwd`.
    """
    norm_cand = Path(os.path.normpath(str(candidate)))
    norm_root = Path(os.path.normpath(str(root)))
    try:
        norm_cand.relative_to(norm_root)
        return True
    except ValueError:
        return False


def choose_save_directory(
    root_dir: Path,
    target_dir: Path,
    audio_paths: Sequence[Path],
    *,
    save_in_common_parent: bool = True,
) -> Path:
    """
    Выбирает папку для сохранения `.m3u`, чтобы избегать относительных прыжков `../`.

    Правило простое:
      - Если все выбранные треки лежат внутри `target_dir` — сохраняем прямо в ней.
      - Если какой-то трек лежит в другой ветке (например, добавили трек из «Каталога БД»)
        и включён `save_in_common_parent` — поднимаем плейлист в ближайшую общую
        родительскую папку, но НЕ выше `root_dir` (корня Music).
    """
    if not audio_paths:
        raise ValidationError("Список треков пуст.")

    all_inside_target = all(is_path_within_root(p, target_dir) for p in audio_paths)
    if all_inside_target or not save_in_common_parent:
        return target_dir

    parent_strs = [os.path.normpath(str(p.parent)) for p in audio_paths]
    try:
        common_dir = Path(os.path.commonpath(parent_strs))
    except ValueError:
        return root_dir

    if is_path_within_root(common_dir, root_dir):
        return common_dir
    return root_dir


def build_m3u_lines(playlist_dir: Path, audio_paths: Sequence[Path]) -> tuple[str, ...]:
    """Строит относительные POSIX-пути (через '/') для каждой строки .m3u."""
    base_str = os.path.normpath(str(playlist_dir))
    lines: list[str] = []
    for audio_path in audio_paths:
        rel_line = os.path.relpath(os.path.normpath(str(audio_path)), start=base_str)
        lines.append(rel_line.replace("\\", "/"))
    return tuple(lines)


def render_m3u_content(lines: Sequence[str]) -> str:
    """Собирает итоговый текст плейлиста в формате UTF-8 LF без лишнего мусора."""
    if not lines:
        raise ValidationError("Список треков пуст.")
    return "\n".join(lines) + "\n"


def estimate_total_duration(
    durations_sec: Sequence[float],
    gap_sec: float = 0.0,
) -> tuple[float, float]:
    """
    Считает (чистая_музыка_сек, с_учётом_пауз_сек) для контроля заполнения кассеты.
    """
    clean_durations = [max(0.0, float(d or 0.0)) for d in durations_sec]
    pure_sec = sum(clean_durations)
    gap = max(0.0, float(gap_sec or 0.0))
    gaps_total = max(0, len(clean_durations) - 1) * gap
    return round(pure_sec, 2), round(pure_sec + gaps_total, 2)