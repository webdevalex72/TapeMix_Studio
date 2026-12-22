# backend/adapters/outbound/smb_scanner.py
"""
Адаптеры чтения медиатеки на диске / SMB:
  - `FilesystemFolderBrowser` — реализует `FolderBrowserPort`.
  - `SmbAudioScanner`         — реализует `AudioScannerPort` и `SingleFileScannerPort`
                                с потокобезопасным кэшем и TTL.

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
import unicodedata
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path

from backend.domain.errors import InfrastructureError, SecurityBoundaryError
from backend.domain.m3u_rules import is_path_within_root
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
        """Возвращает список подпапок и флаги наличия аудио, .cue и tracklists.json."""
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
    """Элемент TTL-кэша результатов сканирования директории."""

    expires_at: float
    result: LibraryScanResult


class SmbAudioScanner:
    """Сканирует аудиофайлы (папкой или по одному файлу) и кэширует метаданные в памяти."""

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

    def _build_track(
        self,
        root: Path,
        target: Path,
        audio_path: Path,
    ) -> tuple[Track, float] | None:
        """Читает теги одного файла и возвращает пару (Track, сырая длительность в секундах)."""
        try:
            meta = self._metadata_reader(audio_path)
        except OSError:
            return None
        if meta is None:
            return None

        current_dir = audio_path.parent
        rel_from_target = os.path.relpath(audio_path, start=target).replace(os.sep, "/")
        rel_from_root = os.path.relpath(audio_path, start=root).replace(os.sep, "/")
        rel_dir = os.path.relpath(current_dir, start=target).replace(os.sep, "/")
        if rel_dir == ".":
            rel_dir = ""

        disc_no = parse_track_no(meta.disc)
        track_no = parse_track_no(meta.track)
        album_label = meta.album or current_dir.name

        track = Track(
            id=rel_from_root,
            rel_from_target=rel_from_target,
            rel_from_root=rel_from_root,
            folder=current_dir.name,
            rel_dir=rel_dir,
            filename=audio_path.name,
            disc=disc_no,
            disc_raw=meta.disc,
            track=track_no,
            track_raw=meta.track,
            title=meta.title or audio_path.stem,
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
        return track, float(meta.duration_sec)

    def scan_directory(
        self,
        root: Path,
        target: Path,
        *,
        force: bool = False,
    ) -> LibraryScanResult:
        """Рекурсивно сканирует папку, строит сводку и обновляет потокобезопасный кэш."""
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
                built = self._build_track(root, target, af)
                if built is None:
                    continue
                track, raw_duration_sec = built

                albums_seen.add(track.rel_dir or track.album)
                if track.format:
                    formats_seen.add(track.format)
                total_sec += raw_duration_sec
                tracks.append(track)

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

    def scan_file(self, root: Path, audio_path: Path) -> Track | None:
        """
        Читает метаданные строго одного аудиофайла без обхода соседних файлов папки.
        Проверяет границы корня Music и запрещает симлинки (`SecurityBoundaryError`).
        """
        try:
            resolved_root = root.resolve(strict=False)
            resolved_audio = audio_path.resolve(strict=False)
        except OSError:
            return None

        if not is_path_within_root(resolved_audio, resolved_root):
            raise SecurityBoundaryError(
                f"Путь к аудиофайлу вне корневой папки: {audio_path.name}"
            )

        try:
            if audio_path.is_symlink():
                raise SecurityBoundaryError(
                    f"Чтение аудиофайла через симлинк запрещено: {audio_path.name}"
                )
        except OSError:
            return None

        if audio_path.name.startswith("._"):
            return None
        if audio_path.suffix.lower() not in self._audio_extensions:
            return None

        try:
            if not resolved_audio.is_file():
                return None
        except OSError:
            return None

        # Если родительская папка уже есть в горячем кэше, отдаём Track без чтения SMB.
        target_dir = resolved_audio.parent
        rel_from_root_nfc = unicodedata.normalize(
            "NFC",
            os.path.relpath(resolved_audio, start=resolved_root).replace(os.sep, "/"),
        )
        now = time.monotonic()
        if self._cache_ttl_sec > 0:
            with self._lock:
                entry = self._scan_cache.get(str(target_dir))
                if entry is not None and entry.expires_at > now:
                    for cached_track in entry.result.tracks:
                        if (
                            unicodedata.normalize("NFC", cached_track.rel_from_root)
                            == rel_from_root_nfc
                        ):
                            return cached_track

        built = self._build_track(resolved_root, target_dir, resolved_audio)
        if built is None:
            return None
        track, _ = built

        root_str = str(root)
        with self._lock:
            root_durations = self._duration_cache.setdefault(root_str, {})
            root_durations[track.rel_from_root] = float(track.duration_sec)

        return track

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