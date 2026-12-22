# backend/adapters/outbound/legacy_make_m3u.py
"""
Безопасное чтение конфигурации и списков `SIDE_A`/`SIDE_B` из старого `make_m3u.py`
через AST (без `exec`/`eval` и без импорта модуля).

Также здесь живёт знание о маппинге префикса macOS `/Volumes/MediaServer(-1)/Music/...`:
ядро (`domain/`) и сценарии (`application/`) про это ничего не знают.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from backend.application.ports import LegacyMakeM3UData
from backend.domain.errors import InfrastructureError

_MOUNT_PREFIX_RE = re.compile(
    r"^/Volumes/MediaServer(?:-\d+)?/Music(?:/(.*))?$",
    re.IGNORECASE,
)


def strip_mount_prefix(raw_path: str) -> str | None:
    """Извлекает относительный путь внутри Music из `/Volumes/MediaServer(-1)/Music/...`."""
    norm_path = raw_path.replace("\\", "/")
    match = _MOUNT_PREFIX_RE.match(norm_path)
    if match:
        return (match.group(1) or "").strip("/")
    return None


def _parse_side_tuples(node: ast.expr) -> tuple[tuple[str, ...], ...]:
    """Извлекает кортежи строковых/числовых констант из AST-узла списка."""
    if not isinstance(node, (ast.List, ast.Tuple)):
        return ()
    parsed_rows: list[tuple[str, ...]] = []
    for elt in node.elts:
        if not isinstance(elt, (ast.List, ast.Tuple)):
            continue
        row = [
            str(item.value)
            for item in elt.elts
            if isinstance(item, ast.Constant) and isinstance(item.value, (str, int, float))
        ]
        if len(row) >= 2:
            parsed_rows.append(tuple(row))
    return tuple(parsed_rows)


class AstLegacyMakeM3UReader:
    """Реализует `LegacyMakeM3UPort`, безопасно разбирая исходник `make_m3u.py`."""

    def __init__(self, script_path: Path) -> None:
        self._script_path = script_path

    def read_data(self) -> LegacyMakeM3UData:
        if not self._script_path.is_file():
            return LegacyMakeM3UData(exists=False)

        try:
            source = self._script_path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(self._script_path))
        except (OSError, SyntaxError) as exc:
            raise InfrastructureError(f"Ошибка разбора make_m3u.py: {exc}") from exc

        default_root: str | None = None
        side_a: tuple[tuple[str, ...], ...] = ()
        side_b: tuple[tuple[str, ...], ...] = ()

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
            elif target.id == "SIDE_A":
                side_a = _parse_side_tuples(node.value)
            elif target.id == "SIDE_B":
                side_b = _parse_side_tuples(node.value)

        return LegacyMakeM3UData(
            exists=True,
            default_root=default_root,
            rel_from_root=strip_mount_prefix(default_root) if default_root else None,
            side_a=side_a,
            side_b=side_b,
        )