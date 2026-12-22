# backend/adapters/outbound/legacy_export_tracklist.py
"""
Антикоррупционный адаптер (ACL) вокруг легаси-скрипта `export_tracklist.py`.

Прячет зависимость от `mutagen` и формата словарей старого скрипта за строгой
структурой `AudioMetadata` и портом `TracklistExporterPort`.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.application.ports import TracklistExportResult
from backend.domain.errors import InfrastructureError, NotFoundError

from .legacy_clean_playlists import load_legacy_module


@dataclass(frozen=True)
class AudioMetadata:
    """Типизированный снимок тегов и технических параметров одного аудиофайла."""

    title: str
    artist: str
    album_artist: str
    album: str
    year: str
    disc: str
    track: str
    format: str
    duration_sec: float
    bitrate_kbps: int | None = None
    sample_rate: int | None = None
    bit_depth: int | None = None


def load_export_tracklist_helpers(
    base_dir: Path,
) -> tuple[frozenset[str], Callable[[Path], AudioMetadata | None]]:
    """
    Загружает из `export_tracklist.py` множество аудиорасширений и функцию чтения тегов,
    оборачивая её в безопасный конвертер -> `AudioMetadata`.
    """
    et: Any = load_legacy_module("export_tracklist", base_dir / "export_tracklist.py")
    audio_exts = frozenset(str(ext).lower() for ext in et.AUDIO_EXTS)

    def read_metadata(audio_path: Path) -> AudioMetadata | None:
        raw = et.read_audio_file(audio_path)
        if not raw:
            return None
        meta, tech, duration_sec = raw
        return AudioMetadata(
            title=str(meta.get("title") or ""),
            artist=str(meta.get("artist") or ""),
            album_artist=str(meta.get("album_artist") or ""),
            album=str(meta.get("album") or ""),
            year=str(meta.get("year") or ""),
            disc=str(meta.get("disc") or ""),
            track=str(meta.get("track") or ""),
            format=str(tech.get("format") or ""),
            duration_sec=float(duration_sec or 0.0),
            bitrate_kbps=tech.get("bitrate_kbps"),
            sample_rate=tech.get("sample_rate"),
            bit_depth=tech.get("bit_depth"),
        )

    return audio_exts, read_metadata


class LegacyTracklistExporter:
    """Реализует `TracklistExporterPort` запуском `export_tracklist.py` в подпроцессе."""

    def __init__(self, base_dir: Path) -> None:
        self._base_dir = base_dir
        self._script_path = base_dir / "export_tracklist.py"

    def export(self, target: Path) -> TracklistExportResult:
        if not self._script_path.is_file():
            raise NotFoundError("Скрипт export_tracklist.py не найден.")

        try:
            proc = subprocess.run(
                [sys.executable, str(self._script_path), str(target)],
                cwd=str(self._base_dir),
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as exc:
            raise InfrastructureError(
                f"Не удалось запустить export_tracklist.py: {exc}"
            ) from exc

        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "Ошибка export_tracklist.py").strip()
            raise InfrastructureError(detail)

        json_path = self._base_dir / "tracklists.json"
        md_path = self._base_dir / "tracklists.md"
        try:
            md_text = md_path.read_text(encoding="utf-8") if md_path.is_file() else ""
        except OSError as exc:
            raise InfrastructureError(
                f"Экспорт завершён, но не удалось прочитать tracklists.md: {exc}"
            ) from exc

        return TracklistExportResult(
            stdout=proc.stdout.strip(),
            stderr=proc.stderr.strip(),
            json_path=str(json_path),
            md_path=str(md_path),
            md_text=md_text,
        )