import os
import re
import sys
import unicodedata
from pathlib import Path
from mutagen import File as MutagenFile

DEFAULT_ROOT = Path("/Volumes/MediaServer-1/Music/Fav_NEW/Sophie Zelmani - (1995-2008)")

SIDE_A = [
    ("Sophie Zelmani - Sophie Zelmani (1995) [FLAC]", "04", "Always You"),
    ("Sophie Zelmani - Sing and Dance (2001) [FLAC]", "03", "Going Home"),
    ("Sophie Zelmani - Precious Burden (1998) [FLAC]", "03", "Precious Burden"),
    ("Sophie Zelmani - Time To Kill (1999) [FLAC]", "07", "Dreamer"),
    ("Sophie Zelmani - Sophie Zelmani (1995) [FLAC]", "02", "Stand By"),
    ("Sophie Zelmani - Precious Burden (1998) [FLAC]", "01", "Leaving"),
    ("Sophie Zelmani - Time To Kill (1999) [FLAC]", "03", "Nostalgia"),
    ("Sophie Zelmani - Sing and Dance (2001) [FLAC]", "04", "People"),
    ("Sophie Zelmani - Love Affair (2003) [FLAC]", "01", "September Tears"),
    ("Sophie Zelmani - Love Affair (2003) [FLAC]", "03", "To Know You"),
    ("Sophie Zelmani - Love Affair (2003) [FLAC]", "09", "Fade"),
    ("Sophie Zelmani - Sing and Dance (2001) [FLAC]", "01", "Oh Dear"),
]

SIDE_B = [
    ("Sophie Zelmani - A Decade Of Dreams (2005) [FLAC]", "02", "I Can't Change"),
    ("Sophie Zelmani - Memory Loves You (2007) [FLAC]", "01", "Wait For Cry"),
    ("Sophie Zelmani - Memory Loves You (2007) [FLAC]", "08", "Travelling"),
    ("Sophie Zelmani - The Ocean And Me (2008) [FLAC]", "01", "The Ocean And Me"),
    ("Sophie Zelmani - A Decade Of Dreams (2005) [FLAC]", "12", "So Long (Aranjuez Version)"),
    ("Sophie Zelmani - The Ocean And Me (2008) [FLAC]", "12", "I Will Be There"),
    ("Sophie Zelmani - The First 25 Years - 2021 (1995 - 2020)", "04", "Sunrise"),
    ("Sophie Zelmani - Soul (2011)", "01", "Free Now"),
    ("Sophie Zelmani - The First 25 Years - 2021 (1995 - 2020)", "19", "Everywhere"),
    ("Sophie Zelmani - Soul (2011)", "10", "My Soul Remembers"),
]


def norm(s: str) -> str:
    return unicodedata.normalize("NFC", s or "").strip().lower()


def parse_track_no(val: str) -> int | None:
    m = re.match(r"^\s*(\d+)", str(val or ""))
    return int(m.group(1)) if m else None


def get_tag(tags, *keys) -> str:
    if not tags:
        return ""
    for k in keys:
        try:
            if k not in tags:
                continue
            v = tags[k]
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(v, (list, tuple)) and v:
            return str(v[0]).strip()
        return str(v).strip()
    return ""


def index_album_folder(folder: Path) -> list[dict]:
    items = []
    for p in sorted(folder.iterdir(), key=lambda x: x.name.lower()):
        if not p.is_file() or p.name.startswith("._") or p.suffix.lower() != ".flac":
            continue
        audio = MutagenFile(p)
        if audio is None or not getattr(audio, "info", None):
            continue
        tags = audio.tags or {}
        lower = {str(k).lower(): v for k, v in tags.items()} if hasattr(tags, "items") else {}
        tr_no = parse_track_no(get_tag(lower, "tracknumber", "track"))
        title = get_tag(lower, "title")
        dur = float(getattr(audio.info, "length", 0.0) or 0.0)
        items.append({"path": p, "track": tr_no, "title": title, "dur": dur})
    return items


def fmt_time(sec: float) -> str:
    m, s = divmod(round(sec), 60)
    return f"{m}:{s:02d}"


def build_playlist(root: Path, cache: dict, out_path: Path, tracks: list[tuple[str, str, str]], label: str) -> None:
    lines = []
    total_sec = 0.0
    missing = []

    for folder_name, track_str, title in tracks:
        folder = root / folder_name
        if folder not in cache:
            if not folder.is_dir():
                missing.append(f"Нет папки: {folder_name}")
                continue
            cache[folder] = index_album_folder(folder)

        want_no = int(track_str)
        want_title = norm(title)

        found = next(
            (t for t in cache[folder] if t["track"] == want_no and norm(t["title"]) == want_title),
            None,
        )
        if not found:
            found = next((t for t in cache[folder] if norm(t["title"]) == want_title), None)
        if not found:
            found = next((t for t in cache[folder] if t["track"] == want_no), None)

        if not found:
            missing.append(f"{folder_name} / {track_str} {title}")
            continue

        rel = os.path.relpath(found["path"], start=out_path.parent).replace(os.sep, "/")
        lines.append(rel)
        total_sec += found["dur"]

    if missing:
        print(f"[{label}] НЕ НАЙДЕНЫ:", file=sys.stderr)
        for m in missing:
            print("  -", m, file=sys.stderr)
        sys.exit(1)

    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")

    print(f"[{label}] OK: {len(lines)} треков, {fmt_time(total_sec)} -> {out_path}")


def main():
    root = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else DEFAULT_ROOT
    if not root.is_dir():
        print(f"Папка не найдена: {root}", file=sys.stderr)
        sys.exit(1)

    cache = {}
    build_playlist(root, cache, root / "Sophie Zelmani - C90 Side A.m3u", SIDE_A, "SIDE A")
    build_playlist(root, cache, root / "Sophie Zelmani - C90 Side B.m3u", SIDE_B, "SIDE B")


if __name__ == "__main__":
    main()
