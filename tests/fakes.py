# tests/fakes.py
"""
In-memory реализации портов (`backend/application/ports.py`) для быстрых unit-тестов.

Позволяют проверять сценарии Use Cases без реального SMB-диска, SQLite и FastAPI.
"""

from __future__ import annotations

import os.path
from collections.abc import Sequence
from pathlib import Path

from backend.application.ports import (
    LegacyMakeM3UData,
    PlaylistDeleteOutcome,
    PlaylistPreviewResult,
    PlaylistScanResult,
)
from backend.domain.errors import ConflictError, NotFoundError, SecurityBoundaryError, ValidationError
from backend.domain.m3u_rules import is_path_within_root
from backend.domain.models import CatalogStatus, CatalogTrack, LibraryScanResult, Track
from backend.domain.text_norm import fmt_time


class FakeMusicRootPort:
    """Модель файловой системы в памяти с проверками границ root и симлинков."""

    def __init__(
        self,
        roots: Sequence[str] = ("/Music",),
        dirs: Sequence[str] = ("/Music",),
        files: Sequence[str] = (),
        symlinks: Sequence[str] = (),
    ) -> None:
        self.roots = tuple(roots)
        self.dirs = {os.path.normpath(d) for d in dirs}
        self.files = {os.path.normpath(f) for f in files}
        self.symlinks = {os.path.normpath(s) for s in symlinks}

    def detect_roots(self) -> tuple[str, ...]:
        return self.roots

    def resolve_root(self, raw_root: str) -> Path:
        norm = os.path.normpath(raw_root.strip()) if raw_root.strip() else ""
        if not norm or norm not in self.dirs:
            raise ValidationError(f"Папка Music не найдена: {raw_root}")
        return Path(norm)

    def resolve_subdir(self, root: Path, rel: str) -> Path:
        rel_clean = (rel or "").strip().lstrip("/")
        target = Path(os.path.normpath(str(root / rel_clean))) if rel_clean else root
        if not is_path_within_root(target, root):
            raise SecurityBoundaryError("Доступ за пределами корневой папки запрещён.")
        if os.path.normpath(str(target)) not in self.dirs:
            raise NotFoundError(f"Папка не найдена: {rel_clean or root}")
        return target

    def resolve_audio_file(self, root: Path, base_dir: Path, rel_item: str) -> Path:
        candidate = Path(os.path.normpath(str(base_dir / rel_item)))
        if not is_path_within_root(candidate, root):
            raise SecurityBoundaryError(f"Путь к аудиофайлу вне корневой папки: {rel_item}")
        norm = os.path.normpath(str(candidate))
        if norm in self.symlinks or norm not in self.files:
            raise ValidationError(f"Аудиофайл не найден: {rel_item}")
        return candidate


class FakeAudioScannerPort:
    """Хранит заранее заданные треки, кэш длительностей и резервные длительности с диска."""

    def __init__(
        self,
        tracks_by_dir: dict[str, Sequence[Track]] | None = None,
        cached_durations: dict[tuple[str, str], float] | None = None,
        disk_durations: dict[str, float] | None = None,
    ) -> None:
        self.tracks_by_dir = {
            os.path.normpath(k): tuple(v) for k, v in (tracks_by_dir or {}).items()
        }
        self.cached_durations = dict(cached_durations or {})
        self.disk_durations = {
            os.path.normpath(k): float(v) for k, v in (disk_durations or {}).items()
        }
        self.read_calls: list[str] = []

    def scan_directory(
        self,
        root: Path,
        target: Path,
        *,
        force: bool = False,
    ) -> LibraryScanResult:
        norm_target = os.path.normpath(str(target))
        norm_root = os.path.normpath(str(root))
        tracks = self.tracks_by_dir.get(norm_target, ())
        total_sec = round(sum(t.duration_sec for t in tracks), 2)
        rel = (
            ""
            if norm_target == norm_root
            else os.path.relpath(norm_target, start=norm_root).replace("\\", "/")
        )
        albums = {t.rel_dir or t.album for t in tracks}
        formats = tuple(sorted({t.format for t in tracks if t.format}))
        return LibraryScanResult(
            root=norm_root,
            target_dir=norm_target,
            rel=rel,
            track_count=len(tracks),
            album_count=len(albums),
            total_sec=total_sec,
            total_duration=fmt_time(total_sec),
            formats=formats,
            cue_only_dirs=(),
            tracks=tracks,
            cached=not force and bool(tracks),
        )

    def lookup_cached_duration(self, root: Path, rel_from_root: str) -> float | None:
        return self.cached_durations.get((os.path.normpath(str(root)), rel_from_root))

    def read_duration(self, audio_path: Path) -> float:
        norm = os.path.normpath(str(audio_path))
        self.read_calls.append(norm)
        return self.disk_durations.get(norm, 0.0)


class FakeM3UWriterPort:
    """Записывает .m3u в словарь в памяти вместо реального диска."""

    def __init__(
        self,
        existing_files: dict[str, str] | None = None,
        symlinks: Sequence[str] = (),
    ) -> None:
        self.written: dict[str, str] = {
            os.path.normpath(k): v for k, v in (existing_files or {}).items()
        }
        self.symlinks = {os.path.normpath(s) for s in symlinks}

    def write_m3u(
        self,
        root: Path,
        save_dir: Path,
        filename: str,
        content: str,
        *,
        overwrite: bool = False,
    ) -> Path:
        out_path = Path(os.path.normpath(str(save_dir / filename)))
        if not is_path_within_root(out_path, root):
            raise SecurityBoundaryError("Недопустимый путь сохранения.")
        norm = os.path.normpath(str(out_path))
        if norm in self.symlinks:
            raise SecurityBoundaryError(f"Нельзя перезаписать симлинк «{filename}».")
        if norm in self.written and not overwrite:
            raise ConflictError(
                f"Файл «{filename}» уже существует в «{save_dir}». Подтвердите перезапись."
            )
        self.written[norm] = content
        return out_path


class FakeLegacyMakeM3UPort:
    """Заглушка чтения make_m3u.py."""

    def __init__(self, data: LegacyMakeM3UData) -> None:
        self._data = data

    def read_data(self) -> LegacyMakeM3UData:
        return self._data


class FakeCatalogRepositoryPort:
    """Простой поиск по списку CatalogTrack в памяти."""

    def __init__(self, tracks: Sequence[CatalogTrack] = ()) -> None:
        self.tracks = tuple(tracks)

    def get_status(self) -> CatalogStatus:
        return CatalogStatus(
            available=True,
            path="in-memory.db",
            artists=len({t.artist for t in self.tracks}),
            releases=len({t.release_id for t in self.tracks}),
            tracks=len(self.tracks),
            categories=tuple(sorted({c for t in self.tracks for c in t.categories})),
        )

    def search(
        self,
        query: str,
        *,
        category: str = "",
        hires_only: bool = False,
        limit: int = 50,
    ) -> tuple[CatalogTrack, ...]:
        q_tokens = [tok.lower() for tok in query.split() if tok.strip()]
        matches: list[CatalogTrack] = []
        for tr in self.tracks:
            hay = f"{tr.artist} {tr.album} {tr.title} {tr.year}".lower()
            if q_tokens and not all(tok in hay for tok in q_tokens):
                continue
            if category and category.upper() not in {c.upper() for c in tr.categories}:
                continue
            if hires_only and not ((tr.bit_depth or 0) >= 24 or "DSD" in tr.format):
                continue
            matches.append(tr)
            if len(matches) >= limit:
                break
        return tuple(matches)


class FakeReleaseDirLocatorPort:
    """Карта подсказок rel_path/folder -> относительный путь релиза."""

    def __init__(self, by_rel: dict[str, str] | None = None, by_folder: dict[str, str] | None = None) -> None:
        self.by_rel = dict(by_rel or {})
        self.by_folder = {k.lower(): v for k, v in (by_folder or {}).items()}

    def find_release_dir(
        self,
        root: Path,
        *,
        rel_path: str = "",
        folder: str = "",
    ) -> str | None:
        if rel_path and rel_path in self.by_rel:
            return self.by_rel[rel_path]
        if folder and folder.lower() in self.by_folder:
            return self.by_folder[folder.lower()]
        return None


class FakePlaylistRepositoryPort:
    """Хранит результаты удаления и имитирует поведение clean_playlists.py."""

    def __init__(self, outcomes: dict[str, PlaylistDeleteOutcome] | None = None) -> None:
        self.outcomes = dict(outcomes or {})
        self.deleted_calls: list[str] = []

    def default_extensions(self) -> tuple[str, ...]:
        return (".m3u", ".m3u8", ".pls")

    def normalize_extensions(self, raw_extensions: Sequence[str] | None) -> frozenset[str]:
        if raw_extensions is None:
            return frozenset(self.default_extensions())
        return frozenset(e.strip().lower() for e in raw_extensions if e.strip())

    def scan(self, root: Path, scan_dir: Path, extensions: frozenset[str]) -> PlaylistScanResult:
        return PlaylistScanResult(
            scan_dir=str(scan_dir),
            rel="",
            count=0,
            total_bytes=0,
            total_size="0 Б",
            items=(),
        )

    def preview(self, root: Path, rel_path: str) -> PlaylistPreviewResult:
        return PlaylistPreviewResult(
            rel_path=rel_path,
            name=Path(rel_path).name,
            content="01.flac\n",
            truncated=False,
            size="8 Б",
            entry_count=1,
        )

    def delete_one(self, root: Path, rel_path: str) -> PlaylistDeleteOutcome:
        self.deleted_calls.append(rel_path)
        return self.outcomes.get(rel_path, PlaylistDeleteOutcome(ok=True, sidecar_deleted=False))