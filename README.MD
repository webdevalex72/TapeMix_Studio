# TapeMix Studio (`Export_tracklist`)

A local web application and set of Python CLI utilities for cataloging a lossless audio library, assembling two-sided cassette tape playlists (`.m3u`) tailored for **Keenetic Giga MiniDLNA / Pioneer N-50A**, generating J-card text, and safely cleaning up old playlist files across macOS SMB shares.

## Project Structure

| File | Description |
| --- | --- |
| `app.py` | FastAPI backend powering the local web app (`TapeMix Studio`), reusing the helper scripts below. |
| `static/index.html` | Single-page frontend UI (Russian labels) for playlist building, library browsing, J-card export, and playlist cleanup. |
| `export_tracklist.py` | CLI tool that scans an album/artist folder (including `.cue` sheets) and exports `tracklists.json` and `tracklists.md` into the current working directory. |
| `clean_playlists.py` | Interactive CLI tool that finds and safely removes playlist files (`.m3u`, `.m3u8`, `.pls`, `.xspf`, `.wpl`, `.asx`) and paired macOS AppleDouble (`._*`) files. |
| `make_m3u.py` | Standalone script for building Side A / Side B `.m3u` playlists from predefined Python track tuples (`SIDE_A` / `SIDE_B`). |
| `requirements.txt` | Python dependencies required to run the web app and metadata scanners. |
| `.gitignore` | Excludes generated files (`tracklists.md`, `tracklists.json`, `tracklists-*.json`, `*.m3u`, `*.m3u8`), local IDE config (`pyrefly.toml`), Python caches, virtual environments, and macOS/SMB metadata. |

## Installation

Python 3.10+ is recommended.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

If you only use `clean_playlists.py`, no third-party packages are required (standard library only).

## Usage

### 1. Web App (`TapeMix Studio`)

Start the local server:

```bash
python3 app.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser. Interactive OpenAPI docs are available at `http://127.0.0.1:8000/docs`.

Optional CLI flags:

```bash
python3 app.py --host 127.0.0.1 --port 8000
```

#### Tabs & Features

- **`Конструктор` (Builder):**
  - Pick the music share root (`/Volumes/MediaServer/Music` or `/Volumes/MediaServer-1/Music`) and target artist/album folder.
  - Select tape length (`C-90`, `C-60`, `C-100`, or custom `MM:SS`) and optional pause-time calculation (estimate only — no silence files are written).
  - Paste tracklists in multiple formats (Python tuples, Markdown tables, J-card text, `tracklists.md`, or plain track titles — including dash-separated durations like `— 4:43`), or import directly from `make_m3u.py`.
  - Automatic `SIDE A` / `SIDE B` detection, fuzzy track matching against the scanned library, alternate-version selectors, and duplicate detection (file by `rel_from_root`, title, and core title).
  - **Cross-folder playlist support:** tracks are identified relative to the selected `Music` root (`rel_from_root`). When a side combines tracks from different folders, `.m3u` is automatically saved into their common parent directory so all track lines stay relative without `../`.
  - Automatic `.m3u` naming in the format `00A - <Artist> C90.m3u` and `00B - <Artist> C90.m3u` (leading `00A`/`00B` keeps playlists at the top of the Keenetic DLNA list). Artist name is inferred from the side's tracks, the other side, the dominant library artist (`>= 60%`), or the folder name, and updates automatically as tracks are edited. Manual edits are preserved in `localStorage`; clearing the input re-enables auto-naming.
  - Built-in **J-card text generator** with spine, front, Side A/B track timings, and year legend.
- **`Медиатека` (Library):**
  - Search and filter all scanned tracks by title, artist, album/folder, or year; add tracks directly to Side A or Side B.
  - Trigger `export_tracklist.py` to generate `tracklists.json` and `tracklists.md`, and copy Markdown directly to the clipboard.
- **`Плейлисты` (Playlists Cleanup):**
  - Scan either the whole Music share or the current folder for playlist files (`.m3u`, `.m3u8`, `.pls`, `.xspf`, `.wpl`, `.asx`).
  - Preview file contents before deletion and safely remove selected files along with their paired `._*` AppleDouble files.

### 2. Export Tracklists (`export_tracklist.py`)

Run from the project folder and pass a path (on macOS you can type `python3 export_tracklist.py ` with a trailing space and drag a folder from Finder into Terminal):

```bash
python3 export_tracklist.py "/Volumes/MediaServer-1/Music/Artist Folder"
```

- Supports `.flac`, `.dsf`, `.dff`, `.wav`, `.aiff`, `.aif`, `.m4a`, `.mp3`, `.ogg`, `.opus`, `.ape`, `.wv`, `.tak`, `.tta`, plus `.cue` sheets.
- Writes `tracklists.json` and `tracklists.md` to the current working directory so the music library itself stays clean.
- Both output files are ignored by Git via `.gitignore`.

### 3. Clean Playlists (`clean_playlists.py`)

Interactively scan and delete playlists across a directory tree:

```bash
# Auto-detect /Volumes/MediaServer/Music or /Volumes/MediaServer-1/Music
python3 clean_playlists.py

# Preview matches without deleting anything
python3 clean_playlists.py "/Volumes/MediaServer/Music" --dry-run

# Restrict to specific extensions
python3 clean_playlists.py "/Volumes/MediaServer/Music" --ext .m3u,.pls
```

- Iteratively walks directories without following symlinks.
- Skips macOS/Linux/NAS system folders (`.Spotlight-V100`, `.Trashes`, `.fseventsd`, `.TemporaryItems`, `#recycle`, `@eaDir`) and `._*` AppleDouble files during discovery.
- Pressing `Enter` skips deletion by default; deleting a playlist also removes its paired `._<filename>` sidecar if present.

### 4. Standalone `.m3u` Generator (`make_m3u.py`)

Builds Side A and Side B `.m3u` files directly from the `SIDE_A` and `SIDE_B` tuple lists defined in `make_m3u.py`:

```bash
python3 make_m3u.py
# Or specify a custom artist folder:
python3 make_m3u.py "/Volumes/MediaServer-1/Music/Fav_NEW/Artist"
```

The web app can also import `SIDE_A` / `SIDE_B` and `DEFAULT_ROOT` from `make_m3u.py` safely using Python AST parsing (without executing the script).

## API Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/` | Serves `static/index.html`. |
| `GET` | `/api/config` | Returns detected Music roots, supported playlist extensions, and `make_m3u.py` status. |
| `GET` | `/api/browse` | Lists subdirectories inside the selected Music root. |
| `POST` | `/api/scan` | Scans and caches audio track metadata for the selected folder (scoped by Music root). |
| `POST` | `/api/export-tracklist` | Runs `export_tracklist.py` and returns the generated Markdown summary. |
| `GET` | `/api/import-make-m3u` | Reads `SIDE_A`, `SIDE_B`, and `DEFAULT_ROOT` from `make_m3u.py` via AST. |
| `POST` | `/api/parse-and-match` | Parses pasted tracklists and matches rows against the scanned library. |
| `POST` | `/api/save-m3u` | Writes a `.m3u` file (UTF-8, LF, relative paths, no `#EXTM3U` or silence tracks); supports `tracks_from_root` and auto-saves cross-folder mixes to their common parent directory (`save_in_common_parent`). |
| `POST` | `/api/playlists/scan` | Finds playlist files matching the selected extensions. |
| `POST` | `/api/playlists/preview` | Returns metadata and a text preview for a playlist file. |
| `POST` | `/api/playlists/delete` | Deletes selected playlist files and paired `._*` AppleDouble sidecars. |

## Notes & Compatibility

- **Keenetic Giga MiniDLNA / Pioneer N-50A:** Playlists are saved with the `.m3u` extension (`.m3u8` is normalized to `.m3u`) in plain UTF-8 (LF) with relative paths, without `#EXTM3U` headers or silence files. Cross-folder mixes are placed in the tracks' common parent directory so MiniDLNA never has to traverse `../`. If the player does not show new playlists right away, restart the Media Server service on the Keenetic router.
- **Single-file `.cue` images:** MiniDLNA / `.m3u` cannot split a single-file album image into individual tracks; the UI warns when `.cue`-only folders are detected.
- **SMB mount paths:** macOS may remount the same network share as `/Volumes/MediaServer/Music` or `/Volumes/MediaServer-1/Music`. Both paths are handled automatically across the web app and `clean_playlists.py`, and scan caches are isolated per root.
- **IDE type checker (Pyrefly / Conda):** If the IDE reports unresolved imports (e.g. `uvicorn`) when using a Conda/Miniconda interpreter outside `.venv`, create a local `pyrefly.toml` (ignored by Git) with explicit `python-interpreter-path` and `site-package-path` entries pointing to your environment.