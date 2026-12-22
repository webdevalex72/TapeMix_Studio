# backend/domain/text_norm.py
"""
Чистые функции нормализации текста, разбора номеров треков и форматирования времени.

ЧТО ЗНАЧИТ «ЧИСТАЯ ФУНКЦИЯ» (Pure Function):
  1. При одних и тех же аргументах всегда возвращает один и тот же результат.
  2. Ничего не меняет снаружи (не трогает файлы, БД, глобальные переменные, сеть).

Именно поэтому такие функции легче всего читать, переиспользовать и тестировать.
Обрати внимание: здесь НЕТ функции `strip_mount_prefix("/Volumes/MediaServer-1/Music/...")`.
Это сделано осознанно: знание о том, как macOS монтирует шару Keenetic, — деталь адаптера
`legacy_make_m3u.py`, а не бизнес-правило.
"""

from __future__ import annotations

import re
import unicodedata


def norm_loose(value: str | None) -> str:
    """
    Мягкая нормализация строки для сравнения названий и альбомов.

    Приводит юникод к NFC (важно для macOS, где «й» и «ё» часто хранятся в NFD!),
    опускает регистр, унифицирует кавычки/апострофы/тире и схлопывает лишние пробелы.
    """
    s = unicodedata.normalize("NFC", value or "").lower()
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("`", "'")
    s = s.replace("\u2013", "-").replace("\u2014", "-")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def norm_compact(value: str | None) -> str:
    """
    Жёсткая нормализация: оставляем только буквы (латиница + кириллица) и цифры.
    Помогает находить совпадения даже при разной пунктуации:
    "I Can't Change" == "I Cant Change".
    """
    return re.sub(r"[^a-zа-яё0-9]+", "", norm_loose(value))


def strip_trailing_duration(value: str) -> tuple[str, str]:
    """
    Отрезает длительность в конце строки и возвращает (очищенный_текст, время).

    Примеры:
      "Always You — 2:53"      -> ("Always You", "2:53")
      "Long Suite (12:04)"     -> ("Long Suite", "12:04")
      "Track Without Duration" -> ("Track Without Duration", "")
    """
    m = re.search(
        r"(?:\s+[—–-]\s+|\s*[—–]\s*|\s+)(?:\(\s*)?(\d{1,2}:\d{2}(?::\d{2})?)(?:\s*\))?\s*$",
        value,
    )
    if m:
        return value[: m.start()].strip(), m.group(1)
    return value.strip(), ""


def parse_disc_track(raw: str | None) -> tuple[int | None, int | None]:
    """
    Разбирает номер диска и трека из строк вида '04', '4/12', '1-01', '2.03', '1-04/12'.
    Возвращает (disc_no, track_no).

    ВАЖНО: слэш '/' НЕ считается разделителем «диск-трек», потому что в аудиотегах
    запись '4/12' означает «трек 4 из 12».
    """
    s = (raw or "").strip()
    if not s:
        return None, None
    m = re.match(r"^(\d+)\s*[-.]\s*(\d+)(?:\s*/\s*\d+)?$", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.match(r"^(\d+)(?:\s*/\s*\d+)?$", s)
    if m:
        return None, int(m.group(1))
    return None, None


def parse_track_no(raw: str | int | None) -> int | None:
    """
    Извлекает одно целое число из тега номера трека или диска ('04', '4/12', 4 -> 4).

    Раньше app.py тянул эту крошечную функцию из легаси-скрипта `make_m3u.py`.
    Теперь она живёт в домене, и ядро больше не зависит от старого скрипта.
    """
    if raw is None:
        return None
    if isinstance(raw, int):
        return raw
    s = str(raw).strip()
    if not s:
        return None
    m = re.match(r"^(\d+)", s)
    return int(m.group(1)) if m else None


def fmt_time(seconds: float | None) -> str:
    """
    Форматирует длительность в секундах как 'M:SS' или 'H:MM:SS'.

    Своя реализация в домене нужна, чтобы не импортировать `export_tracklist.fmt_time`
    (который в свою очередь тащит зависимость от `mutagen`).
    """
    total = max(0, int(round(seconds or 0.0)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"