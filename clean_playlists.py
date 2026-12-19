"""
clean_playlists.py — интерактивный поиск и удаление файлов плейлистов
в заданной папке и всех её подпапках (включая сетевые шары macOS SMB).

Возможности:
- Итеративный обход каталогов через os.walk (без рекурсии и без перехода по симлинкам).
- Автоматический выбор рабочего пути (/Volumes/MediaServer/Music или /Volumes/MediaServer-1/Music).
- Поиск популярных форматов плейлистов (.m3u, .m3u8, .pls, .xspf, .wpl, .asx).
- Пропуск системных каталогов (macOS/NAS) и служебных файлов AppleDouble (._*).
- Показ размера, даты изменения, числа строк и предпросмотр содержимого перед удалением.
- Безопасное подтверждение для каждого файла (по умолчанию при Enter файл пропускается).
- Корректное удаление парного файла AppleDouble (._<имя>), если он лежит рядом.
- Режим --dry-run для безопасной проверки без фактического удаления.

Примеры запуска:
  python3 clean_playlists.py
  python3 clean_playlists.py '/Volumes/MediaServer/Music' --dry-run
  python3 clean_playlists.py '/Volumes/MediaServer/Music' --ext .m3u,.pls
"""

import argparse
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

# Возможные пути к сетевой папке Music на macOS (при переподключении SMB шара получает суффикс -1).
DEFAULT_ROOT_CANDIDATES = (
    Path("/Volumes/MediaServer/Music"),
    Path("/Volumes/MediaServer-1/Music"),
)

# Набор расширений файлов плейлистов в нижнем регистре.
DEFAULT_EXTENSIONS = frozenset({".m3u", ".m3u8", ".pls", ".xspf", ".wpl", ".asx"})

# Системные и служебные каталоги macOS/Linux/NAS, в которые не нужно заходить.
SKIP_DIRS = frozenset({
    ".spotlight-v100",
    ".trashes",
    ".fseventsd",
    ".temporaryitems",
    "#recycle",
    "@eadir",
})

# Ограничения чтения файлов для быстрой и безопасной работы по SMB-сети.
MAX_INSPECT_BYTES = 256 * 1024  # Максимум 256 КБ при подсчёте записей.
MAX_PREVIEW_BYTES = 16 * 1024   # Максимум 16 КБ при предпросмотре содержимого.
PREVIEW_LINE_LIMIT = 15         # Сколько строк показывать в предпросмотре.


@dataclass
class PlaylistInfo:
    """Метаданные найденного файла плейлиста для отображения пользователю."""
    path: Path               # Полный путь к файлу плейлиста.
    rel_path: Path           # Путь относительно корневой папки поиска.
    size_bytes: int          # Размер файла в байтах.
    mtime_str: str           # Дата и время последнего изменения (читаемый вид).
    entry_count: int | None  # Приблизительное число записей/треков (или None при ошибке).
    appledouble: Path | None # Путь к парному файлу ._<имя>, если он существует на диске.


def resolve_default_root() -> Path | None:
    """
    Выбирает существующий путь по умолчанию из DEFAULT_ROOT_CANDIDATES.
    Если одновременно доступны оба варианта, просит указать путь явно ради безопасности.
    """
    existing: list[Path] = []
    for candidate in DEFAULT_ROOT_CANDIDATES:
        try:
            if candidate.is_dir():
                existing.append(candidate)
        except OSError:
            continue

    if len(existing) == 1:
        return existing[0]

    if len(existing) > 1:
        print("Ошибка: найдено несколько вариантов сетевой папки Music:", file=sys.stderr)
        for path in existing:
            print(f"  - {path}", file=sys.stderr)
        print("Укажите нужный путь явно, например:", file=sys.stderr)
        print(f"  python3 {Path(sys.argv[0]).name} '{existing[0]}'", file=sys.stderr)
        sys.exit(1)

    return None


def parse_extensions(raw: str) -> set[str]:
    """Нормализует переданный пользователем список расширений (добавляет точку и lower())."""
    result: set[str] = set()
    for part in raw.split(","):
        cleaned = part.strip().lower()
        if not cleaned:
            continue
        if not cleaned.startswith("."):
            cleaned = f".{cleaned}"
        result.add(cleaned)
    return result


def format_size(size_bytes: int) -> str:
    """Форматирует размер файла в байты, КБ или МБ для компактного вывода."""
    if size_bytes < 1024:
        return f"{size_bytes} Б"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} КБ"
    return f"{size_bytes / (1024 * 1024):.2f} МБ"


def decode_bytes_auto(raw: bytes) -> str:
    """Декодирует текст файла, пробуя UTF-8 (с BOM), Windows-1251 и затем Latin-1."""
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def read_head_text(path: Path, max_bytes: int) -> tuple[str, bool]:
    """Читает не более max_bytes байт с начала файла; возвращает (текст, был_ли_обрезан)."""
    with open(path, "rb") as fh:
        data = fh.read(max_bytes + 1)
    truncated = len(data) > max_bytes
    if truncated:
        data = data[:max_bytes]
    return decode_bytes_auto(data), truncated


def count_playlist_entries(path: Path) -> int | None:
    """Подсчитывает приблизительное число записей в плейлисте с учётом его формата."""
    try:
        text, _ = read_head_text(path, MAX_INSPECT_BYTES)
    except OSError:
        return None

    ext = path.suffix.lower()
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    if ext in {".m3u", ".m3u8"}:
        # В M3U/M3U8 строки с # являются комментариями или директивами (#EXTM3U, #EXTINF).
        return sum(1 for line in lines if not line.startswith("#"))
    if ext == ".pls":
        # В PLS каждый трек задаётся строкой вида File1=..., File2=...
        return sum(1 for line in lines if line.lower().startswith("file") and "=" in line)
    return len(lines)


def inspect_playlist(path: Path, root: Path) -> PlaylistInfo | None:
    """Собирает сведения о найденном плейлисте; при ошибке доступа возвращает None."""
    try:
        stat = path.stat()
    except OSError as exc:
        print(f"[Предупреждение] Не удалось получить свойства '{path}': {exc}", file=sys.stderr)
        return None

    # Вычисляем относительный путь для наглядного вывода в консоли.
    try:
        rel_path = path.relative_to(root)
    except ValueError:
        rel_path = path

    mtime_str = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
    entry_count = count_playlist_entries(path)

    # Проверяем, существует ли на SMB-шаре парный AppleDouble-файл ._<имя>.
    sidecar = path.parent / f"._{path.name}"
    appledouble = sidecar if sidecar.is_file() and not sidecar.is_symlink() else None

    return PlaylistInfo(
        path=path,
        rel_path=rel_path,
        size_bytes=stat.st_size,
        mtime_str=mtime_str,
        entry_count=entry_count,
        appledouble=appledouble,
    )


def find_playlists_iterative(root: Path, extensions: set[str]) -> list[PlaylistInfo]:
    """
    Итеративно обходит папку root и все подпапки через os.walk.
    Пропускает симлинки, системные каталоги и файлы AppleDouble (._*).
    """
    found: list[PlaylistInfo] = []
    scan_errors: list[str] = []

    def on_walk_error(exc: OSError) -> None:
        """Фиксирует ошибки чтения отдельных подпапок без остановки всего обхода."""
        scan_errors.append(str(exc))

    # os.walk работает итеративно (через внутренний стек), не переходя по симлинкам.
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False, onerror=on_walk_error):
        # Исключаем системные каталоги на месте и сортируем имена для стабильного порядка.
        dirnames[:] = sorted(
            (d for d in dirnames if d.lower() not in SKIP_DIRS),
            key=str.lower,
        )
        filenames.sort(key=str.lower)

        current_dir = Path(dirpath)
        for name in filenames:
            # Служебные файлы macOS ._* не включаем как самостоятельные плейлисты.
            if name.startswith("._"):
                continue

            ext = Path(name).suffix.lower()
            if ext not in extensions:
                continue

            candidate = current_dir / name
            # Защищаемся от удаления симлинков и специальных файлов.
            try:
                if candidate.is_symlink() or not candidate.is_file():
                    continue
            except OSError as exc:
                scan_errors.append(f"{candidate}: {exc}")
                continue

            info = inspect_playlist(candidate, root)
            if info is not None:
                found.append(info)

    if scan_errors:
        print(f"\n[Примечание] При обходе пропущено проблемных путей: {len(scan_errors)}", file=sys.stderr)
        for err in scan_errors[:5]:
            print(f"  - {err}", file=sys.stderr)
        if len(scan_errors) > 5:
            print(f"  - и ещё {len(scan_errors) - 5}", file=sys.stderr)

    return found


def print_playlist_line(index: int, total: int, info: PlaylistInfo) -> None:
    """Выводит одну аккуратную строку со сводкой по найденному файлу."""
    entries = f"{info.entry_count} стр." if info.entry_count is not None else "н/д"
    sidecar_mark = " [+ ._*]" if info.appledouble else ""
    width = len(str(total))
    print(
        f"  [{index:>{width}}/{total}] {info.rel_path}  "
        f"({format_size(info.size_bytes)}, {entries}, {info.mtime_str}){sidecar_mark}"
    )


def print_preview(path: Path) -> None:
    """Показывает первые строки содержимого плейлиста прямо в терминале."""
    print("  --- Предпросмотр содержимого ---")
    try:
        text, truncated = read_head_text(path, MAX_PREVIEW_BYTES)
    except OSError as exc:
        print(f"  [Ошибка чтения]: {exc}")
        print("  -------------------------------")
        return

    lines = text.splitlines()
    if not lines:
        print("  (файл пуст)")
    else:
        for line in lines[:PREVIEW_LINE_LIMIT]:
            print(f"  | {line}")
        remaining = len(lines) - PREVIEW_LINE_LIMIT
        if remaining > 0:
            print(f"  | (и ещё {remaining} строк)")
        elif truncated:
            print("  | (файл больше лимита предпросмотра — показан только фрагмент)")
    print("  -------------------------------")


def is_within_root(target: Path, resolved_root: Path) -> bool:
    """Проверяет, что удаляемый файл действительно находится внутри корневой папки."""
    try:
        resolved_target = target.resolve(strict=False)
        return resolved_target.is_relative_to(resolved_root)
    except (OSError, ValueError):
        return False


def delete_playlist(info: PlaylistInfo, resolved_root: Path) -> tuple[bool, bool, str | None]:
    """
    Удаляет файл плейлиста и, если присутствует, его парный файл ._<имя>.
    Возвращает кортеж: (удалён_ли_плейлист, удалён_ли_appledouble, текст_ошибки).
    """
    if not is_within_root(info.path, resolved_root):
        return False, False, "отказ безопасности: путь вне корневой папки"

    try:
        if info.path.is_symlink():
            return False, False, "пропущен симлинк (ожидался обычный файл)"
        info.path.unlink()
    except OSError as exc:
        return False, False, str(exc)

    sidecar_deleted = False
    if info.appledouble is not None and is_within_root(info.appledouble, resolved_root):
        try:
            if not info.appledouble.is_symlink() and info.appledouble.exists():
                info.appledouble.unlink()
                sidecar_deleted = True
        except OSError as exc:
            # Основной файл уже удалён; ошибку удаления AppleDouble просто сообщаем пользователю.
            print(f"  [Предупреждение] Не удалось удалить '{info.appledouble.name}': {exc}", file=sys.stderr)

    return True, sidecar_deleted, None


def confirm_delete_all(remaining_count: int) -> bool:
    """Дополнительная защита перед массовым удалением всех оставшихся файлов."""
    print(f"\n  ВНИМАНИЕ: будет безвозвратно удалено оставшихся файлов: {remaining_count}.")
    answer = input("  Для подтверждения введите DELETE (или УДАЛИТЬ), иначе отмена: ").strip().upper()
    return answer in {"DELETE", "УДАЛИТЬ"}


def run_interactive_cleanup(items: list[PlaylistInfo], root: Path) -> None:
    """По очереди запрашивает у пользователя решение по каждому найденному плейлисту."""
    resolved_root = root.resolve()
    total = len(items)
    deleted_count = 0
    sidecars_deleted = 0
    skipped_count = 0
    error_count = 0
    delete_remaining = False
    aborted = False

    print("\nКоманды подтверждения:")
    print("  y / yes / да — удалить этот файл")
    print("  n / нет / Enter — пропустить (безопасное действие по умолчанию)")
    print("  p — показать первые строки содержимого")
    print("  a — удалить ВСЕ оставшиеся (потребует ввода DELETE / УДАЛИТЬ)")
    print("  q — завершить работу\n")

    try:
        for idx, info in enumerate(items, start=1):
            # Если пользователь уже подтвердил массовое удаление, действуем без повторного вопроса.
            if delete_remaining:
                ok, sidecar_ok, err = delete_playlist(info, resolved_root)
                if ok:
                    deleted_count += 1
                    sidecars_deleted += int(sidecar_ok)
                    suffix = " (+ ._*)" if sidecar_ok else ""
                    print(f"  [Удалён {idx}/{total}] {info.rel_path}{suffix}")
                else:
                    error_count += 1
                    print(f"  [Ошибка {idx}/{total}] {info.rel_path}: {err}", file=sys.stderr)
                continue

            # Запрашиваем решение по текущему файлу в цикле (чтобы после предпросмотра снова спросить).
            print("-" * 72)
            print_playlist_line(idx, total, info)
            while True:
                raw = input("  Удалить? [y=да / N=нет / p=просмотр / a=все / q=выход]: ").strip().lower()

                # Пустой ввод или явный отказ: безопасно пропускаем файл.
                if raw in {"", "n", "no", "н", "нет"}:
                    skipped_count += 1
                    print("  -> Пропущен.")
                    break

                # Предпросмотр содержимого без перехода к следующему файлу.
                if raw in {"p", "prev", "preview", "п"}:
                    print_preview(info.path)
                    continue

                # Подтверждение удаления одного файла.
                if raw in {"y", "yes", "д", "да"}:
                    ok, sidecar_ok, err = delete_playlist(info, resolved_root)
                    if ok:
                        deleted_count += 1
                        sidecars_deleted += int(sidecar_ok)
                        extra = " и парный файл ._*" if sidecar_ok else ""
                        print(f"  -> Удалён{extra}.")
                    else:
                        error_count += 1
                        print(f"  -> Ошибка удаления: {err}", file=sys.stderr)
                    break

                # Запрос на удаление всех оставшихся файлов с двойной проверкой.
                if raw in {"a", "all"}:
                    remaining = total - idx + 1
                    if confirm_delete_all(remaining):
                        delete_remaining = True
                        ok, sidecar_ok, err = delete_playlist(info, resolved_root)
                        if ok:
                            deleted_count += 1
                            sidecars_deleted += int(sidecar_ok)
                            suffix = " (+ ._*)" if sidecar_ok else ""
                            print(f"  [Удалён {idx}/{total}] {info.rel_path}{suffix}")
                        else:
                            error_count += 1
                            print(f"  [Ошибка {idx}/{total}] {info.rel_path}: {err}", file=sys.stderr)
                        break
                    print("  -> Массовое удаление отменено.")
                    continue

                # Выход из программы по запросу пользователя.
                if raw in {"q", "quit", "exit", "й"}:
                    skipped_count += total - idx + 1
                    aborted = True
                    print("  -> Остановка по команде пользователя.")
                    break

                print("  Нераспознанная команда. Введите y, n, p, a, q или нажмите Enter для пропуска.")

            if aborted:
                break

    except (KeyboardInterrupt, EOFError):
        aborted = True
        print("\n\nПрервано пользователем (Ctrl+C / EOF).")

    # Выводим итоговую статистику обработки.
    print("\n" + "=" * 72)
    status = "Завершено досрочно" if aborted else "Готово"
    print(
        f"{status}: найдено — {total} | удалено — {deleted_count} "
        f"(AppleDouble ._* — {sidecars_deleted}) | пропущено — {skipped_count} | ошибок — {error_count}"
    )
    if deleted_count > 0:
        print(
            "Совет: чтобы удалённые плейлисты исчезли в списке Playlists на Pioneer N-50A, "
            "перезапустите Media Server на роутере Keenetic Giga (или дождитесь переиндексации)."
        )


def build_arg_parser() -> argparse.ArgumentParser:
    """Создаёт парсер аргументов командной строки."""
    parser = argparse.ArgumentParser(
        description="Итеративный поиск и удаление файлов плейлистов с подтверждением."
    )
    parser.add_argument(
        "root",
        nargs="?",
        default=None,
        help=(
            "Путь к корневой папке Music "
            "(если не указан, проверяются /Volumes/MediaServer/Music и /Volumes/MediaServer-1/Music)"
        ),
    )
    parser.add_argument(
        "--ext",
        default=",".join(sorted(DEFAULT_EXTENSIONS)),
        help="Список расширений через запятую (по умолчанию: .asx,.m3u,.m3u8,.pls,.wpl,.xspf)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Только найти и показать список плейлистов без удаления.",
    )
    return parser


def main() -> None:
    """Точка входа: разбирает аргументы, сканирует папку и запускает подтверждение удаления."""
    parser = build_arg_parser()
    args = parser.parse_args()

    if args.root is None:
        root = resolve_default_root()
        if root is None:
            checked = ", ".join(str(p) for p in DEFAULT_ROOT_CANDIDATES)
            print(f"Ошибка: папка Music не найдена. Проверены пути: {checked}", file=sys.stderr)
            sys.exit(1)
        print(f"Автоматически выбран путь: {root}")
    else:
        root = Path(args.root).expanduser()
        if not root.exists() or not root.is_dir():
            print(f"Ошибка: папка не найдена: {root}", file=sys.stderr)
            sys.exit(1)

    extensions = parse_extensions(args.ext)
    if not extensions:
        print("Ошибка: не указано ни одного расширения для поиска.", file=sys.stderr)
        sys.exit(1)

    print(f"Сканирование: {root}")
    print(f"Расширения:   {', '.join(sorted(extensions))}")

    try:
        items = find_playlists_iterative(root, extensions)
    except KeyboardInterrupt:
        print("\nСканирование прервано пользователем.")
        sys.exit(130)

    if not items:
        print("\nФайлы плейлистов не найдены.")
        return

    total_bytes = sum(item.size_bytes for item in items)
    print(f"\nНайдено файлов плейлистов: {len(items)} (общий объём: {format_size(total_bytes)})")
    for idx, info in enumerate(items, start=1):
        print_playlist_line(idx, len(items), info)

    if args.dry_run:
        print("\nРежим --dry-run: ни один файл не был удалён.")
        return

    # Простой интерактивный старт перед поочерёдной обработкой списка.
    try:
        start = input("\nПерейти к поочерёдному подтверждению удаления? [y/N]: ").strip().lower()
    except (KeyboardInterrupt, EOFError):
        print("\nОтменено пользователем.")
        return

    if start not in {"y", "yes", "д", "да"}:
        print("Отменено. Ни один файл не был удалён.")
        return

    run_interactive_cleanup(items, root)


if __name__ == "__main__":
    main()