# backend/adapters/outbound/m3u_file_writer.py
"""
Атомарная запись `.m3u`-плейлистов (`M3UWriterPort`) для сетевых шар SMB.

ЗАЧЕМ АТОМАРНОСТЬ:
  Если при обычном `open(out_path, "w")` посреди записи отвалится Wi-Fi или SMB,
  существующий рабочий плейлист превратится в пустой или обрезанный файл.
  Здесь мы сначала пишем содержимое во временный файл `~tapemix_<uuid>.tmp`
  (без ведущей точки, чтобы macOS не плодил `._*` AppleDouble, и не `.m3u`, чтобы
  MiniDLNA не успел проиндексировать недописанный файл), сбрасываем буферы,
  а затем одной операцией `os.replace()` подменяем целевой `.m3u`.
"""

from __future__ import annotations

import errno
import os
import uuid
from pathlib import Path

from backend.domain.errors import (
    ConflictError,
    InfrastructureError,
    SecurityBoundaryError,
)
from backend.domain.m3u_rules import is_path_within_root

# Коды errno, при которых сетевая ФС (SMB/NFS) просто не поддерживает fsync — это не сбой записи.
_IGNORED_FSYNC_ERRNOS = frozenset(
    {
        errno.EINVAL,
        errno.ENOTSUP,
        errno.EOPNOTSUPP,
        errno.EBADF,
    }
)


class AtomicM3UFileWriter:
    """Безопасная и атомарная запись UTF-8 LF файлов `.m3u`."""

    def write_m3u(
        self,
        root: Path,
        save_dir: Path,
        filename: str,
        content: str,
        *,
        overwrite: bool = False,
    ) -> Path:
        raw_out_path = save_dir / filename
        try:
            out_path = raw_out_path.resolve(strict=False)
        except OSError as exc:
            raise InfrastructureError(f"Некорректный путь сохранения: {exc}") from exc

        if not is_path_within_root(out_path, root):
            raise SecurityBoundaryError("Недопустимый путь сохранения.")

        try:
            if raw_out_path.is_symlink():
                raise SecurityBoundaryError(
                    f"Нельзя перезаписать симлинк «{filename}»."
                )
            if out_path.exists() and not overwrite:
                raise ConflictError(
                    f"Файл «{filename}» уже существует в «{save_dir}». Подтвердите перезапись."
                )
        except OSError as exc:
            raise InfrastructureError(f"Ошибка проверки пути сохранения: {exc}") from exc

        tmp_path = out_path.parent / f"~tapemix_{uuid.uuid4().hex}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError as exc:
                    if exc.errno not in _IGNORED_FSYNC_ERRNOS:
                        raise
            os.replace(tmp_path, out_path)
        except OSError as exc:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise InfrastructureError(f"Ошибка записи файла: {exc}") from exc

        return out_path