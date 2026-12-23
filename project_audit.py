#!/usr/bin/env python3
"""Построение точной карты проекта и безопасная очистка лишних файлов.

Примеры:
  python3 project_audit.py
  python3 project_audit.py --output PROJECT_MAP.md --json project_map.json
  python3 project_audit.py --clean-junk
  python3 project_audit.py --clean-review
"""

from __future__ import annotations

import argparse
import ast
from dataclasses import asdict, dataclass
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unicodedata

# Тяжёлые или служебные каталоги: в дерево целиком не разворачиваются,
# но их размер и число файлов фиксируются в сводке.
SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "env",
        "node_modules",
        ".idea",
        ".vscode",
        ".cleanup_backup",
        ".Spotlight-V100",
        ".Trashes",
        ".fseventsd",
    }
)

# Каталоги кэша (безопасный мусор).
JUNK_DIRS: frozenset[str] = frozenset(
    {
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".pyrefly_cache",
        "htmlcov",
    }
)

# Файлы ОС и временного кэша (безопасный мусор).
JUNK_FILE_NAMES: frozenset[str] = frozenset(
    {
        ".DS_Store",
        "Thumbs.db",
        "desktop.ini",
        ".coverage",
    }
)
JUNK_FILE_SUFFIXES: tuple[str, ...] = (".pyc", ".pyo", ".pyd", ".swp", ".swo", ".tmp")

# Защищённые каталоги и файлы (никогда не предлагаются к удалению).
PROTECTED_DIRS: frozenset[str] = frozenset({"json_lists"})
PROTECTED_FILE_NAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".env.example",
        ".gitignore",
        ".gitattributes",
        "pyproject.toml",
        "ruff.toml",
        "pyrefly.toml",
        "uv.lock",
        "Makefile",
        "music_catalog.db",
        "music_catalog.db-wal",
        "music_catalog.db-shm",
        ".dlna_files.db",
        ".dlna_files.db-wal",
        ".dlna_files.db-shm",
    }
)
PROTECTED_PREFIXES: tuple[str, ...] = (
    "music_catalog.db",
    ".dlna_files.db",
    "requirements",
    "readme",
)

# Точки входа и стандартные файлы, которые не считаются «осиротевшими».
ENTRYPOINT_NAMES: frozenset[str] = frozenset(
    {
        "main.py",
        "app.py",
        "server.py",
        "asgi.py",
        "wsgi.py",
        "cli.py",
        "conftest.py",
        "__init__.py",
        "__main__.py",
        "index.html",
    }
)

TEXT_SUFFIXES: frozenset[str] = frozenset(
    {
        ".py",
        ".js",
        ".mjs",
        ".cjs",
        ".ts",
        ".jsx",
        ".tsx",
        ".html",
        ".htm",
        ".css",
        ".json",
        ".toml",
        ".yml",
        ".yaml",
        ".ini",
        ".cfg",
        ".sh",
        ".md",
        ".txt",
        ".sql",
    }
)
SOURCE_CODE_SUFFIXES: frozenset[str] = frozenset(
    {".py", ".js", ".mjs", ".cjs", ".ts", ".html", ".htm", ".css"}
)
CONFIG_REF_SUFFIXES: frozenset[str] = frozenset(
    {".py", ".js", ".mjs", ".cjs", ".ts", ".html", ".htm", ".css", ".sh", ".toml", ".yml", ".yaml", ".json"}
)
STATIC_MOUNT_ROOTS: tuple[str, ...] = (
    "",
    "static",
    "public",
    "frontend",
    "web",
    "assets",
    "app/static",
    "src/web",
    "src/static",
)

BACKUP_NAME_RE = re.compile(
    r"(?:_old|_bak|_backup|_copy|_tmp|_temp|_orig|_legacy|_deprecated"
    r"|_final|_new|_v\d+|_[2-9]|\scopy|\s\(\d+\))$",
    re.IGNORECASE,
)
MANUAL_BACKUP_SUFFIXES: frozenset[str] = frozenset({".bak", ".orig", ".old"})
JS_IMPORT_RE = re.compile(
    r"""(?:import|export)\s+(?:[^'"]*?\s+from\s+)?["']([^"']+)["']"""
    r"""|import\s*\(\s*["']([^"']+)["']\s*\)"""
)
HTML_ASSET_RE = re.compile(r"""(?:src|href)\s*=\s*["']([^"']+)["']""")
UVICORN_APP_RE = re.compile(r"""\b([a-zA-Z_][a-zA-Z0-9_.]*):[a-zA-Z_][a-zA-Z0-9_]*\b""")

MAX_TEXT_READ_BYTES = 2 * 1024 * 1024
GENERIC_NAMES: frozenset[str] = frozenset(
    {
        "utils.py",
        "helpers.py",
        "models.py",
        "schemas.py",
        "config.py",
        "settings.py",
        "routes.py",
        "api.py",
        "views.py",
        "types.py",
        "errors.py",
        "exceptions.py",
        "index.js",
        "app.js",
        "main.js",
        "api.js",
        "state.js",
        "ui.js",
        "style.css",
        "styles.css",
        "main.css",
    }
)


@dataclass(frozen=True)
class FileInfo:
    """Метаданные одного файла проекта."""

    rel_path: str
    size_bytes: int
    mtime: str
    lines: int | None
    git_status: str
    is_protected: bool
    is_junk: bool


@dataclass(frozen=True)
class SkippedDirInfo:
    """Сводка по пропущенному системному/тяжёлому или кэш-каталогу."""

    rel_path: str
    file_count: int
    total_bytes: int
    is_junk: bool


@dataclass(frozen=True)
class ReviewCandidate:
    """Файл или каталог, требующий ручного решения перед удалением."""

    rel_path: str
    kind: str  # "file" | "dir"
    size_bytes: int
    git_status: str
    reasons: list[str]


@dataclass(frozen=True)
class AuditResult:
    """Полный результат обхода проекта."""

    root: str
    generated_at: str
    has_git: bool
    files: list[FileInfo]
    skipped_dirs: list[SkippedDirInfo]
    junk_files: list[FileInfo]
    empty_dirs: list[str]
    review_candidates: list[ReviewCandidate]


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def format_size(num_bytes: int) -> str:
    """Человекочитаемый размер файла или каталога."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(size)} {unit}"
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{num_bytes} B"


def is_junk_file(path: Path) -> bool:
    """Проверяет, относится ли файл к безопасному кэшу или мусору ОС."""
    name = path.name
    if name in JUNK_FILE_NAMES or name.startswith("._") or name.endswith("~"):
        return True
    return path.suffix.lower() in JUNK_FILE_SUFFIXES


def is_protected_rel(rel_path: Path, excluded_abs: set[Path], root: Path) -> bool:
    """Проверяет, защищён ли путь от очистки."""
    if (root / rel_path).resolve() in excluded_abs:
        return True
    if rel_path.parts and rel_path.parts[0] in PROTECTED_DIRS:
        return True
    name_lower = rel_path.name.lower()
    if rel_path.name in PROTECTED_FILE_NAMES or name_lower in PROTECTED_FILE_NAMES:
        return True
    return any(name_lower.startswith(prefix) for prefix in PROTECTED_PREFIXES)


def measure_dir(directory: Path) -> tuple[int, int]:
    """Возвращает (число файлов, суммарный размер в байтах) без обхода симлинков."""
    file_count = 0
    total_bytes = 0
    for cur_root, dirnames, filenames in os.walk(directory, followlinks=False):
        dirnames[:] = [d for d in dirnames if not (Path(cur_root) / d).is_symlink()]
        for fname in filenames:
            fpath = Path(cur_root) / fname
            if fpath.is_symlink():
                continue
            try:
                total_bytes += fpath.stat().st_size
                file_count += 1
            except OSError:
                continue
    return file_count, total_bytes


def count_lines_if_text(path: Path, size_bytes: int) -> int | None:
    """Считает строки для текстовых файлов разумного размера."""
    if size_bytes > MAX_TEXT_READ_BYTES:
        return None
    if path.suffix.lower() not in TEXT_SUFFIXES and path.name != "Makefile":
        return None
    try:
        raw = path.read_bytes()
        if b"\x00" in raw[:4096]:
            return None
        return raw.count(b"\n") + (1 if raw and not raw.endswith(b"\n") else 0)
    except OSError:
        return None


def _run_git_ls(root: Path, args: list[str]) -> set[str]:
    res = subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0:
        return set()
    items = res.stdout.decode("utf-8", errors="replace").split("\x00")
    return {_nfc(item) for item in items if item}


def load_git_state(root: Path) -> tuple[bool, set[str], set[str]]:
    """Возвращает (есть_ли_git, tracked, untracked)."""
    try:
        check = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=root,
            capture_output=True,
            check=False,
        )
    except FileNotFoundError:
        return False, set(), set()
    if check.returncode != 0:
        return False, set(), set()
    tracked = _run_git_ls(root, ["ls-files", "-z"])
    untracked = _run_git_ls(root, ["ls-files", "--others", "--exclude-standard", "-z"])
    return True, tracked, untracked


def _resolve_py_target(
    candidate_rel: Path,
    known_files: set[str],
    root: Path,
) -> list[str]:
    found: list[str] = []
    for base in (root, root / "src"):
        for suffix in (".py", "/__init__.py"):
            full = (base / (candidate_rel.as_posix() + suffix)).resolve()
            if full.is_relative_to(root):
                rel_posix = _nfc(full.relative_to(root).as_posix())
                if rel_posix in known_files:
                    found.append(rel_posix)
    return found


def _collect_py_references(
    src_path: Path,
    text: str,
    root: Path,
    known_files: set[str],
) -> set[str]:
    refs: set[str] = set()
    try:
        tree = ast.parse(text, filename=str(src_path))
    except SyntaxError:
        return refs

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = Path(*alias.name.split("."))
                refs.update(_resolve_py_target(parts, known_files, root))
        elif isinstance(node, ast.ImportFrom):
            base_parts = node.module.split(".") if node.module else []
            if node.level > 0:
                anchor = src_path.parent
                for _ in range(node.level - 1):
                    anchor = anchor.parent
                target_dir = anchor.joinpath(*base_parts) if base_parts else anchor
                for ext in (".py", "/__init__.py"):
                    cand = (
                        target_dir.with_suffix(".py")
                        if ext == ".py" and base_parts
                        else target_dir / "__init__.py"
                    ).resolve()
                    if cand.is_relative_to(root):
                        rp = _nfc(cand.relative_to(root).as_posix())
                        if rp in known_files:
                            refs.add(rp)
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    for ext in (f"{alias.name}.py", f"{alias.name}/__init__.py"):
                        cand = (target_dir / ext).resolve()
                        if cand.is_relative_to(root):
                            rp = _nfc(cand.relative_to(root).as_posix())
                            if rp in known_files:
                                refs.add(rp)
            elif base_parts:
                mod_path = Path(*base_parts)
                refs.update(_resolve_py_target(mod_path, known_files, root))
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    sub_path = mod_path / alias.name
                    refs.update(_resolve_py_target(sub_path, known_files, root))
    return refs


def _resolve_asset_target(
    raw_ref: str,
    src_path: Path,
    root: Path,
    known_files: set[str],
) -> set[str]:
    cleaned = raw_ref.split("?", 1)[0].split("#", 1)[0].strip()
    if not cleaned or cleaned.startswith(("http://", "https://", "data:", "mailto:")):
        return set()
    found: set[str] = set()
    candidates: list[Path] = []
    if cleaned.startswith("/"):
        stripped = cleaned.lstrip("/")
        for mount in STATIC_MOUNT_ROOTS:
            base = root / mount if mount else root
            candidates.append(base / stripped)
    else:
        candidates.append(src_path.parent / cleaned)
        candidates.append(root / cleaned)

    for cand in candidates:
        for variant in (cand, cand.with_suffix(".js"), cand / "index.js"):
            try:
                resolved = variant.resolve()
            except OSError:
                continue
            if resolved.is_relative_to(root):
                rp = _nfc(resolved.relative_to(root).as_posix())
                if rp in known_files:
                    found.add(rp)
    return found


def find_referenced_files(root: Path, files: list[FileInfo]) -> set[str]:
    """Статический анализ ссылок (Python AST, ES-импорты, HTML src/href, строки)."""
    known_files = {f.rel_path for f in files}
    referenced: set[str] = set()
    corpus_by_file: dict[str, str] = {}

    for info in files:
        fpath = root / info.rel_path
        suffix = fpath.suffix.lower()
        if suffix not in CONFIG_REF_SUFFIXES and fpath.name != "Makefile":
            continue
        if info.size_bytes > MAX_TEXT_READ_BYTES:
            continue
        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        corpus_by_file[info.rel_path] = text

        if suffix == ".py":
            py_refs = _collect_py_references(fpath, text, root, known_files)
            referenced.update(r for r in py_refs if r != info.rel_path)

        if suffix in {".js", ".mjs", ".cjs", ".ts", ".html", ".htm"}:
            for match in JS_IMPORT_RE.finditer(text):
                raw = match.group(1) or match.group(2)
                if raw:
                    hits = _resolve_asset_target(raw, fpath, root, known_files)
                    referenced.update(r for r in hits if r != info.rel_path)

        if suffix in {".html", ".htm"}:
            for match in HTML_ASSET_RE.finditer(text):
                hits = _resolve_asset_target(match.group(1), fpath, root, known_files)
                referenced.update(r for r in hits if r != info.rel_path)

        for match in UVICORN_APP_RE.finditer(text):
            mod_path = Path(*match.group(1).split("."))
            hits = _resolve_py_target(mod_path, known_files, root)
            referenced.update(r for r in hits if r != info.rel_path)

    # Поиск упоминаний относительных путей и уникальных имён файлов в коде/конфигах.
    for target in files:
        if target.rel_path in referenced:
            continue
        t_path = Path(target.rel_path)
        if t_path.suffix.lower() not in SOURCE_CODE_SUFFIXES:
            continue
        needles = [target.rel_path]
        if t_path.name not in GENERIC_NAMES:
            needles.append(t_path.name)
        for src_rel, src_text in corpus_by_file.items():
            if src_rel == target.rel_path:
                continue
            if any(needle in src_text for needle in needles):
                referenced.add(target.rel_path)
                break

    return referenced


def _is_test_or_script(rel_path: Path) -> bool:
    name = rel_path.name
    if name in ENTRYPOINT_NAMES:
        return True
    if name.startswith("test_") or name.endswith("_test.py"):
        return True
    return bool(rel_path.parts and rel_path.parts[0] in {"tests", "test", "scripts"})


def scan_project(root: Path, excluded_abs: set[Path]) -> AuditResult:
    """Выполняет полный обход каталога и формирует AuditResult."""
    has_git, tracked, untracked = load_git_state(root)
    files: list[FileInfo] = []
    junk_files: list[FileInfo] = []
    skipped_dirs: list[SkippedDirInfo] = []

    for cur_root, dirnames, filenames in os.walk(
        root, topdown=True, followlinks=False
    ):
        cur = Path(cur_root)
        next_dirs: list[str] = []
        for dname in sorted(dirnames):
            dpath = cur / dname
            if dpath.is_symlink():
                continue
            rel_d = _nfc(dpath.relative_to(root).as_posix())
            if dname in SKIP_DIRS:
                cnt, sz = measure_dir(dpath)
                skipped_dirs.append(SkippedDirInfo(rel_d, cnt, sz, is_junk=False))
                continue
            if dname in JUNK_DIRS:
                cnt, sz = measure_dir(dpath)
                skipped_dirs.append(SkippedDirInfo(rel_d, cnt, sz, is_junk=True))
                continue
            next_dirs.append(dname)
        dirnames[:] = next_dirs

        for fname in sorted(filenames):
            fpath = cur / fname
            if fpath.is_symlink():
                continue
            rel = fpath.relative_to(root)
            rel_posix = _nfc(rel.as_posix())
            if fpath.resolve() in excluded_abs:
                continue
            try:
                st = fpath.stat()
            except OSError:
                continue
            mtime = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
            if has_git:
                if rel_posix in tracked:
                    git_status = "tracked"
                elif rel_posix in untracked:
                    git_status = "untracked"
                else:
                    git_status = "ignored"
            else:
                git_status = "no-git"

            junk = is_junk_file(fpath)
            protected = is_protected_rel(rel, excluded_abs, root)
            info = FileInfo(
                rel_path=rel_posix,
                size_bytes=st.st_size,
                mtime=mtime,
                lines=None if junk else count_lines_if_text(fpath, st.st_size),
                git_status=git_status,
                is_protected=protected,
                is_junk=junk,
            )
            if junk:
                junk_files.append(info)
            else:
                files.append(info)

    # Поиск строго пустых каталогов (снизу вверх).
    empty_set: set[Path] = set()
    for cur_root, dirnames, filenames in os.walk(
        root, topdown=False, followlinks=False
    ):
        cur = Path(cur_root)
        if cur == root:
            continue
        rel = cur.relative_to(root)
        if any(p in SKIP_DIRS or p in JUNK_DIRS for p in rel.parts):
            continue
        if rel.parts[0] in PROTECTED_DIRS:
            continue
        has_non_empty_child = any(
            (cur / d) not in empty_set and d not in JUNK_DIRS for d in dirnames
        )
        if not filenames and not has_non_empty_child:
            empty_set.add(cur)
    empty_dirs = sorted(_nfc(p.relative_to(root).as_posix()) for p in empty_set)

    # Кандидаты на ручную проверку.
    referenced = find_referenced_files(root, files)
    review_candidates: list[ReviewCandidate] = []
    for info in files:
        if info.is_protected:
            continue
        rel = Path(info.rel_path)
        reasons: list[str] = []
        if rel.suffix.lower() in MANUAL_BACKUP_SUFFIXES:
            reasons.append("ручной бэкап (.bak/.orig/.old)")
        elif BACKUP_NAME_RE.search(rel.stem):
            reasons.append("имя похоже на дубликат или старую версию")

        if info.size_bytes == 0 and rel.name not in {"__init__.py", ".gitkeep"}:
            reasons.append("пустой файл (0 B)")

        if (
            rel.suffix.lower() in SOURCE_CODE_SUFFIXES
            and not _is_test_or_script(rel)
            and info.rel_path not in referenced
        ):
            reasons.append("нет статических ссылок в коде/конфигах")

        if info.git_status == "untracked" and reasons:
            reasons.append("не отслеживается в Git")

        if reasons:
            review_candidates.append(
                ReviewCandidate(
                    rel_path=info.rel_path,
                    kind="file",
                    size_bytes=info.size_bytes,
                    git_status=info.git_status,
                    reasons=reasons,
                )
            )

    for empty_rel in empty_dirs:
        review_candidates.append(
            ReviewCandidate(
                rel_path=empty_rel,
                kind="dir",
                size_bytes=0,
                git_status="-",
                reasons=["пустой каталог"],
            )
        )

    return AuditResult(
        root=str(root),
        generated_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        has_git=has_git,
        files=sorted(files, key=lambda item: item.rel_path),
        skipped_dirs=sorted(skipped_dirs, key=lambda item: item.rel_path),
        junk_files=sorted(junk_files, key=lambda item: item.rel_path),
        empty_dirs=empty_dirs,
        review_candidates=review_candidates,
    )


def build_tree_lines(
    result: AuditResult,
    max_depth: int | None,
    show_junk: bool,
) -> list[str]:
    """Строит ASCII-дерево проекта."""
    root_node: dict[str, object] = {}
    review_map = {c.rel_path for c in result.review_candidates}
    entries: list[FileInfo] = list(result.files)
    if show_junk:
        entries.extend(result.junk_files)

    for info in entries:
        parts = Path(info.rel_path).parts
        cur = root_node
        for part in parts[:-1]:
            nxt = cur.setdefault(part, {})
            if isinstance(nxt, dict):
                cur = nxt
        cur[parts[-1]] = info

    for sdir in result.skipped_dirs:
        if sdir.is_junk and not show_junk:
            continue
        parts = Path(sdir.rel_path).parts
        cur = root_node
        for part in parts[:-1]:
            nxt = cur.setdefault(part, {})
            if isinstance(nxt, dict):
                cur = nxt
        cur[parts[-1]] = sdir

    for empty_rel in result.empty_dirs:
        parts = Path(empty_rel).parts
        cur = root_node
        for part in parts[:-1]:
            nxt = cur.setdefault(part, {})
            if isinstance(nxt, dict):
                cur = nxt
        cur.setdefault(parts[-1], {})

    lines: list[str] = [f"{Path(result.root).name}/"]

    def walk(node: dict[str, object], prefix: str, depth: int) -> None:
        if max_depth is not None and depth >= max_depth:
            return
        dirs = sorted(
            k
            for k, v in node.items()
            if isinstance(v, dict) or isinstance(v, SkippedDirInfo)
        )
        regular = sorted(k for k, v in node.items() if isinstance(v, FileInfo))
        ordered = [(name, node[name]) for name in dirs + regular]
        for idx, (name, item) in enumerate(ordered):
            is_last = idx == len(ordered) - 1
            branch = "└── " if is_last else "├── "
            next_prefix = prefix + ("    " if is_last else "│   ")
            if isinstance(item, dict):
                suffix = "  [пусто]" if not item else ""
                lines.append(f"{prefix}{branch}{name}/{suffix}")
                walk(item, next_prefix, depth + 1)
            elif isinstance(item, SkippedDirInfo):
                tag = "[мусор]" if item.is_junk else "[пропущено]"
                lines.append(
                    f"{prefix}{branch}{name}/  {tag} "
                    f"({item.file_count} файлов, {format_size(item.total_bytes)})"
                )
            elif isinstance(item, FileInfo):
                tags: list[str] = []
                if result.has_git:
                    git_map = {"tracked": "T", "untracked": "U", "ignored": "I"}
                    tags.append(git_map.get(item.git_status, "?"))
                if item.is_protected:
                    tags.append("защищён")
                if item.is_junk:
                    tags.append("мусор")
                if item.rel_path in review_map:
                    tags.append("проверить")
                meta = format_size(item.size_bytes)
                if item.lines is not None:
                    meta += f", {item.lines} стр."
                tag_str = f" [{' | '.join(tags)}]" if tags else ""
                lines.append(f"{prefix}{branch}{name}  ({meta}){tag_str}")

    walk(root_node, "", 0)
    return lines


def render_markdown(
    result: AuditResult,
    max_depth: int | None,
    show_junk: bool,
) -> str:
    """Формирует полную Markdown-карту проекта."""
    total_bytes = sum(f.size_bytes for f in result.files)
    total_lines = sum(f.lines or 0 for f in result.files)
    ext_stats: dict[str, list[int]] = {}
    for info in result.files:
        ext = Path(info.rel_path).suffix.lower() or "<без расш.>"
        bucket = ext_stats.setdefault(ext, [0, 0])
        bucket[0] += 1
        bucket[1] += info.size_bytes

    junk_dirs = [d for d in result.skipped_dirs if d.is_junk]
    skip_dirs = [d for d in result.skipped_dirs if not d.is_junk]
    junk_total = sum(f.size_bytes for f in result.junk_files) + sum(
        d.total_bytes for d in junk_dirs
    )

    out: list[str] = [
        f"# Карта проекта: {Path(result.root).name}",
        "",
        f"Сформировано: `{result.generated_at}`  ",
        f"Корень: `{result.root}`  ",
        f"Файлов (без мусора и пропущенных каталогов): **{len(result.files)}** "
        f"({format_size(total_bytes)}, ~{total_lines} строк текста)",
        "",
        "Легенда Git: `T` — tracked, `U` — untracked, `I` — ignored.",
        "",
        "## Дерево проекта",
        "",
        "```text",
        *build_tree_lines(result, max_depth=max_depth, show_junk=show_junk),
        "```",
        "",
        "## Сводка по расширениям",
        "",
        "| Расширение | Файлов | Размер |",
        "| :--- | ---: | ---: |",
    ]
    for ext, (cnt, sz) in sorted(
        ext_stats.items(), key=lambda kv: kv[1][1], reverse=True
    ):
        out.append(f"| `{ext}` | {cnt} | {format_size(sz)} |")

    if skip_dirs:
        out.extend(
            [
                "",
                "## Пропущенные служебные каталоги",
                "",
                "| Каталог | Файлов | Размер |",
                "| :--- | ---: | ---: |",
            ]
        )
        for sd in skip_dirs:
            out.append(
                f"| `{sd.rel_path}/` | {sd.file_count} | {format_size(sd.total_bytes)} |"
            )

    out.extend(["", "## Мусор ОС и кэш (безопасная очистка)", ""])
    if not junk_dirs and not result.junk_files:
        out.append("Чисто — кэш и системный мусор не найдены.")
    else:
        out.append(f"Всего к очистке: **{format_size(junk_total)}**")
        out.append("")
        for jd in junk_dirs:
            out.append(
                f"- `{jd.rel_path}/` ({jd.file_count} файлов, "
                f"{format_size(jd.total_bytes)})"
            )
        for jf in result.junk_files:
            out.append(f"- `{jf.rel_path}` ({format_size(jf.size_bytes)})")

    out.extend(["", "## Кандидаты на ручную проверку", ""])
    if not result.review_candidates:
        out.append("Подозрительных файлов и пустых каталогов не найдено.")
    else:
        out.extend(
            [
                "> Внимание: отсутствие статических ссылок не гарантирует, что файл "
                "не нужен (возможны динамические импорты или запуск из CLI).",
                "",
                "| Путь | Тип | Размер | Git | Причина |",
                "| :--- | :--- | ---: | :--- | :--- |",
            ]
        )
        for cand in result.review_candidates:
            size_str = "-" if cand.kind == "dir" else format_size(cand.size_bytes)
            reasons_str = "; ".join(cand.reasons)
            out.append(
                f"| `{cand.rel_path}` | {cand.kind} | {size_str} | "
                f"{cand.git_status} | {reasons_str} |"
            )
    return "\n".join(out) + "\n"


def _remove_target(
    root: Path,
    rel_path: str,
    backup_root: Path | None,
    hard_delete: bool,
    excluded_abs: set[Path],
) -> str:
    rel = Path(rel_path)
    if is_protected_rel(rel, excluded_abs, root):
        return f"ПРОПУЩЕН (защищён): {rel_path}"
    target = root / rel
    if not target.exists() and not target.is_symlink():
        return f"ПРОПУЩЕН (уже отсутствует): {rel_path}"
    if target.is_symlink():
        return f"ПРОПУЩЕН (симлинк): {rel_path}"
    root_resolved = root.resolve()
    target_resolved = target.resolve()
    if target_resolved == root_resolved or not target_resolved.is_relative_to(
        root_resolved
    ):
        return f"ПРОПУЩЕН (вне корня проекта): {rel_path}"

    if target.is_dir() and not any(target.iterdir()):
        target.rmdir()
        return f"УДАЛЁН пустой каталог: {rel_path}"

    if hard_delete:
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        return f"УДАЛЁН навсегда: {rel_path}"

    assert backup_root is not None
    dest = backup_root / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(target), str(dest))
    return f"ПЕРЕМЕЩЁН в карантин: {rel_path} -> {dest.relative_to(root)}"


def run_clean_junk(
    root: Path,
    result: AuditResult,
    hard_delete: bool,
    assume_yes: bool,
    excluded_abs: set[Path],
) -> None:
    """Очищает кэш и системный мусор."""
    targets = [d.rel_path for d in result.skipped_dirs if d.is_junk] + [
        f.rel_path for f in result.junk_files
    ]
    if not targets:
        print("Мусор ОС и кэш не найдены.")
        return

    mode_label = "удалить навсегда" if hard_delete else "переместить в .cleanup_backup"
    print(f"\nНайдено объектов мусора: {len(targets)}. Действие: {mode_label}.")
    for item in targets:
        print(f"  - {item}")

    if not assume_yes:
        ans = input("Продолжить? [y/N]: ").strip().lower()
        if ans not in {"y", "yes", "д", "да"}:
            print("Отменено.")
            return

    backup_root: Path | None = None
    if not hard_delete:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_root = root / ".cleanup_backup" / stamp

    for item in targets:
        print(_remove_target(root, item, backup_root, hard_delete, excluded_abs))


def run_clean_review(
    root: Path,
    result: AuditResult,
    hard_delete: bool,
    excluded_abs: set[Path],
) -> None:
    """Интерактивный разбор кандидатов на удаление."""
    if not result.review_candidates:
        print("Кандидатов на ручную проверку нет.")
        return

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_root = root / ".cleanup_backup" / stamp
    auto_quarantine = False

    print(
        "\nИнтерактивный разбор кандидатов:\n"
        "  [t] в карантин (.cleanup_backup)   [d] удалить навсегда\n"
        "  [s] пропустить (по умолчанию)      [a] все оставшиеся в карантин\n"
        "  [q] выход"
    )
    for cand in result.review_candidates:
        if auto_quarantine:
            print(
                _remove_target(
                    root,
                    cand.rel_path,
                    backup_root,
                    hard_delete=False,
                    excluded_abs=excluded_abs,
                )
            )
            continue

        reasons_str = "; ".join(cand.reasons)
        size_str = "-" if cand.kind == "dir" else format_size(cand.size_bytes)
        print(f"\n• {cand.rel_path} ({cand.kind}, {size_str}, git: {cand.git_status})")
        print(f"  Причина: {reasons_str}")
        default_key = "d" if hard_delete else "s"
        choice = input(f"  Действие [t/d/s/a/q] (Enter={default_key}): ").strip().lower()
        if not choice:
            choice = default_key
        if choice == "q":
            print("Выход из разбора.")
            return
        if choice == "a":
            auto_quarantine = True
            print(
                _remove_target(
                    root,
                    cand.rel_path,
                    backup_root,
                    hard_delete=False,
                    excluded_abs=excluded_abs,
                )
            )
        elif choice == "t":
            print(
                _remove_target(
                    root,
                    cand.rel_path,
                    backup_root,
                    hard_delete=False,
                    excluded_abs=excluded_abs,
                )
            )
        elif choice == "d":
            print(
                _remove_target(
                    root,
                    cand.rel_path,
                    backup_root=None,
                    hard_delete=True,
                    excluded_abs=excluded_abs,
                )
            )
        else:
            print(f"  ПРОПУЩЕН: {cand.rel_path}")


def parse_args() -> argparse.Namespace:
    """Разбор аргументов командной строки."""
    parser = argparse.ArgumentParser(
        description="Точная карта проекта и безопасное удаление лишних файлов."
    )
    parser.add_argument(
        "root",
        nargs="?",
        default=".",
        help="Корневой каталог проекта (по умолчанию: текущий).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Сохранить Markdown-карту в указанный файл (например, PROJECT_MAP.md).",
    )
    parser.add_argument(
        "--json",
        dest="json_out",
        type=Path,
        default=None,
        help="Сохранить полный отчёт в JSON.",
    )
    parser.add_argument(
        "--max-depth",
        type=int,
        default=None,
        help="Ограничить глубину дерева.",
    )
    parser.add_argument(
        "--show-junk",
        action="store_true",
        help="Показать файлы и каталоги мусора прямо внутри дерева.",
    )
    parser.add_argument(
        "--clean-junk",
        action="store_true",
        help="Очистить кэш и мусор ОС (.DS_Store, __pycache__, *.pyc и т. п.).",
    )
    parser.add_argument(
        "--clean-review",
        action="store_true",
        help="Интерактивно разобрать кандидатов на удаление.",
    )
    parser.add_argument(
        "--hard-delete",
        action="store_true",
        help="Удалять файлы навсегда вместо переноса в .cleanup_backup/.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Не спрашивать подтверждение для --clean-junk.",
    )
    return parser.parse_args()


def main() -> int:
    """Точка входа CLI."""
    args = parse_args()
    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"Ошибка: каталог не найден: {root}", file=sys.stderr)
        return 1

    excluded_abs: set[Path] = {Path(__file__).resolve()}
    if args.output is not None:
        excluded_abs.add(args.output.resolve())
    if args.json_out is not None:
        excluded_abs.add(args.json_out.resolve())

    result = scan_project(root, excluded_abs=excluded_abs)
    markdown = render_markdown(
        result,
        max_depth=args.max_depth,
        show_junk=args.show_junk,
    )

    if args.output is not None:
        out_path = args.output if args.output.is_absolute() else Path.cwd() / args.output
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(markdown, encoding="utf-8")
        print(f"Карта сохранена в: {out_path}")
    else:
        print(markdown)

    if args.json_out is not None:
        json_path = (
            args.json_out
            if args.json_out.is_absolute()
            else Path.cwd() / args.json_out
        )
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(
            json.dumps(asdict(result), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"JSON-отчёт сохранён в: {json_path}")

    if args.clean_junk:
        run_clean_junk(
            root,
            result,
            hard_delete=args.hard_delete,
            assume_yes=args.yes,
            excluded_abs=excluded_abs,
        )

    if args.clean_review:
        run_clean_review(
            root,
            result,
            hard_delete=args.hard_delete,
            excluded_abs=excluded_abs,
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())