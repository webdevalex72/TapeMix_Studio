import json
import sys
from pathlib import Path


def fmt_time(val) -> str:
    if val is None or val == "":
        return "?"
    if isinstance(val, str):
        return val.strip()
    try:
        sec = int(round(float(val)))
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
    except (TypeError, ValueError):
        return str(val)


def pick(d: dict, *keys, default=""):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return default


def walk_albums(node, path_prefix="", parent_meta=None):
    """Ищет словари со списком треков, наследуя artist/album/year от родителей."""
    meta = dict(parent_meta or {})
    if isinstance(node, dict):
        for k in ("artist", "album_artist", "albumartist", "album", "year", "date"):
            if node.get(k) not in (None, ""):
                meta[k] = node[k]

        tracks = pick(node, "tracks", "files", "items", default=None)
        if isinstance(tracks, list) and tracks and isinstance(tracks[0], dict):
            merged = dict(node)
            for k, v in meta.items():
                if merged.get(k) in (None, ""):
                    merged[k] = v
            yield path_prefix, merged, tracks
            return

        for k, v in node.items():
            sub = f"{path_prefix}/{k}" if path_prefix else str(k)
            yield from walk_albums(v, sub, meta)

    elif isinstance(node, list):
        for item in node:
            yield from walk_albums(item, path_prefix, meta)


def compact_file(src: Path):
    data = json.loads(src.read_text(encoding="utf-8"))
    sum_lines = []
    full_lines = []

    for prefix, album, tracks in walk_albums(data):
        artist = pick(album, "artist", "album_artist", "albumartist", default="")
        title = pick(album, "album", "title", "name", default="")
        year = pick(album, "year", "date", default="")
        total = pick(album, "total_duration", "duration", "total_length", "length", default=None)

        if total is None:
            secs = [
                v for t in tracks
                if isinstance(
                    (v := pick(t, "duration_sec", "duration_seconds", "duration", "length", default=None)),
                    (int, float),
                )
            ]
            total_str = fmt_time(sum(secs)) if len(secs) == len(tracks) and secs else "?"
        else:
            total_str = fmt_time(total)

        if artist:
            header = f"{artist} — {title or prefix}"
        elif prefix and title and title not in prefix:
            header = f"{prefix} / {title}"
        else:
            header = prefix or title

        if year:
            header += f" ({year})"
        header += f" | {total_str} | {len(tracks)} tr."
        sum_lines.append(header)

        t_parts = []
        for idx, t in enumerate(tracks, 1):
            num = pick(t, "track", "track_number", "number", "no", default=idx)
            t_title = pick(t, "title", "name", "filename", "file", default="?")
            t_dur = fmt_time(
                pick(t, "duration", "duration_formatted", "duration_sec", "duration_seconds", "length", default=None)
            )
            t_parts.append(f"{num}.{t_title}({t_dur})")
        full_lines.append(f"{header} :: " + "; ".join(t_parts))

    if not sum_lines:
        preview = json.dumps(data, ensure_ascii=False)[:600]
        print(f"{src.name}: не удалось автоматически найти треки. Начало файла:\n{preview}\n")
        return

    out_sum = src.with_name(f"{src.stem}_albums.txt")
    out_full = src.with_name(f"{src.stem}_full.txt")
    out_sum.write_text("\n".join(sum_lines), encoding="utf-8")
    out_full.write_text("\n".join(full_lines), encoding="utf-8")

    print(f"{src.name} -> альбомов: {len(sum_lines)}")
    print(f"  {out_sum.name}: {out_sum.stat().st_size / 1024:.1f} KB, {len(sum_lines)} строк")
    print(f"  {out_full.name}: {out_full.stat().st_size / 1024:.1f} KB, {len(full_lines)} строк")


if __name__ == "__main__":
    files = [Path(p) for p in sys.argv[1:]] or sorted(Path(".").glob("*.json"))
    for f in files:
        if f.exists():
            compact_file(f)
