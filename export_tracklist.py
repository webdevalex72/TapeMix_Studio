import argparse
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from mutagen import File as MutagenFile

AUDIO_EXTS = {
    ".flac", ".dsf", ".dff", ".wav", ".aiff", ".aif",
    ".m4a", ".mp3", ".ogg", ".opus", ".ape", ".wv", ".tak", ".tta",
}

SKIP_DIRS = {
    "@eadir",
    "#recycle",
    ".spotlight-v100",
    ".trashes",
    ".fseventsd",
    ".appledouble",
    "__pycache__",
    ".git",
}

CODEC_MAP = {
    "FLAC": "FLAC",
    "OggFLAC": "OggFLAC",
    "DSF": "DSF",
    "WAVE": "WAV",
    "AIFF": "AIFF",
    "WavPack": "WavPack",
    "MonkeysAudio": "APE",
    "MP3": "MP3",
    "OggVorbis": "Vorbis",
    "OggOpus": "Opus",
    "TAK": "TAK",
    "TrueAudio": "TTA",
}

LOSSY_CODECS = {"MP3", "AAC", "Vorbis", "Opus"}

DSD_RATES = {
    2822400: "DSD64",
    5644800: "DSD128",
    11289600: "DSD256",
    22579200: "DSD512",
}


def fmt_time(sec: float) -> str:
    total = round(sec)
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def extract_year(val: str) -> str:
    m = re.search(r"\b(\d{4})\b", val or "")
    return m.group(1) if m else ""


def sort_int(val: str) -> int:
    m = re.match(r"^\s*(\d+)", val or "")
    return int(m.group(1)) if m else 9999


def strip_quotes(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        return s[1:-1].strip()
    return s


def read_text_auto(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def get_tag(tags: Any, *keys: str, default: str = "") -> str:
    if not tags:
        return default
    for k in keys:
        try:
            if k not in tags:
                continue
            val = tags[k]
        except (ValueError, KeyError, TypeError):
            continue
        if hasattr(val, "text"):  # ID3 (MP3, DSF, DFF, AIFF, WAV)
            return str(val.text[0]).strip() if val.text else default
        if isinstance(val, (list, tuple)) and val:
            item = val[0]
            return str(item[0]).strip() if isinstance(item, tuple) else str(item).strip()
        return str(val).strip()
    return default


def read_meta_tags(audio: Any, path: Path) -> dict[str, str]:
    tags = audio.tags or {}
    lower_tags: dict[str, Any] = {}
    if hasattr(tags, "items"):
        for k, v in tags.items():
            lower_tags[str(k).lower()] = v

    track_raw = (
        get_tag(tags, "TRCK", "trkn")
        or get_tag(lower_tags, "tracknumber", "track")
    )
    disc_raw = (
        get_tag(tags, "TPOS", "disk")
        or get_tag(lower_tags, "discnumber", "disc")
    )
    title = (
        get_tag(tags, "TIT2", "©nam")
        or get_tag(lower_tags, "title")
        or path.stem
    )
    artist = (
        get_tag(tags, "TPE1", "©ART")
        or get_tag(lower_tags, "artist")
    )
    album_artist = (
        get_tag(tags, "TPE2", "aART")
        or get_tag(lower_tags, "albumartist", "album artist")
    )
    album = (
        get_tag(tags, "TALB", "©alb")
        or get_tag(lower_tags, "album")
        or path.parent.name
    )
    year = extract_year(
        get_tag(tags, "TDRC", "TYER", "©day")
        or get_tag(lower_tags, "date", "year")
    )

    return {
        "disc": disc_raw.split("/")[0].strip() if disc_raw else "",
        "track": track_raw.split("/")[0].strip() if track_raw else "",
        "title": title,
        "artist": artist,
        "album_artist": album_artist,
        "album": album,
        "year": year,
    }


def extract_tech_info(audio: Any, path: Path, duration: float) -> dict[str, Any]:
    cls_name = audio.__class__.__name__
    info = audio.info
    st = path.stat()
    size_bytes = st.st_size
    mtime = st.st_mtime

    if cls_name == "MP4":
        raw_codec = str(getattr(info, "codec", "") or "").lower()
        if raw_codec.startswith("alac"):
            codec = "ALAC"
        elif raw_codec.startswith("mp4a"):
            codec = "AAC"
        else:
            codec = str(getattr(info, "codec_description", "") or "MP4")
    elif cls_name == "DSDIFF":
        comp = str(getattr(info, "compression", "") or "").strip()
        codec = f"DFF ({comp})" if comp else "DFF"
    else:
        codec = CODEC_MAP.get(cls_name, path.suffix.lstrip(".").upper() or cls_name)

    sample_rate = getattr(info, "sample_rate", None)
    if sample_rate is None and cls_name == "OggOpus":
        sample_rate = 48000
    sample_rate = int(sample_rate) if sample_rate else None

    bits_per_sample = getattr(info, "bits_per_sample", None)
    bits_per_sample = int(bits_per_sample) if bits_per_sample else None
    if codec in LOSSY_CODECS:
        bits_per_sample = None

    channels = getattr(info, "channels", None)
    channels = int(channels) if channels else None

    raw_br = getattr(info, "bitrate", 0) or 0
    if raw_br > 0:
        bitrate_kbps = round(raw_br / 1000)
    elif duration > 0:
        bitrate_kbps = round((size_bytes * 8) / duration / 1000)
    else:
        bitrate_kbps = None

    if codec == "DSF" or codec.startswith("DFF"):
        if sample_rate in DSD_RATES:
            format_label = f"{codec} {DSD_RATES[sample_rate]}"
        elif sample_rate:
            format_label = f"{codec} {sample_rate / 1_000_000:.2f} MHz"
        else:
            format_label = codec
    elif bits_per_sample and sample_rate:
        format_label = f"{codec} {bits_per_sample}-bit/{sample_rate / 1000:g} kHz"
    elif bitrate_kbps and sample_rate:
        format_label = f"{codec} {bitrate_kbps} kbps/{sample_rate / 1000:g} kHz"
    else:
        format_label = codec

    return {
        "codec": codec,
        "bit_depth": bits_per_sample,
        "sample_rate": sample_rate,
        "bitrate_kbps": bitrate_kbps,
        "channels": channels,
        "format": format_label,
        "size_bytes": size_bytes,
        "mtime": mtime,
    }


def read_audio_file(path: Path) -> tuple[dict[str, str], dict[str, Any], float] | None:
    try:
        audio = MutagenFile(path)
    except Exception as exc:
        print(f"[Пропущен] {path}: {exc}", file=sys.stderr)
        return None
    if audio is None or not getattr(audio, "info", None):
        return None

    dur = float(getattr(audio.info, "length", 0.0) or 0.0)
    meta = read_meta_tags(audio, path)
    tech = extract_tech_info(audio, path, dur)
    return meta, tech, dur


def parse_cue_time(ts: str) -> float:
    mm, ss, ff = map(int, ts.strip().split(":"))
    return mm * 60 + ss + ff / 75.0


def parse_single_image_cue(cue_path: Path) -> dict[str, Any] | None:
    text = read_text_auto(cue_path)
    file_refs: list[str] = []
    album_meta = {"title": "", "performer": "", "year": ""}
    tracks: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        m_file = re.match(r'^FILE\s+"([^"]+)"(?:\s+\S+)?\s*$', line, re.IGNORECASE)
        if not m_file:
            m_file = re.match(
                r"^FILE\s+(.+?)\s+(?:WAVE|MP3|AIFF|BINARY|MOTOROLA)\s*$",
                line,
                re.IGNORECASE,
            )
        if m_file:
            file_refs.append(m_file.group(1).strip())
            current = None
            continue

        m_track = re.match(r"^TRACK\s+(\d+)\s+AUDIO\b", line, re.IGNORECASE)
        if m_track:
            current = {
                "track": int(m_track.group(1)),
                "title": "",
                "performer": "",
                "index01": None,
            }
            tracks.append(current)
            continue

        if current is None:
            m_title = re.match(r"^TITLE\s+(.+)$", line, re.IGNORECASE)
            if m_title:
                album_meta["title"] = strip_quotes(m_title.group(1))
                continue
            m_perf = re.match(r"^PERFORMER\s+(.+)$", line, re.IGNORECASE)
            if m_perf:
                album_meta["performer"] = strip_quotes(m_perf.group(1))
                continue
            m_date = re.match(r"^REM\s+DATE\s+(.+)$", line, re.IGNORECASE)
            if m_date:
                album_meta["year"] = extract_year(m_date.group(1))
                continue
        else:
            m_title = re.match(r"^TITLE\s+(.+)$", line, re.IGNORECASE)
            if m_title:
                current["title"] = strip_quotes(m_title.group(1))
                continue
            m_perf = re.match(r"^PERFORMER\s+(.+)$", line, re.IGNORECASE)
            if m_perf:
                current["performer"] = strip_quotes(m_perf.group(1))
                continue
            m_idx = re.match(r"^INDEX\s+01\s+(\d+:\d{2}:\d{2})\b", line, re.IGNORECASE)
            if m_idx:
                current["index01"] = parse_cue_time(m_idx.group(1))
                continue

    # Интересуют только single-file образы (1 FILE и >= 2 аудио-треков с INDEX 01)
    unique_refs = {ref.lower() for ref in file_refs}
    if len(unique_refs) != 1 or len(tracks) < 2:
        return None
    if any(t["index01"] is None for t in tracks):
        return None

    tracks.sort(key=lambda t: t["track"])
    return {
        "file_ref": file_refs[0],
        "album_meta": album_meta,
        "tracks": tracks,
    }


def match_cue_to_audio(cue: dict[str, Any], audio_files: list[Path]) -> Path | None:
    ref_name = Path(cue["file_ref"]).name.lower()
    ref_stem = Path(cue["file_ref"]).stem.lower()

    for f in audio_files:
        if f.name.lower() == ref_name:
            return f

    # Если в .cue указан .wav, а образ пережат в .flac/.ape/.wv с тем же именем
    stem_matches = [f for f in audio_files if f.stem.lower() == ref_stem]
    if len(stem_matches) == 1:
        return stem_matches[0]
    return None


def build_album_entry(
    folder: Path,
    root: Path,
    album_label: str,
    tracks: list[dict[str, Any]],
    total_size_bytes: int,
    source: str,
    album_artist_hint: str = "",
    music_root: Path | None = None,
) -> dict[str, Any]:
    total_sec = sum(t["duration_sec"] for t in tracks)
    album_name = next((t["album"] for t in tracks if t["album"]), folder.name)
    album_year = next((t["year"] for t in tracks if t["year"]), "")
    album_artist = album_artist_hint or next((t["artist"] for t in tracks if t["artist"]), "")
    formats = sorted({t["format"] for t in tracks if t["format"]})

    if music_root is not None:
        rel_path = "" if folder == music_root else folder.relative_to(music_root).as_posix()
    else:
        rel_path = folder.relative_to(root).as_posix() if folder != root else folder.name

    return {
        "folder": album_label,
        "rel_path": rel_path,
        "artist": album_artist,
        "album": album_name,
        "year": album_year,
        "source": source,
        "formats": formats,
        "total_size_mb": round(total_size_bytes / (1024 * 1024), 2),
        "track_count": len(tracks),
        "total_duration": fmt_time(total_sec),
        "total_sec": round(total_sec, 2),
        "tracks": tracks,
    }


def make_track_dict(
    disc: str,
    track_no: str,
    title: str,
    artist: str,
    album: str,
    year: str,
    dur: float,
    tech: dict[str, Any],
    size_mb: float | None,
    *,
    file_rel_path: str | None = None,
    file_size: int | None = None,
    file_mtime: float | None = None,
) -> dict[str, Any]:
    return {
        "disc": disc,
        "track": track_no,
        "title": title,
        "artist": artist,
        "album": album,
        "year": year,
        "duration": fmt_time(dur),
        "duration_sec": round(dur, 2),
        "codec": tech["codec"],
        "bit_depth": tech["bit_depth"],
        "sample_rate": tech["sample_rate"],
        "bitrate_kbps": tech["bitrate_kbps"],
        "channels": tech["channels"],
        "format": tech["format"],
        "size_mb": size_mb,
        "file_rel_path": file_rel_path,
        "file_size": file_size,
        "file_mtime": file_mtime,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Экспорт tracklists.json и tracklists.md из папки с музыкой"
    )
    parser.add_argument("target", help="Путь к папке с альбомами для сканирования")
    parser.add_argument(
        "--music-root",
        help="Корневая папка Music: сохраняет rel_path и file_rel_path/file_size/file_mtime относительно неё",
    )
    parser.add_argument(
        "--out-json",
        help="Путь к выходному JSON-файлу (по умолчанию ./tracklists.json)",
    )
    parser.add_argument(
        "--out-md",
        help="Путь к выходному Markdown-файлу (по умолчанию ./tracklists.md)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    root = Path(args.target).expanduser().resolve()
    if not root.is_dir():
        print(f"Папка не найдена: {root}", file=sys.stderr)
        sys.exit(1)

    music_root: Path | None = None
    if args.music_root:
        music_root = Path(args.music_root).expanduser().resolve()
        if not music_root.is_dir():
            print(f"Корневая папка Music не найдена: {music_root}", file=sys.stderr)
            sys.exit(1)
        try:
            root.relative_to(music_root)
        except ValueError:
            print(
                f"Ошибка: папка {root} не находится внутри --music-root {music_root}",
                file=sys.stderr,
            )
            sys.exit(1)

    by_folder_audio: dict[Path, list[Path]] = defaultdict(list)
    by_folder_cues: dict[Path, list[Path]] = defaultdict(list)

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".")
        )
        folder = Path(dirpath)
        for name in sorted(filenames):
            if name.startswith("._") or name.startswith("."):
                continue
            p = folder / name
            if p.is_symlink():
                continue
            ext = p.suffix.lower()
            if ext in AUDIO_EXTS:
                by_folder_audio[folder].append(p)
            elif ext == ".cue":
                by_folder_cues[folder].append(p)

    result: list[dict[str, Any]] = []
    skipped = 0

    for folder, audio_files in sorted(by_folder_audio.items()):
        audio_files.sort(key=lambda x: x.name.lower())

        cue_map: dict[Path, dict[str, Any]] = {}
        for cue_path in by_folder_cues.get(folder, []):
            try:
                parsed = parse_single_image_cue(cue_path)
            except Exception as exc:
                print(f"[Ошибка CUE] {cue_path}: {exc}", file=sys.stderr)
                continue
            if not parsed:
                continue
            matched = match_cue_to_audio(parsed, audio_files)
            if matched and matched not in cue_map:
                cue_map[matched] = parsed

        # Обрабатываем однофайловые образы с .cue:
        # file_rel_path намеренно оставляем None, чтобы не подставить целый образ вместо трека.
        for img_path, cue in sorted(cue_map.items(), key=lambda kv: kv[0].name.lower()):
            res = read_audio_file(img_path)
            if not res:
                skipped += 1
                continue
            meta, tech, image_dur = res
            cmeta = cue["album_meta"]
            alb_title = cmeta["title"] or meta["album"] or folder.name
            alb_year = cmeta["year"] or meta["year"]
            alb_artist = cmeta["performer"] or meta["album_artist"] or meta["artist"]

            tracks: list[dict[str, Any]] = []
            cue_tracks = cue["tracks"]
            for i, ct in enumerate(cue_tracks):
                start = ct["index01"]
                end = cue_tracks[i + 1]["index01"] if i + 1 < len(cue_tracks) else image_dur
                dur = max(0.0, end - start)
                tracks.append(
                    make_track_dict(
                        disc=meta["disc"],
                        track_no=f"{ct['track']:02d}",
                        title=ct["title"] or f"Track {ct['track']:02d}",
                        artist=ct["performer"] or alb_artist,
                        album=alb_title,
                        year=alb_year,
                        dur=dur,
                        tech=tech,
                        size_mb=None,
                    )
                )

            label = folder.name if len(cue_map) == 1 else f"{folder.name} [{img_path.stem}]"
            result.append(
                build_album_entry(
                    folder=folder,
                    root=root,
                    album_label=label,
                    tracks=tracks,
                    total_size_bytes=tech["size_bytes"],
                    source="cue",
                    album_artist_hint=alb_artist,
                    music_root=music_root,
                )
            )

        # Оставшиеся файлы читаем как обычные потрековые альбомы
        plain_files = [f for f in audio_files if f not in cue_map]
        if plain_files:
            loaded: list[tuple[Path, dict[str, str], dict[str, Any], float]] = []
            for f in plain_files:
                res = read_audio_file(f)
                if not res:
                    skipped += 1
                    continue
                meta, tech, dur = res
                loaded.append((f, meta, tech, dur))

            if loaded:
                loaded.sort(
                    key=lambda item: (
                        sort_int(item[1]["disc"]),
                        sort_int(item[1]["track"]),
                        item[0].name.lower(),
                    )
                )
                tracks = []
                total_bytes = 0
                album_artist_hint = ""
                for f_path, meta, tech, dur in loaded:
                    total_bytes += tech["size_bytes"]
                    if not album_artist_hint and meta["album_artist"]:
                        album_artist_hint = meta["album_artist"]
                    file_rel = (
                        f_path.relative_to(music_root).as_posix()
                        if music_root is not None
                        else None
                    )
                    tracks.append(
                        make_track_dict(
                            disc=meta["disc"],
                            track_no=meta["track"],
                            title=meta["title"],
                            artist=meta["artist"],
                            album=meta["album"],
                            year=meta["year"],
                            dur=dur,
                            tech=tech,
                            size_mb=round(tech["size_bytes"] / (1024 * 1024), 2),
                            file_rel_path=file_rel,
                            file_size=tech["size_bytes"],
                            file_mtime=tech["mtime"],
                        )
                    )

                result.append(
                    build_album_entry(
                        folder=folder,
                        root=root,
                        album_label=folder.name,
                        tracks=tracks,
                        total_size_bytes=total_bytes,
                        source="tracks",
                        album_artist_hint=album_artist_hint,
                        music_root=music_root,
                    )
                )

    result.sort(key=lambda a: (sort_int(a["year"]), a["rel_path"].lower()))

    md_lines: list[str] = []
    for alb in result:
        header = f"## {alb['album']}" + (f" ({alb['year']})" if alb["year"] else "")
        fmt_str = ", ".join(alb["formats"]) if alb["formats"] else "—"
        src_note = " | Источник: CUE" if alb["source"] == "cue" else ""
        md_lines.append(header)
        md_lines.append(
            f"Треков: {alb['track_count']} | Длительность: **{alb['total_duration']}** | "
            f"Формат: {fmt_str} | Размер: {alb['total_size_mb']:.2f} МБ{src_note}\n"
        )
        mixed_fmt = len(alb["formats"]) > 1
        if mixed_fmt:
            md_lines.append("| # | Исполнитель | Название | Длительность | Формат |")
            md_lines.append("|---|---|---|---|---|")
        else:
            md_lines.append("| # | Исполнитель | Название | Длительность |")
            md_lines.append("|---|---|---|---|")

        for t in alb["tracks"]:
            num = f"{t['disc']}-{t['track']}" if t["disc"] else t["track"]
            art = t["artist"].replace("|", "\\|")
            ttl = t["title"].replace("|", "\\|")
            if mixed_fmt:
                md_lines.append(f"| {num} | {art} | {ttl} | {t['duration']} | {t['format']} |")
            else:
                md_lines.append(f"| {num} | {art} | {ttl} | {t['duration']} |")
        md_lines.append("")

    out_json = Path(args.out_json).expanduser() if args.out_json else Path.cwd() / "tracklists.json"
    out_md = Path(args.out_md).expanduser() if args.out_md else Path.cwd() / "tracklists.md"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_md.parent.mkdir(parents=True, exist_ok=True)

    out_json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    out_md.write_text("\n".join(md_lines), encoding="utf-8")

    total_tracks = sum(a["track_count"] for a in result)
    total_dur = fmt_time(sum(a["total_sec"] for a in result))
    fmt_counts = Counter(f for a in result for f in a["formats"])
    print(f"Готово: альбомов — {len(result)}, треков — {total_tracks}, общее время — {total_dur}")
    if fmt_counts:
        print("Форматы: " + ", ".join(f"{k} ({v})" for k, v in fmt_counts.most_common()))
    if skipped:
        print(f"Пропущено файлов с ошибкой: {skipped}")
    print(f"JSON: {out_json}")
    print(f"Markdown: {out_md}")


if __name__ == "__main__":
    main()