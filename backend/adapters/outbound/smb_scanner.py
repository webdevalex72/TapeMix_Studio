# backend/adapters/outbound/smb_scanner.py
"""
Адаптеры чтения медиатеки на диске / SMB:
  - `FilesystemFolderBrowser` — реализует `FolderBrowserPort`.
  - `SmbAudioScanner`         — реализует `AudioScannerPort` с потокобезопасным кэшем и TTL.

УЛУЧШЕНИЯ ОТНОСИТЕЛЬНО СТАРОГО `app.py`:
  1. Никакого глобального мутабельного словаря `_SCAN_CACHE`: кэш инкапсулирован и
     защищён `threading.Lock()` (FastAPI выполняет sync-эндпоинты в пуле потоков).
  2. Блокировка НЕ удерживается во время медленного обхода SMB — только на чтение/запись dict.
  3. Добавлен TTL кэша и O(1)-индекс кэшированных длительностей по ключу `(root, rel_from_root)`.
  4. Наружу возвращаются чистые неизменяемые `Track` без служебных полей `_n_*`.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path

from backend.domain.errors import InfrastructureError
from backend.domain.models import DirEntry, FolderListing, LibraryScanResult, Track
from backend.domain.text_norm import fmt_time, parse_track_no

from .legacy_export_tracklist import AudioMetadata


class FilesystemFolderBrowser:
    """Читает непосредственные подпапки и признаки контента одной директории."""

    def __init__(
        self,
        *,
        audio_extensions: Collection[str],
        skip_dirs: Collection[str],
    ) -> None:
        self._audio_extensions = frozenset(ext.lower() for ext in audio_extensions)
        self._skip_dirs = frozenset(name.lower() for name in skip_dirs)

    def list_folder(self, root: Path, target: Path) -> FolderListing:
        norm_rel = (
            ""
            if target == root
            else os.path.relpath(target, start=root).replace(os.sep, "/")
        )
        parent_rel: str | None = None
        if target != root:
            parent = target.parent
            parent_rel = (
                ""
                if parent == root
                else os.path.relpath(parent, start=root).replace(os.sep, "/")
            )

        dirs: list[DirEntry] = []
        has_audio = False
        has_cue = False
        has_json = False

        try:
            entries = sorted(target.iterdir(), key=lambda p: p.name.lower())
        except OSError as exc:
            raise InfrastructureError(f"Ошибка чтения каталога: {exc}") from exc

        for entry in entries:
            if entry.name.startswith("._"):
                continue
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir():
                    if entry.name.lower() in self._skip_dirs:
                        continue
                    d_rel = os.path.relpath(entry, start=root).replace(os.sep, "/")
                    dirs.append(DirEntry(name=entry.name, rel=d_rel))
                elif entry.is_file():
                    ext = entry.suffix.lower()
                    if ext in self._audio_extensions:
                        has_audio = True
                    elif ext == ".cue":
                        has_cue = True
                    elif entry.name.lower() == "tracklists.json":
                        has_json = True
            except OSError:
                continue

        return FolderListing(
            root=str(root),
            rel=norm_rel,
            parent_rel=parent_rel,
            dirs=tuple(dirs),
            has_audio_files=has_audio,
            has_cue_files=has_cue,
            has_tracklists_json=has_json,
        )


@dataclass(frozen=True)
class _CacheEntry:
    expires_at: float
    result: LibraryScanResult


class SmbAudioScanner:
    """Сканирует аудиофайлы в папке подборки и кэширует метаданные в памяти."""

    def __init__(
        self,
        metadata_reader: Callable[[Path], AudioMetadata | None],
        *,
        audio_extensions: Collection[str],
        skip_dirs: Collection[str],
        cache_ttl_sec: float = 300.0,
    ) -> None:
        self._metadata_reader = metadata_reader
        self._audio_extensions = frozenset(ext.lower() for ext in audio_extensions)
        self._skip_dirs = frozenset(name.lower() for name in skip_dirs)
        self._cache_ttl_sec = max(0.0, float(cache_ttl_sec))
        self._lock = threading.Lock()
        self._scan_cache: dict[str, _CacheEntry] = {}
        self._duration_cache: dict[str, dict[str, float]] = {}

    def invalidate(self, target: Path | None = None) -> None:
        """Сбрасывает кэш для одной папки или полностью."""
        with self._lock:
            if target is None:
                self._scan_cache.clear()
                self._duration_cache.clear()
            else:
                self._scan_cache.pop(str(target), None)

    def scan_directory(
        self,
        root: Path,
        target: Path,
        *,
        force: bool = False,
    ) -> LibraryScanResult:
        cache_key = str(target)
        now = time.monotonic()

        if not force and self._cache_ttl_sec > 0:
            with self._lock:
                entry = self._scan_cache.get(cache_key)
                if entry is not None and entry.expires_at > now:
                    res = entry.result
                    return LibraryScanResult(
                        root=res.root,
                        target_dir=res.target_dir,
                        rel=res.rel,
                        track_count=res.track_count,
                        album_count=res.album_count,
                        total_sec=res.total_sec,
                        total_duration=res.total_duration,
                        formats=res.formats,
                        cue_only_dirs=res.cue_only_dirs,
                        tracks=res.tracks,
                        cached=True,
                    )

        tracks: list[Track] = []
        cue_only_dirs: list[str] = []
        albums_seen: set[str] = set()
        formats_seen: set[str] = set()
        total_sec = 0.0

        for dirpath, dirnames, filenames in os.walk(target, followlinks=False):
            dirnames[:] = sorted(
                (d for d in dirnames if d.lower() not in self._skip_dirs),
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
                elif ext in self._audio_extensions:
                    candidate = current_dir / fname
                    try:
                        if not candidate.is_symlink() and candidate.is_file():
                            audio_files.append(candidate)
                    except OSError:
                        continue

            if has_cue and len(audio_files) <= 2 and current_dir != target:
                cue_only_dirs.append(
                    str(current_dir.relative_to(target)).replace(os.sep, "/")
                )

            for af in audio_files:
                try:
                    meta = self._metadata_reader(af)
                except OSError:
                    continue
                if meta is None:
                    continue

                rel_from_target = os.path.relpath(af, start=target).replace(os.sep, "/")
                rel_from_root = os.path.relpath(af, start=root).replace(os.sep, "/")
                rel_dir = os.path.relpath(current_dir, start=target).replace(os.sep, "/")
                if rel_dir == ".":
                    rel_dir = ""

                disc_no = parse_track_no(meta.disc)
                track_no = parse_track_no(meta.track)
                album_label = meta.album or current_dir.name
                albums_seen.add(rel_dir or album_label)
                if meta.format:
                    formats_seen.add(meta.format)
                total_sec += meta.duration_sec

                tracks.append(
                    Track(
                        id=rel_from_root,
                        rel_from_target=rel_from_target,
                        rel_from_root=rel_from_root,
                        folder=current_dir.name,
                        rel_dir=rel_dir,
                        filename=af.name,
                        disc=disc_no,
                        disc_raw=meta.disc,
                        track=track_no,
                        track_raw=meta.track,
                        title=meta.title or af.stem,
                        artist=meta.artist or meta.album_artist,
                        album=album_label,
                        year=meta.year,
                        duration_sec=round(meta.duration_sec, 2),
                        duration=fmt_time(meta.duration_sec),
                        format=meta.format,
                        bitrate_kbps=meta.bitrate_kbps,
                        sample_rate=meta.sample_rate,
                        bit_depth=meta.bit_depth,
                    )
                )

        tracks.sort(
            key=lambda t: (
                t.year or "9999",
                t.rel_dir.lower(),
                t.disc if t.disc is not None else 999,
                t.track if t.track is not None else 999,
                t.filename.lower(),
            )
        )

        result = LibraryScanResult(
            root=str(root),
            target_dir=str(target),
            rel=(
                ""
                if target == root
                else os.path.relpath(target, start=root).replace(os.sep, "/")
            ),
            track_count=len(tracks),
            album_count=len(albums_seen),
            total_sec=round(total_sec, 2),
            total_duration=fmt_time(total_sec),
            formats=tuple(sorted(formats_seen)),
            cue_only_dirs=tuple(cue_only_dirs),
            tracks=tuple(tracks),
            cached=False,
        )

        root_str = str(root)
        with self._lock:
            if self._cache_ttl_sec > 0:
                self._scan_cache[cache_key] = _CacheEntry(
                    expires_at=time.monotonic() + self._cache_ttl_sec,
                    result=result,
                )
            root_durations = self._duration_cache.setdefault(root_str, {})
            for tr in result.tracks:
                root_durations[tr.rel_from_root] = float(tr.duration_sec)

        return result

    def lookup_cached_duration(self, root: Path, rel_from_root: str) -> float | None:
        """Возвращает длительность трека из кэша (O(1)) строго в рамках указанного root."""
        with self._lock:
            root_durations = self._duration_cache.get(str(root))
            if not root_durations:
                return None
            return root_durations.get(rel_from_root)

    def read_duration(self, audio_path: Path) -> float:
        """Читает длительность одного файла напрямую с диска (0.0 при ошибке/отсутствии тега)."""
        try:
            meta = self._metadata_reader(audio_path)
        except OSError:
            return 0.0
        return float(meta.duration_sec) if meta is not None else 0.0