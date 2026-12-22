# backend/application/use_cases/library.py
"""Сценарии работы с медиатекой: выбор корня, обзор папок, сканирование, экспорт."""

from __future__ import annotations

from backend.application.ports import (
    AudioScannerPort,
    FolderBrowserPort,
    MusicRootPort,
    TracklistExporterPort,
    TracklistExportResult,
)
from backend.domain.models import FolderListing, LibraryScanResult


class ListRoots:
    """Возвращает существующие корневые папки Music на текущей машине."""

    def __init__(self, roots: MusicRootPort) -> None:
        self._roots = roots

    def execute(self) -> tuple[str, ...]:
        return self._roots.detect_roots()


class BrowseFolder:
    """Читает подпапки и признаки контента внутри указанной директории Music."""

    def __init__(self, roots: MusicRootPort, browser: FolderBrowserPort) -> None:
        self._roots = roots
        self._browser = browser

    def execute(self, raw_root: str, rel: str = "") -> FolderListing:
        root_path = self._roots.resolve_root(raw_root)
        target = self._roots.resolve_subdir(root_path, rel)
        return self._browser.list_folder(root_path, target)


class ScanLibrary:
    """Сканирует аудиофайлы в выбранной папке подборки (с учётом кэша)."""

    def __init__(self, roots: MusicRootPort, scanner: AudioScannerPort) -> None:
        self._roots = roots
        self._scanner = scanner

    def execute(
        self,
        raw_root: str,
        rel: str = "",
        *,
        force: bool = False,
    ) -> LibraryScanResult:
        root_path = self._roots.resolve_root(raw_root)
        target = self._roots.resolve_subdir(root_path, rel)
        return self._scanner.scan_directory(root_path, target, force=force)


class ExportTracklist:
    """Запускает выгрузку tracklists.json и tracklists.md для выбранной папки."""

    def __init__(self, roots: MusicRootPort, exporter: TracklistExporterPort) -> None:
        self._roots = roots
        self._exporter = exporter

    def execute(self, raw_root: str, rel: str = "") -> TracklistExportResult:
        root_path = self._roots.resolve_root(raw_root)
        target = self._roots.resolve_subdir(root_path, rel)
        return self._exporter.export(target)