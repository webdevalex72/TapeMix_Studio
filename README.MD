# TapeMix Studio

A local web application and set of Python CLI utilities for cataloging a lossless audio library with SQLite FTS5, assembling two-sided cassette tape playlists (`.m3u`) tailored for **Keenetic Giga MiniDLNA / Pioneer N-50A** (and cassette decks like the **Sony TC-K970ES**), generating J-card text, checking MiniDLNA indexing readiness, and safely cleaning up old playlist files across macOS SMB shares.

## Architecture Overview

TapeMix Studio follows a **Clean Architecture** layout on the backend and buildless **native ES modules** on the frontend:

- **Backend (`backend/`):**
  - `domain/` — pure Python standard-library entities (`@dataclass(frozen=True)`), domain errors, tracklist parser, matcher, `.m3u` rules, and MiniDLNA status classifier.
  - `application/` — narrow `Protocol` ports (including `SingleFileScannerPort` and `DlnaPlaylistIndexPort`) and framework-free use cases.
  - `adapters/` — FastAPI HTTP routes/DTOs/error handlers (`inbound/`) and concrete I/O implementations (`outbound/`): root/symlink guard, thread-safe TTL SMB scanner, atomic `.m3u` writer, read-only SQLite FTS5 catalog, read-only MiniDLNA `PLAYLISTS` index reader, and Anti-Corruption Layer wrappers around the legacy CLI scripts.
- **Composition Root (`app.py`):** wires adapters into use cases via `build_container()` / `create_app()` and serves the FastAPI app and static UI.
- **Frontend (`static/`):** no build step (`npm`/`Vite` not required). State lives in a small Pub/Sub store (`static/js/store.js`), pure calculations stay under `static/js/domain/`, HTTP calls go through `static/js/services/api.js`, and the four tabs act as humble views.

## Project Structure

| Path | Description |
| --- | --- |
| `app.py` | FastAPI composition root powering the local web app (`TapeMix Studio`), serving `/static` and `/docs`. |
| `backend/settings.py` | Runtime configuration (`AppSettings`, `load_settings()`). |
| `backend/domain/` | Pure stdlib models (`models.py`), errors (`errors.py`), text normalization (`text_norm.py`), parser (`parser.py`), matcher (`matcher.py`), and `.m3u` rules (`m3u_rules.py`). |
| `backend/application/` | Port contracts (`ports.py`) and use cases (`use_cases/library.py`, `builder.py`, `catalog.py`, `playlists.py`). |
| `backend/adapters/inbound/` | FastAPI routers (`routes_library.py`, `routes_builder.py`, `routes_catalog.py`, `routes_playlists.py`), Pydantic DTOs/serializers (`schemas.py`), DI container (`deps.py`), and `error_handlers.py`. |
| `backend/adapters/outbound/` | `path_guard.py`, `smb_scanner.py` (TTL cache + single-file scan), `sqlite_catalog.py` (read-only FTS5 + release locator), `m3u_file_writer.py` (atomic UTF-8 LF writer), `dlna_index.py` (read-only `.dlna_files.db` `PLAYLISTS`), and ACL wrappers for `clean_playlists.py`, `export_tracklist.py`, and `make_m3u.py`. |
| `static/index.html` | Single-page frontend shell (Russian UI labels) for the 4 tabs and modals. |
| `static/css/styles.css` | Application styles. |
| `static/js/` | Native ES modules: `main.js`, `config.js`, `store.js`, `domain/` (`tape.js`, `duplicates.js`, `naming.js`, `jcard.js`), `services/` (`api.js`, `prefs.js`), `ui/` (`dom.js`, `toast.js`, `modal.js`, `folder_modal.js`, `jcard_modal.js`), and `tabs/` (`builder.js`, `library.js`, `catalog.js`, `playlists.js`). |
| `build_catalog_db.py` | CLI tool to build, migrate (`--backfill-paths`), incrementally sync (`--sync`), search (`--search`), and export Markdown (`--export-md`) from `music_catalog.db`. |
| `export_tracklist.py` | CLI tool that scans an album/artist folder (including single-file `.cue` sheets) and exports `tracklists.json` and `tracklists.md`; optionally captures root-relative paths and stat metadata for the catalog DB. |
| `clean_playlists.py` | Interactive CLI tool that finds and safely removes playlist files (`.m3u`, `.m3u8`, `.pls`, `.xspf`, `.wpl`, `.asx`) and paired macOS AppleDouble (`._*`) files. |
| `make_m3u.py` | Standalone script for building Side A / Side B `.m3u` playlists from predefined Python track tuples (`SIDE_A` / `SIDE_B`). |
| `export_compact_catalog.py`, `compact_tracklists.py` | Auxiliary scripts for compact catalog and tracklist exports. |
| `tests/` | Standard-library `unittest` suite covering parsing, matching, `.m3u` rules, save safety, catalog direct/single-file lookup, backfill, delta-sync, and MiniDLNA status checks. |
| `requirements.txt` | Python dependencies required to run the web app and audio metadata scanners. |
| `.gitignore` | Excludes local SQLite DBs (`music_catalog.db`, `*.db*`, `*.sqlite3`), generated tracklists and playlists (`tracklists*`, `*.txt` except `!requirements.txt`, `*.m3u`, `*.m3u8`), `old_files/`, `pyrefly.toml`, Python caches, virtual environments, temp files (`*.tmp`, `~tapemix_*`), and macOS/SMB metadata. |

Architecture notes are also kept in `tapemix_studio_v2_clean_architecture.md` and `adr_001_dlna_keenetic_vs_music_catalog_db.md`.

## Installation

Python 3.10+ is recommended (tested on Python 3.12 and 3.13).

    python3 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt

If you only use `clean_playlists.py`, no third-party packages are required (standard library only).

## Usage

### 1. Web App (`TapeMix Studio`)

Start the local server:

    python3 app.py

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser. Interactive OpenAPI docs are available at `http://127.0.0.1:8000/docs` (ReDoc is disabled).

Optional CLI flags:

    python3 app.py --host 127.0.0.1 --port 8000

#### Tabs & Features

- **`Конструктор` (Builder):**
  - Pick the music share root (`/Volumes/MediaServer/Music` or `/Volumes/MediaServer-1/Music`) and target artist/album folder via the folder browser modal (which hints when audio files, `.cue` sheets, or `tracklists.json` are present).
  - Select tape length (`C-90`, `C-60`, `C-100`, or custom `MM:SS`) and optional pause-time calculation (estimate only — no silence files are written).
  - Paste tracklists in multiple formats (Python tuples, Markdown tables, J-card text, `tracklists.md`, or plain track titles — including dash-separated durations like `— 4:43`), or import directly from `make_m3u.py`.
  - Automatic `SIDE A` / `SIDE B` detection, fuzzy track matching against the scanned library, alternate-version selectors, and duplicate detection (file by `rel_from_root`, title, and core title).
  - **Cross-folder playlist support:** tracks are identified relative to the selected `Music` root (`rel_from_root`). When a side combines tracks from different folders, `.m3u` is automatically saved into their common parent directory so all track lines stay relative without `../`.
  - **Atomic writes & overwrite protection:** playlists are written atomically (`~tapemix_*` temp file replaced via `os.replace`). If a file already exists, the API returns HTTP `409` and the UI asks for confirmation before overwriting.
  - Automatic `.m3u` naming in the format `00A - <Artist> C90.m3u` and `00B - <Artist> C90.m3u` (leading `00A`/`00B` keeps playlists at the top of the Keenetic DLNA list). Artist name is inferred from the side's tracks, the other side, the dominant library artist (`>= 60%`), or the folder name, and updates automatically as tracks are edited. Manual edits are preserved in `localStorage`; clearing the input re-enables auto-naming. Legacy `00A/00B - Mixtape ...` auto-names from older prefs are automatically reset.
  - Built-in **J-card text generator** with spine, front, Side A/B track timings, and year legend.
- **`Медиатека` (Library):**
  - Search and filter all scanned tracks by title, artist, album/folder, or year; view aggregate stats (including cached indicator `(из кэша)`), force rescan, and add tracks directly to Side A or Side B.
  - Trigger `export_tracklist.py` to generate `tracklists.json` and `tracklists.md`, and copy Markdown directly to the clipboard.
- **`Каталог БД` (Catalog DB — SQLite FTS5):**
  - Full-text FTS5 search across the entire indexed library (`music_catalog.db`, ignored by Git) without walking SMB.
  - Filter by category (`HiRes`, `FAV`, `FAVNEW`, `Collection`, `Research`, etc.) and toggle Hi-Res-only results.
  - **`+ A` / `+ B` direct track lookup:** sends `file_rel_path` to `/api/catalog/locate-track`, reading only the target file via `SingleFileScannerPort` when available. If a file was renamed inside the same folder, moved, or comes from an older DB row without `file_rel_path`, it safely falls back to scanning the parent folder or locating the release directory.
- **`Плейлисты` (Playlists Cleanup & MiniDLNA Readiness):**
  - Scan either the whole Music share or the current folder for playlist files (`.m3u`, `.m3u8`, `.pls`, `.xspf`, `.wpl`, `.asx`).
  - **Read-only `DLNA` status column:** checks `<root>/.dlna_files.db` (`PLAYLISTS` table) to show whether each playlist is indexed and ready for Pioneer N-50A (`DLNA found/items`, `DLNA устарел`, `Нет в DLNA`, or `DLNA н/д`), along with summary counts, indexing timestamps in tooltips, and a `⚠` warning when MiniDLNA double-escapes `&` as `&amp;amp;`.
  - Preview file contents before deletion and safely delete single or multiple selected files (with explicit confirmation and paired `._*` AppleDouble sidecar cleanup).

### 2. Export Tracklists (`export_tracklist.py`)

Run from the project folder and pass a path (on macOS you can type `python3 export_tracklist.py ` with a trailing space and drag a folder from Finder into Terminal):

    python3 export_tracklist.py "/Volumes/MediaServer-1/Music/Artist Folder"

Optional flags for feeding `music_catalog.db` with exact track paths and file metadata (CLI remains backward-compatible when omitted):

    ROOT="/Volumes/MediaServer-1/Music"

    python3 export_tracklist.py "$ROOT/Hi-Res" \
      --music-root "$ROOT" \
      --out-json json_lists/tracklists_HiRes.json \
      --out-md   json_lists/tracklists_HiRes.md

- Supports `.flac`, `.dsf`, `.dff`, `.wav`, `.aiff`, `.aif`, `.m4a`, `.mp3`, `.ogg`, `.opus`, `.ape`, `.wv`, `.tak`, `.tta`, plus single-file `.cue` sheets (auto-detecting `utf-8-sig`, `cp1251`, and `latin-1`).
- Walks with `os.walk(..., followlinks=False)`, skipping symlinks, dotfiles, `._*` AppleDouble files, and NAS/OS system folders (`@eaDir`, `#recycle`, `.Spotlight-V100`, `.Trashes`, `.fseventsd`, `.AppleDouble`, `__pycache__`, `.git`), reading `stat()` once per file.
- With `--music-root`, writes canonical `rel_path`, `file_rel_path`, `file_size`, and `file_mtime` for individual track files while intentionally leaving `file_rel_path` as `null` for single-file `.cue` images.
- Defaults output to `./tracklists.json` and `./tracklists.md` (both ignored by Git via `.gitignore`).

### 3. SQLite FTS5 Catalog (`build_catalog_db.py`)

Manages the local `music_catalog.db` database (`artists`, `releases`, `release_categories`, `tracks` with `file_rel_path`/`file_size`/`file_mtime` and `idx_tracks_file_rel_path`, contentless FTS5 `tracks_fts` with `unicode61 remove_diacritics 2`, and `v_duplicate_editions`).

**Incremental delta-sync (daily use after adding albums or editing tags):**

    # Dry run (does not modify the database or run schema migrations)
    python3 build_catalog_db.py --db music_catalog.db \
      --sync --music-root /Volumes/MediaServer-1/Music \
      --dry-run --verbose

    # Apply incremental updates
    python3 build_catalog_db.py --db music_catalog.db \
      --sync --music-root /Volumes/MediaServer-1/Music

- Compares disk files against `tracks` by `(file_rel_path, file_size, file_mtime)` with macOS `NFC`/`NFD` normalization and skips `mutagen` reads for unchanged files.
- Re-reads only new or modified files, attaches bonus tracks to existing releases in the same folder, merges exact duplicate folders into `release_categories` (without triggering redundant FTS5 rebuilds for already-known duplicates), cleans up deleted tracks/empty releases/empty artists, and handles single-file `.cue` images.
- Default top-level folder to category mapping (extend or override with `--category-map Folder=Category`): `Hi-Res` -> `HiRes`, `Favorite` -> `FAV`, `Fav_NEW` -> `FAVNEW`, `Music Collection` -> `Collection`, `Research` -> `Research`.

**Full rebuild from JSON exports (with explicit source priority):**

    python3 build_catalog_db.py --db music_catalog.db --rebuild \
      --files \
        HiRes=json_lists/tracklists_HiRes.json \
        FAV=json_lists/tracklists_FAV.json \
        FAVNEW=json_lists/tracklists_FAVNEW.json \
        Collection=json_lists/tracklists_Collection.json \
        Research=json_lists/tracklists_Research.json

You can also use `--input-dir json_lists` to ingest all JSON files automatically.

**Migrate a legacy DB without rebuilding (`--backfill-paths`):**

    python3 build_catalog_db.py --db music_catalog.db \
      --backfill-paths --music-root /Volumes/MediaServer-1/Music \
      --dry-run --verbose

    python3 build_catalog_db.py --db music_catalog.db \
      --backfill-paths --music-root /Volumes/MediaServer-1/Music \
      --update-rel-path

Useful optional flags: `--force-backfill`, `--max-depth`, `--no-mutagen`.

**CLI search and Markdown export:**

    python3 build_catalog_db.py --db music_catalog.db --search "Truffaz"
    python3 build_catalog_db.py --db music_catalog.db --export-md "Erik Truffaz"

### 4. Clean Playlists (`clean_playlists.py`)

Interactively scan and delete playlists across a directory tree:

    # Auto-detect /Volumes/MediaServer/Music or /Volumes/MediaServer-1/Music
    python3 clean_playlists.py

    # Preview matches without deleting anything
    python3 clean_playlists.py "/Volumes/MediaServer/Music" --dry-run

    # Restrict to specific extensions
    python3 clean_playlists.py "/Volumes/MediaServer/Music" --ext .m3u,.pls

- Iteratively walks directories without following symlinks.
- Skips macOS/Linux/NAS system folders (`.Spotlight-V100`, `.Trashes`, `.fseventsd`, `.TemporaryItems`, `#recycle`, `@eaDir`) and `._*` AppleDouble files during discovery.
- Pressing `Enter` skips deletion by default; deleting a playlist also removes its paired `._<filename>` sidecar if present.

### 5. Standalone `.m3u` Generator (`make_m3u.py`)

Builds Side A and Side B `.m3u` files directly from the `SIDE_A` and `SIDE_B` tuple lists defined in `make_m3u.py`:

    python3 make_m3u.py
    # Or specify a custom artist folder:
    python3 make_m3u.py "/Volumes/MediaServer-1/Music/Fav_NEW/Artist"

The web app can also import `SIDE_A` / `SIDE_B` and `DEFAULT_ROOT` from `make_m3u.py` safely using Python AST parsing (without executing the script).

## Testing

Run the full unit and temporary-filesystem test suite with the standard library runner (no SMB share required):

    python3 -m unittest discover -s tests -v

Test modules cover:
- `tests/test_parser.py` — tracklist parsing formats, `SIDE A` / `SIDE B` splitting, Cyrillic handling.
- `tests/test_matcher.py` — fuzzy matching, ambiguity detection, edition suffixes.
- `tests/test_m3u_rules.py` — common parent directory resolution, filename sanitization, `.m3u8` -> `.m3u`.
- `tests/test_save_m3u_use_case.py` — overwrite conflicts, symlink/root guards, timing math.
- `tests/test_locate_catalog_track.py` — direct `file_rel_path` lookup, `SingleFileScannerPort`, `SmbAudioScanner.scan_file()`, NFC/NFD handling, security checks, fallback, and `--backfill-paths`.
- `tests/test_catalog_sync.py` — incremental `--sync` (no-op resync, tag edits, bonus tracks, moves, deletions, duplicate category merging, `.cue` images, `--dry-run`, NFD/NFC).
- `tests/test_dlna_index.py` — Keenetic `PATH` extraction, MiniDLNA status classification, read-only `?mode=ro` / `immutable=1` fallback, corrupt/missing/symlink guards, and `ScanPlaylists` enrichment.

## API Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/` | Serves `static/index.html`. |
| `GET` | `/api/config` | Returns detected Music roots, supported playlist extensions, `make_m3u.py` status, and SQLite catalog status. |
| `GET` | `/api/browse` | Lists subdirectories and content hints (`has_audio_files`, `has_cue_files`, `has_tracklists_json`) inside the selected Music root. |
| `POST` | `/api/scan` | Scans and TTL-caches audio track metadata for the selected folder (scoped by Music root, thread-safe). |
| `POST` | `/api/export-tracklist` | Runs `export_tracklist.py` and returns the generated paths and Markdown summary. |
| `GET` | `/api/import-make-m3u` | Reads `SIDE_A`, `SIDE_B`, and `DEFAULT_ROOT` from `make_m3u.py` via AST. |
| `POST` | `/api/parse-and-match` | Parses pasted tracklists (with auto-split detection) and matches rows against the scanned library. |
| `POST` | `/api/save-m3u` | Atomically writes a `.m3u` file (UTF-8, LF, relative paths, no `#EXTM3U` or silence tracks); supports `tracks_from_root`, `save_in_common_parent`, and returns HTTP `409` if the file exists without `overwrite=true`. |
| `GET` | `/api/catalog/status` | Returns `music_catalog.db` availability, counts, and categories. |
| `GET` | `/api/catalog/search` | FTS5 search (`q`, `category`, `hires_only`, `limit` clamped to `1..200`), returning `file_rel_path`, `file_size`, and `file_mtime`. |
| `POST` | `/api/catalog/resolve` | Fast C-90 timing estimate against `music_catalog.db` without hitting SMB. |
| `POST` | `/api/catalog/locate-track` | Resolves a catalog record to a real audio file on disk (prefers validated `file_rel_path` via `SingleFileScannerPort`, with safe fallback). |
| `POST` | `/api/playlists/scan` | Finds playlist files matching selected extensions and enriches them with `dlna_available`, `dlna_summary`, and per-item `dlna` status from `.dlna_files.db`. |
| `POST` | `/api/playlists/preview` | Returns metadata and a text preview of the beginning of a playlist file. |
| `POST` | `/api/playlists/delete` | Deletes selected playlist files and paired `._*` AppleDouble sidecars (requires `confirmed=true`). |

## Notes & Compatibility

- **Keenetic Giga MiniDLNA / Pioneer N-50A:** Playlists are saved with the `.m3u` extension (`.m3u8` is normalized to `.m3u`) in plain UTF-8 (LF) with relative paths, without `#EXTM3U` headers or silence files. Cross-folder mixes are placed in the tracks' common parent directory so MiniDLNA never has to traverse `../`. If the player does not show new or updated playlists right away, restart the Media Server service on the Keenetic router.
- **Ampersand (`&`) escaping in MiniDLNA:** MiniDLNA on Keenetic double-escapes `&` as `&amp;amp;` inside `PLAYLISTS.NAME` (which shows up on the Pioneer N-50A screen). Prefer `and`, `+`, or `x` in playlist filenames. The adapter always matches by `PATH` (never `NAME`) and displays a `⚠` warning tooltip in the UI.
- **Read-only `.dlna_files.db` inspection:** The `DLNA` status column opens `<root>/.dlna_files.db` strictly in read-only mode (`?mode=ro`, falling back to `?mode=ro&immutable=1` on SMB locking errors) without creating `-wal`/`-shm` sidecars, strips Keenetic's `/tmp/mnt/<uuid>/Music/` prefix, preserves raw folder spaces, compares `TIMESTAMP` against file `st_mtime` (`2.0 s` tolerance), and falls back cleanly to `unavailable` (`DLNA н/д`) if the DB is absent, a symlink, or unreadable.
- **Single-file `.cue` images:** MiniDLNA / `.m3u` cannot split a single-file album image into individual tracks; the UI warns when `.cue`-only folders are detected, and `music_catalog.db` intentionally stores `file_rel_path` as `NULL` for such tracks.
- **SMB mount paths & macOS metadata:** macOS may remount the same network share as `/Volumes/MediaServer/Music` or `/Volumes/MediaServer-1/Music`. Both paths are handled automatically with per-root isolated caches; Unicode `NFD`/`NFC` differences are normalized across catalog lookup, `--sync`, and DLNA checks; AppleDouble `._*` files are skipped during scanning and removed together with deleted playlists.
- **Security boundaries:** Paths are checked against the selected `Music` root and symlinks are blocked/skipped across scanners, catalog lookup, `.m3u` saving, and `.dlna_files.db` reads. `SecurityBoundaryError` is never swallowed or bypassed via fallback lookup.
- **Local database backups:** `music_catalog.db` and SQLite sidecars are ignored by `.gitignore`, but manual backups like `music_catalog.db.bak` are not — remove them after verifying a rebuild.
- **IDE type checker (Pyrefly / Conda):** If the IDE reports unresolved imports (e.g. `uvicorn`) when using a Conda/Miniconda interpreter outside `.venv`, create a local `pyrefly.toml` (ignored by Git) with explicit `python-interpreter-path` and `site-package-path` entries pointing to your environment.