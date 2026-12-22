# backend/application/use_cases/builder.py
"""Сценарии конструктора кассет: импорт make_m3u.py, парсинг/матчинг и сохранение .m3u."""

from __future__ import annotations

import os.path
from collections.abc import Collection, Sequence
from pathlib import Path

from backend.application.ports import (
    AudioScannerPort,
    ImportedMakeM3U,
    LegacyMakeM3UPort,
    M3UWriterPort,
    MusicRootPort,
    ParseAndMatchResult,
)
from backend.domain.errors import NotFoundError, ValidationError
from backend.domain.m3u_rules import (
    DEFAULT_AUDIO_EXTENSIONS,
    build_m3u_lines,
    choose_save_directory,
    estimate_total_duration,
    render_m3u_content,
    sanitize_m3u_filename,
    validate_audio_extension,
)
from backend.domain.matcher import match_entries
from backend.domain.models import SavedPlaylist
from backend.domain.parser import parse_single_block
from backend.domain.text_norm import fmt_time


def format_tuples_text(rows: Sequence[tuple[str, ...]]) -> str:
    """Форматирует список кортежей в текст для поля редактора на фронтенде."""
    lines: list[str] = []
    for row in rows:
        escaped_items = (
            item.replace("\\", "\\\\").replace('"', '\\"') for item in row
        )
        quoted = ", ".join(f'"{item}"' for item in escaped_items)
        lines.append(f"({quoted}),")
    return "\n".join(lines)


class ImportFromMakeM3U:
    """Читает стороны A/B из старого скрипта make_m3u.py без выполнения кода."""

    def __init__(self, legacy_make_m3u: LegacyMakeM3UPort) -> None:
        self._legacy = legacy_make_m3u

    def execute(self) -> ImportedMakeM3U:
        data = self._legacy.read_data()
        if not data.exists:
            raise NotFoundError("Файл make_m3u.py не найден.")
        return ImportedMakeM3U(
            default_root=data.default_root,
            rel_from_root=data.rel_from_root,
            text_a=format_tuples_text(data.side_a),
            text_b=format_tuples_text(data.side_b),
        )


class ParseAndMatchTracklist:
    """Разбирает вставленные списки A/B и сопоставляет их с реальными файлами папки."""

    def __init__(self, roots: MusicRootPort, scanner: AudioScannerPort) -> None:
        self._roots = roots
        self._scanner = scanner

    def execute(
        self,
        raw_root: str,
        rel: str,
        text_a: str = "",
        text_b: str = "",
    ) -> ParseAndMatchResult:
        root_path = self._roots.resolve_root(raw_root)
        target = self._roots.resolve_subdir(root_path, rel)
        scanned = self._scanner.scan_directory(root_path, target, force=False)

        detected_split = False
        split_text_a: str | None = None
        split_text_b: str | None = None

        # Если пользователь вставил весь список (включая SIDE A / SIDE B) только в поле A,
        # автоматически раскладываем его по обеим сторонам.
        if text_a.strip() and not text_b.strip():
            parsed = parse_single_block(text_a)
            a_entries = parsed.side_a
            b_entries = parsed.side_b
            if parsed.was_split and parsed.side_b:
                detected_split = True
                split_text_a = "\n".join(entry.raw for entry in parsed.side_a)
                split_text_b = "\n".join(entry.raw for entry in parsed.side_b)
        else:
            parsed_a = parse_single_block(text_a)
            parsed_b = parse_single_block(text_b)
            a_entries = parsed_a.side_a + parsed_a.side_b
            b_entries = parsed_b.side_a + parsed_b.side_b

        matched_a = match_entries(a_entries, scanned.tracks, side_prefix="A")
        matched_b = match_entries(b_entries, scanned.tracks, side_prefix="B")

        return ParseAndMatchResult(
            side_a=matched_a,
            side_b=matched_b,
            detected_split=detected_split,
            split_text_a=split_text_a,
            split_text_b=split_text_b,
        )


class SaveM3USide:
    """
    Собирает и атомарно сохраняет чистый UTF-8 .m3u-файл для одной стороны кассеты.

    Порядок проверок:
      1. Валидация корня, целевой папки, непустого списка и имени `.m3u`.
      2. Проверка каждого аудиофайла (границы root, запрет симлинков, формат).
      3. Выбор папки сохранения (при необходимости — общая родительская, чтобы убрать `../`).
      4. Генерация относительных POSIX-строк и запись через M3UWriterPort.
      5. Расчёт суммарного времени (сначала из кэша сканера, при промахе — чтение с диска).
    """

    def __init__(
        self,
        roots: MusicRootPort,
        scanner: AudioScannerPort,
        writer: M3UWriterPort,
        *,
        allowed_extensions: Collection[str] = DEFAULT_AUDIO_EXTENSIONS,
    ) -> None:
        self._roots = roots
        self._scanner = scanner
        self._writer = writer
        self._allowed_extensions = frozenset(ext.lower() for ext in allowed_extensions)

    def execute(
        self,
        raw_root: str,
        rel: str,
        filename: str,
        track_rels: Sequence[str],
        *,
        tracks_from_root: bool = False,
        save_in_common_parent: bool = True,
        overwrite: bool = False,
    ) -> SavedPlaylist:
        root_path = self._roots.resolve_root(raw_root)
        target_dir = self._roots.resolve_subdir(root_path, rel)
        if not track_rels:
            raise ValidationError("Список треков пуст.")

        clean_filename = sanitize_m3u_filename(filename)
        base_dir = root_path if tracks_from_root else target_dir

        resolved_audio: list[tuple[Path, str]] = []
        for raw_item in track_rels:
            item_clean = (raw_item or "").strip().lstrip("/")
            if not item_clean:
                raise ValidationError("Пустой путь к аудиофайлу.")
            audio_path = self._roots.resolve_audio_file(root_path, base_dir, item_clean)
            validate_audio_extension(audio_path, self._allowed_extensions)
            rel_from_root = os.path.relpath(
                str(audio_path), start=str(root_path)
            ).replace("\\", "/")
            resolved_audio.append((audio_path, rel_from_root))

        audio_paths = [pair[0] for pair in resolved_audio]
        save_dir = choose_save_directory(
            root_path,
            target_dir,
            audio_paths,
            save_in_common_parent=save_in_common_parent,
        )
        lines = build_m3u_lines(save_dir, audio_paths)
        content = render_m3u_content(lines)

        out_path = self._writer.write_m3u(
            root_path,
            save_dir,
            clean_filename,
            content,
            overwrite=overwrite,
        )

        durations: list[float] = []
        for audio_path, rel_from_root in resolved_audio:
            dur = self._scanner.lookup_cached_duration(root_path, rel_from_root)
            if dur is None:
                dur = self._scanner.read_duration(audio_path)
            durations.append(float(dur or 0.0))

        total_sec, _ = estimate_total_duration(durations, gap_sec=0.0)
        norm_root = os.path.normpath(str(root_path))
        norm_save = os.path.normpath(str(save_dir))
        norm_target = os.path.normpath(str(target_dir))
        save_rel = (
            ""
            if norm_save == norm_root
            else os.path.relpath(norm_save, start=norm_root).replace("\\", "/")
        )

        return SavedPlaylist(
            path=str(out_path),
            filename=clean_filename,
            save_dir=str(save_dir),
            save_rel=save_rel,
            moved_to_common_parent=norm_save != norm_target,
            track_count=len(lines),
            total_sec=total_sec,
            total_duration=fmt_time(total_sec),
        )