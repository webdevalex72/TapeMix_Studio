# TapeMix Studio v2 — Документация приложения

> Документация объединяет актуальный код проекта (до коммита `d2526f8` в ветке `main`), историю Git, архитектурный проект `tapemix_studio_v2_clean_architecture.md` и решение `ADR-001` (`adr_001_dlna_keenetic_vs_music_catalog_db.md`). Где исходный план отличается от фактической реализации, это явно отмечено.

---

## Содержание

1. [Назначение и рабочая среда](#1-назначение-и-рабочая-среда)
2. [Архитектура приложения (Clean Architecture v2)](#2-архитектура-приложения-clean-architecture-v2)
3. [Структура проекта и роли модулей](#3-структура-проекта-и-роли-модулей)
4. [Интерфейс пользователя (4 вкладки)](#4-интерфейс-пользователя-4-вкладки)
5. [Справочник HTTP API](#5-справочник-http-api)
6. [База данных `music_catalog.db` (SQLite FTS5)](#6-база-данных-music_catalogdb-sqlite-fts5)
7. [CLI-утилиты: `export_tracklist.py` и `build_catalog_db.py`](#7-cli-утилиты-export_tracklistpy-и-build_catalog_dbpy)
8. [ADR-001 и интеграция с MiniDLNA на Keenetic Giga](#8-adr-001-и-интеграция-с-minidlna-на-keenetic-giga)
9. [Безопасность, надёжность и совместимость с macOS/SMB](#9-безопасность-надёжность-и-совместимость-с-macossmb)
10. [Запуск, тестирование и Git-процесс](#10-запуск-тестирование-и-git-процесс)
11. [История коммитов и этапов разработки](#11-история-коммитов-и-этапов-разработки)
12. [Текущее состояние коллекции и практические нюансы](#12-текущее-состояние-коллекции-и-практические-нюансы)
13. [Неохваченные детали и возможные следующие шаги](#13-неохваченные-детали-и-возможные-следующие-шаги)

---

## 1. Назначение и рабочая среда

**TapeMix Studio** — локальное веб-приложение для подготовки сторон кассет (C-60, C-90 и пользовательских длин ленты), генерации `.m3u`-плейлистов, полнотекстового поиска по локальному SQLite FTS5-каталогу аудиоколлекции и управления файлами плейлистов на сетевой шаре.

### Целевой аудиотракт

    Mac (браузер + TapeMix Studio на FastAPI, http://127.0.0.1:8000)
        |
        |  SMB-шара (/Volumes/MediaServer/Music или /Volumes/MediaServer-1/Music)
        v
    Роутер Keenetic Giga (хранилище + Media Server / MiniDLNA + OPKG/Entware)
        |
        |  UPnP / DLNA (.dlna_files.db)
        v
    Сетевой проигрыватель Pioneer N-50A
        |
        |  аналоговая / линейная запись
        v
    Кассетная дека Sony TC-K970ES

* **Веб-сервер:** `http://127.0.0.1:8000` (Swagger UI доступен по `/docs`, ReDoc отключён).
* **Основные зависимости бэкенда:** Python 3.12/3.13, `fastapi`, `uvicorn`, `mutagen` (ядро `backend/domain/` использует только стандартную библиотеку).
* **Проверка типов и тесты:** Pyrefly (в VS Code) и стандартный `unittest`.
* **Фронтенд:** нативные ES-модули без сборщика (`0` npm/Vite).
* **Репозиторий:** `https://github.com/webdevalex72/TapeMix_Studio.git` (ветка `main`, актуальный коммит `d2526f8`, тег `v2.0.0` на `4de3674`).

### Ключевое разделение SMB и DLNA

Приложение сохраняет и удаляет `.m3u`-файлы напрямую по **SMB**, а проигрыватель **Pioneer N-50A** видит не файловую систему напрямую, а индекс **MiniDLNA** (файл `.dlna_files.db` в корне `Music`). После создания, перезаписи или удаления плейлиста может потребоваться перезапуск Media Server на Keenetic Giga; вкладка «Плейлисты» умеет read-only проверять, проиндексировал ли MiniDLNA каждый файл и все ли треки в нём нашёл.

---

## 2. Архитектура приложения (Clean Architecture v2)

### Какие проблемы монолитной v1 решены в v2

По архитектурному проекту `tapemix_studio_v2_clean_architecture.md` переход к v2 устранил восемь системных недостатков исходного `app.py`:

1. **Нарушение Dependency Rule:** инфраструктурные функции (`_open_catalog_db`, `resolve_root_or_400`, `sanitize_m3u_filename`) бросали `HTTPException` из FastAPI — ядро зависело от HTTP-фреймворка и не тестировалось без веб-сервера.
2. **Primitive Obsession и грязные словари:** треки передавались как нетипизированные `dict` с временными служебными ключами (`_n_title`, `_c_title`, `_n_folder`), которые вычищались функцией `public_track()`.
3. **Прямая протечка легаси-скриптов:** `app.py` напрямую импортировал `clean_playlists`, `export_tracklist` и `make_m3u` через изменение `sys.path`.
4. **Смешение сценария и I/O в контроллерах:** `os.walk` по SMB выполнялся прямо в `api_catalog_locate_track`, а в `api_save_m3u` были смешаны проверка симлинков, расчёт общей папки, неатомарная запись на диск и чтение кэша.
5. **Глобальное мутабельное состояние `_SCAN_CACHE`:** словарь на уровне модуля не имел TTL и не был потокобезопасен (FastAPI выполняет sync-эндпоинты в пуле потоков).
6. **Нарушение Humble Object Pattern на фронтенде:** расчёт дублей, доминирующего артиста, имени `00A - ...`, лимитов ленты и J-card был переплетён с DOM, а вкладка «Каталог БД» напрямую вызывала функции другой вкладки (`addTrackFromLibrary()` -> `syncAutoFilenames()` -> `renderSides()`).
7. **Хардкод персональных констант:** подписи `Pioneer N-50A -> Sony TC-K970ES`, `http://192.168.1.1` и пресеты кассет были зашиты прямо в JS-шаблоны.
8. **Отсутствие быстрых unit-тестов:** ключевые алгоритмы (`parse_single_block`, `match_entry`) нельзя было проверить без SMB-шары.

### Правило зависимостей (Dependency Rule)

Любой `import` направлен только внутрь концентрических слоёв:

      [ Inbound: FastAPI / HTTP ]      [ Outbound: SQLite / SMB / FS / Legacy ]
                   \                                     /
                    v                                   v
             +-------------------------------------------------+
             |   backend/adapters/  (Anti-Corruption, DTO,     |
             |   HTTP-маппинг ошибок, атомарная запись файлов) |
             +-------------------------------------------------+
                                     |
                                     v
             +-------------------------------------------------+
             |   backend/application/  (Use Cases + Ports)     |
             |   Сценарии пользователя и контракты Protocol    |
             +-------------------------------------------------+
                                     |
                                     v
             +-------------------------------------------------+
             |   backend/domain/  (Чистый Python stdlib!)      |
             |   Entities, Value Objects, Domain Errors,       |
             |   парсер, матчер, правила .m3u и дублей         |
             +-------------------------------------------------+

* **`backend/domain/`** не импортирует ничего, кроме стандартной библиотеки Python (`dataclasses`, `re`, `ast`, `unicodedata`, `pathlib`).
* **`backend/application/`** импортирует только `domain` и описывает внешние зависимости через `typing.Protocol` (Dependency Inversion Principle).
* **`backend/adapters/`** реализуют порты (SQLite, SMB, read-only MiniDLNA, легаси-скрипты) и переводят HTTP-запросы в вызовы Use Cases.
* **`app.py`** — Composition Root: единственная точка сборки всех зависимостей.

### Ключевые инженерные решения

* **Неизменяемые модели:** `@dataclass(frozen=True)` и `tuple` вместо сырых `dict`.
* **Граница Pydantic:** `BaseModel` используется только в `backend/adapters/inbound/schemas.py`.
* **Узкие порты (ISP):** выделены отдельные протоколы, включая `SingleFileScannerPort` (чтение строго одного файла при клике `+ A` / `+ B`) и `DlnaPlaylistIndexPort` (read-only проверка таблицы `PLAYLISTS`).
* **Anti-Corruption Layer (ACL):** легаси-утилиты `clean_playlists.py`, `export_tracklist.py`, `make_m3u.py` изолированы в outbound-адаптерах (`make_m3u.py` читается безопасно через `ast` без `exec`/`eval`).
* **Потокобезопасный кэш:** `SmbAudioScanner` инкапсулирует TTL-кэш с `threading.Lock()`, не удерживая блокировку на время медленного обхода SMB.
* **Модульный фронтенд (Humble View + Pub/Sub Store):** состояние вынесено в `store.js`, HTTP-вызовы — в `services/api.js`, чистые вычисления — в `static/js/domain/`, а вкладки общаются через подписки store по причинам (`tab`, `config`, `folder`, `library`, `settings`, `sides`, `filename`, `export`, `playlists`, `playlist-selection`).

---

## 3. Структура проекта и роли модулей

Ниже сведена структура из фактического кода и проектного плана v2 (для файлов, код которых не прикреплялся в чате, указана роль по `tapemix_studio_v2_clean_architecture.md`).

### Корень репозитория

* `app.py` — Composition Root: `build_container()`, `create_app()`, подключение роутеров, обработчиков ошибок, статики `/static` и запуск `uvicorn`.
* `export_tracklist.py` — CLI-утилита экспорта `tracklists.json` и `tracklists.md` (расширена в Шаге 7A флагами `--music-root`, `--out-json`, `--out-md`; сохраняет обратную совместимость с легаси-адаптером).
* `build_catalog_db.py` — CLI-утилита сборки, миграции и дельта-синка `music_catalog.db` (`--rebuild`, `--files`, `--input-dir`, `--backfill-paths`, `--sync`, `--dry-run`, `--category-map`, `--search`, `--export-md`).
* `clean_playlists.py` — легаси CLI (не меняется напрямую, скрыт за `legacy_clean_playlists.py`).
* `make_m3u.py` — легаси CLI (не меняется напрямую, безопасно читается через AST-адаптер).
* `export_compact_catalog.py`, `compact_tracklists.py` — вспомогательные утилиты компактного экспорта (в репозитории; детали кода вне текущего контекста).
* `music_catalog.db` — локальная SQLite FTS5 база коллекции (исключена из Git в `.gitignore`).
* `.gitignore` — правила игнорирования БД (`*.db`, `*.db-wal`, `*.db-shm`, `*.sqlite3`), сгенерированных `tracklists*` / `*.m3u` / `*.m3u8`, `*.txt` (с исключением `!requirements.txt`), `old_files/`, метаданных macOS/SMB, кэшей Python, `~tapemix_*` и `pyrefly.toml`.

### Бэкенд (`backend/`)

* `backend/settings.py` — конфигурация приложения (`load_settings()` -> `AppSettings`: пути, лимиты, аудиорасширения, `scan_cache_ttl_sec`, `catalog_locate_max_depth`, `host`, `port`).
* `backend/domain/` (только stdlib):
  * `models.py` — `@dataclass(frozen=True)`: `Track`, `CatalogTrack`, `CatalogStatus`, `ParsedEntry`, `ParsedTracklist`, `MatchResult`, `DirEntry`, `FolderListing`, `LibraryScanResult`, `DlnaPlaylistEntry`, `DlnaPlaylistStatus`, `DlnaScanSummary`, `PlaylistInfo`, `SavedPlaylist`; функции `normalize_dlna_rel_path()` и `classify_dlna_playlist_status()`.
  * `errors.py` — иерархия доменных ошибок: `DomainError`, `ValidationError`, `NotFoundError`, `ConflictError`, `SecurityBoundaryError`, `InfrastructureError`.
  * `text_norm.py` — `norm_loose`, `norm_compact`, `parse_disc_track`, `strip_trailing_duration`, `fmt_time`.
  * `parser.py` — разбор Python-кортежей, Markdown-таблиц, J-card, табуляции, обычного текста и авторазделение на `SIDE A` / `SIDE B`.
  * `matcher.py` — скоринг альбома, названия и номера трека с возвратом `MatchResult` (до 8 альтернатив, без служебных `_n_*` полей).
  * `m3u_rules.py` — бизнес-правила `.m3u` под MiniDLNA: санитизация имени, расчёт общей родительской папки (без `../`), преобразование `.m3u8` -> `.m3u`, проверка границ пути `is_path_within_root()`, оценка длительности с паузами `estimate_total_duration()`.
* `backend/application/`:
  * `ports.py` — протоколы `MusicRootPort`, `FolderBrowserPort`, `AudioScannerPort`, `SingleFileScannerPort`, `ReleaseDirLocatorPort`, `CatalogRepositoryPort`, `M3UWriterPort`, `PlaylistRepositoryPort`, `DlnaPlaylistIndexPort`, `TracklistExporterPort`, `LegacyMakeM3UPort` и dataclass-результаты сценариев.
  * `use_cases/library.py` — `ListRoots`, `BrowseFolder`, `ScanLibrary`, `ExportTracklist`.
  * `use_cases/builder.py` — `ImportFromMakeM3U`, `ParseAndMatchTracklist`, `SaveM3USide`.
  * `use_cases/catalog.py` — `GetCatalogStatus`, `SearchCatalog`, `ResolveTracklist`, `LocateCatalogTrack`.
  * `use_cases/playlists.py` — `ScanPlaylists` (обогащает статусами MiniDLNA и защищает от коллизий регистра), `PreviewPlaylist`, `DeletePlaylists` (требует `confirmed=True`).
* `backend/adapters/outbound/`:
  * `path_guard.py` — `LocalMusicRootGuard`: проверка корней `Music`, защита от path traversal и симлинков.
  * `smb_scanner.py` — `FilesystemFolderBrowser` (`FolderBrowserPort`) и `SmbAudioScanner` (`AudioScannerPort` + `SingleFileScannerPort`, потокобезопасный TTL-кэш, $O(1)$-кэш длительностей, `scan_file()`).
  * `sqlite_catalog.py` — `SqliteCatalogRepository` (read-only SQLite + FTS5) и `SmbReleaseDirLocator` (по данным `app.py`; ограниченный поиск папки релиза с кэшем индекса папок).
  * `m3u_file_writer.py` — `AtomicM3UFileWriter`: атомарная запись UTF-8 LF (`.tmp` / `~tapemix_*` -> `os.replace`) для защиты от битых файлов на SMB.
  * `dlna_index.py` — `SqliteDlnaPlaylistIndex` (`DlnaPlaylistIndexPort`) и `extract_dlna_rel_path()`.
  * `legacy_clean_playlists.py` — `LegacyCleanPlaylistsRepository` (ACL к `clean_playlists.py`).
  * `legacy_export_tracklist.py` — `LegacyTracklistExporter` и `load_export_tracklist_helpers()` (ACL к `export_tracklist.py`).
  * `legacy_make_m3u.py` — `AstLegacyMakeM3UReader` (безопасное AST-чтение `make_m3u.py` без `exec`/`eval`).
* `backend/adapters/inbound/`:
  * `error_handlers.py` — единый маппер `DomainError` -> HTTP `400/403/404/409/500/503`.
  * `schemas.py` — Pydantic DTO входящих запросов и функции сериализации доменных моделей в JSON.
  * `deps.py` — `AppContainer` и FastAPI `Depends()` для доступа к Use Cases из `app.state.container`.
  * `routes_library.py` (`/api/config`, `/api/browse`, `/api/scan`, `/api/export-tracklist`).
  * `routes_builder.py` (`/api/import-make-m3u`, `/api/parse-and-match`, `/api/save-m3u`).
  * `routes_catalog.py` (`/api/catalog/status`, `/search`, `/resolve`, `/locate-track`).
  * `routes_playlists.py` (`/api/playlists/scan`, `/preview`, `/delete`).

### Фронтенд (`static/`)

* `static/index.html` — чистый HTML-каркас 4 вкладок и модальных окон (включая столбец `DLNA` и `<link rel="icon" href="data:," />`).
* `static/css/styles.css` — стили оформления (variables, layout, components).
* `static/js/main.js` — Composition Root фронтенда: сброс устаревших `00A/00B - Mixtape ...` из `localStorage`, привязка вкладок, выбор корня `Music`, подстановка ссылки Keenetic из `APP_CONFIG`, загрузка `/api/config` и автосканирование последней папки.
* `static/js/config.js` — пресеты лент, дефолты J-card (`Pioneer N-50A`, `Sony TC-K970ES`), ссылка Keenetic (`keeneticUrl`, `keeneticLabel`), `nearLimitThresholdSec`, `catalogSearchLimit`.
* `static/js/store.js` — минимальное Pub/Sub-хранилище и actions (единый источник состояния).
* `static/js/domain/` (чистый JS без DOM и `fetch`):
  * `tape.js` — лимиты ленты, `MM:SS`, расчёт запаса/перебора и пауз (`computeSideTiming`, `fmtTime`, `resolveTapeLimitSec`, `trackKey`).
  * `duplicates.js` — поиск дублей по файлу, названию и core-названию (`computeDuplicates`, `classifyTrackDuplicate`).
  * `naming.js` — вывод доминирующего артиста и имени `00A - Artist C90.m3u` (`buildSideFilename`, `isLegacyMixtapeName`).
  * `jcard.js` — чистая генерация текста J-card и легенды по годам *(по плану v2)*.
* `static/js/services/`:
  * `api.js` — единая обёртка `fetch()`, класс `ApiError` (`status`, `code`) и типизированные методы для всех эндпоинтов.
  * `prefs.js` — чтение/запись `localStorage` (`rel`, `fileA`, `fileB`, `autoFileA`, `autoFileB`, `tapePreset`, `customLimit`, `gapSec`) с версией схемы.
* `static/js/ui/` — `dom.js` (`$`, `esc`, `trackKey`), `toast.js`, `modal.js` (`openModal`, `closeModal`, `askConfirm`), `folder_modal.js`, `jcard_modal.js`.
* `static/js/tabs/` (Humble Views) — `builder.js`, `library.js`, `catalog.js`, `playlists.js`.

### Тесты (`tests/`)

* `tests/fakes.py` — in-memory реализации портов.
* `tests/test_parser.py` — кортежи, Markdown-таблицы, J-card, split `SIDE A/B`, кириллица.
* `tests/test_matcher.py` — точный выбор версии, неоднозначность, ненайденные строки, спецверсии в скобках.
* `tests/test_m3u_rules.py` — общая родительская папка, санитизация имён, `.m3u8` -> `.m3u`.
* `tests/test_save_m3u_use_case.py` — конфликт перезаписи, симлинки, выход за корень, расчёт времени.
* `tests/test_locate_catalog_track.py` — 14 тестов: прямой `file_rel_path`, macOS NFD/NFC, path traversal / абсолютные пути / симлинки, fallback при переносе и старой БД, переименование в той же папке, `SingleFileScannerPort`, `SmbAudioScanner.scan_file()`, `backfill_catalog_paths()`.
* `tests/test_catalog_sync.py` — 6 тестов дельта-синка `sync_catalog_from_disk()`: первичный синк и пропуск неизменённых файлов, правка тега/размера/mtime, добавление бонус-трека / перенос / очистка пустых релизов и артистов, слияние дублей и отсутствие лишней пересборки FTS5, однофайловые `.cue`-образы, `--dry-run`, NFD/NFC и ошибки чтения.
* `tests/test_dlna_index.py` — 9 тестов этапа MiniDLNA: `extract_dlna_rel_path()`, 5 статусов и допуск времени, read-only чтение без `-wal`/`-shm`, fallback на `immutable=1`, отсутствующая/битая БД и симлинк, обогащение `ScanPlaylists` (включая защиту от коллизий регистра и режим `dlna_index=None`).

*(Общий прогон `unittest` после Этапа 1 составлял `54` теста; с добавлением `test_catalog_sync.py` (+6) и `test_dlna_index.py` (+9) набор вырос до `69` тестов при неизменных остальных файлах.)*

---

## 4. Интерфейс пользователя (4 вкладки)

### Общая шапка и модальные окна

* Выбор подключённого корня SMB (`#rootSelect`: `/Volumes/MediaServer/Music` или `/Volumes/MediaServer-1/Music`).
* Индикатор текущей рабочей папки (`#targetChip`) и диалог обзора папок (`folder_modal.js`) с подсказками о наличии аудиофайлов, `.cue` и `tracklists.json`.
* Ссылка на веб-интерфейс роутера Keenetic из `APP_CONFIG`.
* Модальное окно J-card (`jcard_modal.js`), предпросмотра плейлиста (`#previewModal`) и универсального подтверждения (`askConfirm`).

### Вкладка 1. «Конструктор» (`builder.js`)

* Вставка текстовых списков треков для Стороны A и Стороны B (поддерживается авторазделение одного блока на две стороны).
* Импорт из `make_m3u.py` (кнопка активна, если сервер сообщил `has_make_m3u`).
* Выбор пресета длины ленты (`tapePreset`, включая `custom`) и расчётных пауз между треками (`gapSec`).
* Визуальные шкалы заполнения сторон (`запас` / `перебор`, порог `near`), общая сводка по трекам, времени, дублям и ненайденным позициям.
* Бейджи статуса (`OK`, `Уточнить`, `Не найден`), бейджи дублей, ручной выбор альтернатив из выпадающего списка, перемещение вверх/вниз, перенос между сторонами (`->B` / `<-A`) и удаление.
* Предупреждение о папках с однофайловыми `.cue`-образами (MiniDLNA/`.m3u` не делит образ на отдельные треки).
* Сохранение Стороны A, Стороны B или обеих подряд (`save_in_common_parent: true`) с запросом подтверждения перезаписи при HTTP `409`.

### Вкладка 2. «Медиатека» (`library.js`)

* Таблица треков текущей папки с фильтром по альбому/подпапке и живым поиском (название, артист, альбом, папка, год).
* Сводка: число альбомов/папок, треков, общее время, форматы, пометка `(из кэша)`.
* Принудительное пересканирование (`force=true`).
* Кнопки `+ A` и `+ B` для прямого добавления трека в «Конструктор».
* Экспорт `tracklists.json` и `tracklists.md` через бэкенд-адаптер `export_tracklist.py` и копирование Markdown в буфер обмена.

### Вкладка 3. «Каталог БД» (`catalog.js`)

* Статус подключения к `music_catalog.db` (число исполнителей, релизов, треков) и динамический фильтр категорий (`HiRes`, `FAV`, `FAVNEW`, `Collection`, `Research` и др.).
* Переключатель «только Hi-Res», поиск по `Enter` или кнопке (лимит задаётся в `APP_CONFIG.catalogSearchLimit`).
* Отображение номера диска/трека, исполнителя, названия, альбома, года, длительности, формата и категорий.
* Кнопки **`+ A` / `+ B`** вызывают `POST /api/catalog/locate-track`, передавая `file_rel_path` для мгновенного поиска файла без обхода всей коллекции (на время запроса кнопка показывает `…`).

### Вкладка 4. «Плейлисты» (`playlists.js`)

* Область сканирования: текущая папка или весь корень `Music`, плюс чекбоксы расширений из конфигурации сервера.
* Живой поиск по относительному пути, массовый выбор и удаление с явным подтверждением (удаляются также парные AppleDouble-файлы `._*`).
* Модальный предпросмотр начала содержимого файла плейлиста (с пометкой об усечении, если файл большой).
* Колонка `AppleDouble` (`+ ._*`) и колонка **`DLNA`** с цветными бейджами, предупреждением `⚠` для двойного экранирования `&amp;amp;`, `title`-подсказками (включая дату индексации MiniDLNA) и сводкой статусов над таблицей.

---

## 5. Справочник HTTP API

Собран по `static/js/services/api.js` и `backend/adapters/inbound/schemas.py`. Все запросы и ответы используют JSON.

### Конфигурация, папки и медиатека

| Метод и путь | Параметры / тело запроса | Назначение и особенности ответа |
|---|---|---|
| `GET /api/config` | — | Конфигурация приложения: корни, расширения плейлистов, `has_make_m3u`, статус каталога БД |
| `GET /api/browse` | query: `root`, `rel=""` | Подпапки и флаги `has_audio_files`, `has_cue_files`, `has_tracklists_json`, `parent_rel` |
| `POST /api/scan` | `root`, `rel=""`, `force=false` | Сканирование медиатеки; возвращает `tracks`, `album_count`, `total_duration`, `formats`, `cue_only_dirs`, `cached` |
| `POST /api/export-tracklist` | `root`, `rel=""` | Запуск `export_tracklist.py`; возвращает `stdout`, `stderr`, `json_path`, `md_path`, `md_text` |

### Конструктор A/B и запись `.m3u`

| Метод и путь | Параметры / тело запроса | Назначение и особенности ответа |
|---|---|---|
| `GET /api/import-make-m3u` | — | Импорт списков A/B и `rel_from_root` из легаси-файла `make_m3u.py` |
| `POST /api/parse-and-match` | `root`, `rel`, `text_a`, `text_b` | Разбор (с авторазделением `detected_split`) и сопоставление с файлами; возвращает `side_a`, `side_b` с `status`, `track`, `alternatives`, `score` |
| `POST /api/save-m3u` | `root`, `rel=""`, `filename`, `track_rels[]`, `tracks_from_root=false`, `save_in_common_parent=true`, `overwrite=false` | Атомарная запись `.m3u`; возвращает `path`, `save_rel`, `moved_to_common_parent`, `track_count`, `total_duration`; HTTP `409` если файл существует и `overwrite=false` |

### Каталог SQLite FTS5 (`music_catalog.db`)

| Метод и путь | Параметры / тело запроса | Назначение и особенности ответа |
|---|---|---|
| `GET /api/catalog/status` | — | Состояние БД (`available`, `path`, `artists`, `releases`, `tracks`, `categories`, `error`) |
| `GET /api/catalog/search` | query: `q`, `category=""`, `hires_only=false`, `limit=100` (на бэкенде зажимается в `[1, 200]`) | Полнотекстовый FTS5-поиск; `categories` сериализуется строкой через запятую для совместимости с UI; включает `file_rel_path`, `file_size`, `file_mtime` |
| `POST /api/catalog/resolve` | `text`, `category=""`, `hires_only=false`, `gap_sec=2.0` | Быстрая прикидка хронометража кассеты C-90 по БД без обращения к SMB (`side_a`, `side_b`, `pure_duration`, `with_gaps_duration`) |
| `POST /api/catalog/locate-track` | `root`, `rel_path=""`, `folder=""`, `artist=""`, `album=""`, `title=""`, `track_num=""`, `disc=""`, `file_rel_path=null` | Локализация реального аудиофайла для `+ A / + B`; возвращает `ok`, `rel`, `track` |

### Управление плейлистами

| Метод и путь | Параметры / тело запроса | Назначение и особенности ответа |
|---|---|---|
| `POST /api/playlists/scan` | `root`, `rel=""`, `extensions=null` | Поиск плейлистов на шаре с проверкой MiniDLNA; возвращает `scan_dir`, `count`, `total_bytes`, `total_size`, `dlna_available`, `dlna_summary`, `items[]` (с полем `dlna`) |
| `POST /api/playlists/preview` | `root`, `rel_path` | Безопасный предпросмотр начала файла (`name`, `size`, `entry_count`, `content`, `truncated`) |
| `POST /api/playlists/delete` | `root`, `rel_paths[]`, `confirmed=false` | Удаление файлов и их `._*`-спутников (требует `confirmed=true`); возвращает `deleted[]`, `sidecars_deleted`, `errors[]` |

---

## 6. База данных `music_catalog.db` (SQLite FTS5)

Схема создаётся и мигрируется функциями `init_schema()` и `ensure_track_columns()` в `build_catalog_db.py`.

### Таблицы, индексы и представления

* **`artists`**: `id`, `norm_key` (`UNIQUE`), `display_name`.
* **`releases`**: `id`, `dedup_key` (`UNIQUE`), `edition_group_key`, `artist_id` (FK -> `artists`), `artist_display`, `album`, `year`, `folder`, `rel_path`, `source` (`tracks` или `cue`), `formats_json`, `total_size_mb`, `track_count`, `total_duration`, `total_sec`, `tape_fit`.
* **`release_categories`**: `release_id` (FK -> `releases`, `ON DELETE CASCADE`), `category`, `source_file`; первичный ключ `(release_id, category)`. Позволяет одному физическому релизу принадлежать сразу нескольким категориям (`HiRes` + `Collection`, `FAV` + `FAVNEW`).
* **`tracks`**: `id`, `release_id` (FK -> `releases`, `ON DELETE CASCADE`), `disc`, `track_num`, `title`, `artist`, `album`, `year`, `duration`, `duration_sec`, `codec`, `bit_depth`, `sample_rate`, `bitrate_kbps`, `channels`, `format`, `size_mb`, а также добавленные по ADR-001 в Шаге 7A поля:
  * `file_rel_path` (`TEXT`) — точный путь относительно корня `Music` (`NULL` для треков из однофайловых `.cue`-образов);
  * `file_size` (`INTEGER`) — размер файла в байтах;
  * `file_mtime` (`REAL`) — время изменения (Unix epoch).
* **Индексы:** `idx_releases_artist`, `idx_releases_edition`, `idx_tracks_release`, `idx_tracks_file_rel_path`.
* **Полнотекстовый индекс `tracks_fts`:** FTS5 с `content=''` и `tokenize='unicode61 remove_diacritics 2'` по полям `artist`, `album`, `title`, `year`, `category`. Пересборка выполняется через `INSERT INTO tracks_fts(tracks_fts) VALUES('delete-all')` и повторное заполнение.
* **Представление `v_duplicate_editions`:** группировка релизов по `edition_group_key` (`artist_norm||album_norm`), где `COUNT(*) > 1` (разные издания одного и того же альбома).

### Дедупликация и категории

* **Ключ точного дубля (`dedup_key`):** `artist_norm||album_norm||year||track_count||round(total_sec)`. При совпадении не создаётся вторая копия треков — добавляется новая строка в `release_categories`.
* **Карта категорий по умолчанию при `--sync`** (переопределяется флагом `--category-map Папка=Категория`):
  * `Hi-Res` -> `HiRes`
  * `Favorite` -> `FAV`
  * `Fav_NEW` -> `FAVNEW`
  * `Music Collection` -> `Collection`
  * `Research` -> `Research`
  * Для прочих папок верхнего уровня используется имя самой папки (или `Root` в корне).

### Ориентиры `tape_fit`

* `<= 30` мин: `1 сторона C60 (<=30 мин)`
* `31-45` мин: `1 сторона C90 (31–45 мин)`
* `46-60` мин: `Кассета C60 целиком (46–60 мин)`
* `61-90` мин: `Кассета C90 целиком (61–90 мин)`
* `> 90` мин: `Более 90 мин (деление / катушка)`

---

## 7. CLI-утилиты: `export_tracklist.py` и `build_catalog_db.py`

### `export_tracklist.py`

Совместим со старым вызовом (`python3 export_tracklist.py <папка>`), а также поддерживает дополнительные флаги:

* `--music-root <путь>` — записывает канонические `rel_path`, `file_rel_path`, `file_size`, `file_mtime` относительно корня `Music` (для однофайловых `.cue`-образов `file_rel_path` намеренно остаётся `None`).
* `--out-json <файл>` — путь к выходному JSON (по умолчанию `./tracklists.json`).
* `--out-md <файл>` — путь к выходному Markdown (по умолчанию `./tracklists.md`).

Особенности:

* Обход через `os.walk(..., followlinks=False)` с пропуском симлинков, файлов `.*` / `._*` и служебных папок (`@eaDir`, `#recycle`, `.Spotlight-V100`, `.Trashes`, `.fseventsd`, `.AppleDouble`, `__pycache__`, `.git`).
* Чтение `stat()` один раз на файл (экономия сетевых запросов по SMB).
* Распознавание форматов: lossy (`MP3`, `AAC`, `Vorbis`, `Opus`), lossless (`FLAC`, `ALAC`, `WAV`, `AIFF`, `WavPack`, `APE`, `TAK`, `TTA`) и DSD (`DSD64`–`DSD512` для `DSF`/`DFF`).
* Разбор single-file `.cue` (включая пережатые `.wav` -> `.flac/.ape/.wv` с тем же именем) с автоопределением кодировки `utf-8-sig` / `cp1251` / `latin-1`.

Пример выгрузки по категории:

    ROOT="/Volumes/MediaServer-1/Music"

    python3 export_tracklist.py "$ROOT/Hi-Res" \
      --music-root "$ROOT" \
      --out-json json_lists/tracklists_HiRes.json \
      --out-md   json_lists/tracklists_HiRes.md

### `build_catalog_db.py`

1. **Повседневное инкрементальное обновление (`--sync`)** — основной способ после добавления альбомов или правок в TagScanner:

       # Сухой прогон (ничего не меняет, транзакция откатывается)
       python3 build_catalog_db.py --db music_catalog.db \
         --sync --music-root /Volumes/MediaServer-1/Music \
         --dry-run --verbose

       # Реальная синхронизация
       python3 build_catalog_db.py --db music_catalog.db \
         --sync --music-root /Volumes/MediaServer-1/Music

   Логика `--sync`:
   * Сверяет файлы на диске с БД по `(file_rel_path, file_size, file_mtime)` с допуском `0.01` с и нормализацией macOS NFD -> NFC.
   * Неизменённые файлы пропускаются **без чтения тегов Mutagen**.
   * Удалённые файлы удаляются раньше вставки новых (перенос папок между категориями проходит без коллизий `dedup_key`).
   * Новые треки в уже существующей папке альбома подклеиваются в существующий релиз.
   * Точные дубли объединяются в `release_categories`; уже учтённые дубли считаются отдельно (`duplicate_releases_known`) и не вызывают холостую пересборку `FTS5`.
   * Поддерживает однофайловые `.cue`-образы (критерий неизменности — размер образа с допуском `0.05` МБ).
   * Удаляет опустевшие релизы и исполнителей; пересобирает `tracks_fts` только при реальных изменениях.
   * В чистом режиме `--sync --dry-run` не вызывает `init_schema()` / `ALTER TABLE`.
   * Поддерживает `--category-map Vinyl=VINYL`.

2. **Полная пересборка из JSON (`--rebuild --files` / `--input-dir`)** с явным приоритетом источников (`HiRes` -> `FAV` -> `FAVNEW` -> `Collection` -> `Research`):

       python3 build_catalog_db.py --db music_catalog.db --rebuild \
         --files \
           HiRes=json_lists/tracklists_HiRes.json \
           FAV=json_lists/tracklists_FAV.json \
           FAVNEW=json_lists/tracklists_FAVNEW.json \
           Collection=json_lists/tracklists_Collection.json \
           Research=json_lists/tracklists_Research.json

3. **Миграция старой БД (`--backfill-paths`):** идемпотентно добавляет `file_rel_path`, `file_size`, `file_mtime` и индекс, выполняет сопоставление 1-к-1 по именам файлов и тегам/длительности (`mutagen`), защищает от привязки одного `.cue`-образа к нескольким трекам и учитывает `stem_norm`, срез `artist_norm` с обеих сторон и названия из одной пунктуации (как `!!!!!!!` у Billie Eilish). Флаги: `--dry-run`, `--update-rel-path`, `--force-backfill`, `--max-depth`, `--no-mutagen`, `--verbose`.

4. **Быстрый поиск и выгрузка Markdown из CLI:**

       python3 build_catalog_db.py --db music_catalog.db --search "Truffaz"
       python3 build_catalog_db.py --db music_catalog.db --export-md "Erik Truffaz"

---

## 8. ADR-001 и интеграция с MiniDLNA на Keenetic Giga

Документ `adr_001_dlna_keenetic_vs_music_catalog_db.md` (статус: «Предложено» перед Шагом 1 рефакторинга) зафиксировал стратегию работы с MiniDLNA (ReadyMedia) на роутере **Keenetic Giga**.

### Как устроен индекс MiniDLNA (`files.db` / `.dlna_files.db`)

* **Таблица `DETAILS`** хранит: `PATH`, `SIZE`, `TIMESTAMP`, `TITLE`, `ARTIST`, `ALBUM`, `GENRE`, `DATE`, `DISC`, `TRACK`, `DURATION` (например, `0:03:32.450`), `BITRATE`, `SAMPLERATE`, `CHANNELS`, `MIME`, `DLNA_PN`.
* **Расположение индекса:** у Entware/OPKG-версии MiniDLNA — обычно `/opt/var/minidlna/files.db` (или `db_dir` в `/opt/etc/minidlna.conf`); встроенный Media Server KeeneticOS прячет базу внутри прошивки (снаружи доступен стандартный UPnP/DLNA SOAP API `ContentDirectory:1`, обычно на порту `8200`). На практике в корне `/Volumes/MediaServer-1/Music` также доступен файл `.dlna_files.db` (~23–24 МБ) с таблицами `DETAILS` и `PLAYLISTS`.

### Почему `files.db` нельзя сделать заменой `music_catalog.db`

| Ограничение `files.db` / UPnP | Последствие для TapeMix Studio |
|---|---|
| **Нет `bit_depth` (16-bit vs 24-bit)** | Ломается честный фильтр Hi-Res (24-bit / DSD); по `BITRATE` сжатого FLAC точную разрядность не определить |
| **Нет `album_artist` и точного `codec`** | Ошибки на сборниках, саундтреках и форматах `ALAC`, `APE`, `WV`, `DSF`/`DFF` |
| **Нет пользовательских категорий** | MiniDLNA ничего не знает про `FAV`, `FAVNEW`, `HiRes`, `Collection`, `Research` |
| **Нет FTS5-индекса** | В `music_catalog.db` работает `tracks_fts` (`unicode61 remove_diacritics 2`) и `v_duplicate_editions` |
| **Чужие пути и формат** | `PATH` указывает на `/tmp/mnt/<UUID>/Music/...`, а не на `/Volumes/MediaServer-1/Music/...` |
| **Блокировки и связность** | Риск `database is locked` и порчи живой БД по SMB; нарушение Dependency Rule |
| **Рассинхрон и `.cue`/`.m3u`** | MiniDLNA обновляется с задержкой (часть изменений видна только после перезапуска Media Server) |

### Сценарии ADR-001: план vs фактическая реализация

| Вариант в ADR-001 | Идея | Фактический статус на коммите `d2526f8` |
|---|---|---|
| **Вариант A (гибридный «Дельта-синк»)** | Сравнение `(rel_path, size_bytes, mtime)`, вызов `mutagen` только для изменённых файлов ($\approx 1\%$ коллекции) + хранение `file_rel_path` для $O(1)$-поиска `+ A` / `+ B` | **Реализовано напрямую по SMB** (без роутерной ленты): поля в БД (`f1fc625`), `SingleFileScannerPort` (`ff4996b`) и `build_catalog_db.py --sync` (`eae7523`) |
| **Вариант B (локальный индексатор в OPKG)** | Лёгкий агент на Keenetic Giga читает USB локально (без задержек SMB и `._*`) и отдаёт JSON-манифест по HTTP | **Отложено / не требуется пока** (прямой `os.walk` + `stat()` уже достаточно быстрый и не зависит от индексации роутера) |
| **Вариант C (видимость для Pioneer N-50A)** | Проверка готовности свежих `.m3u` / треков для стримера (в ADR предложена через UPnP `ContentDirectory:1`) | **Реализовано проще — через read-only таблицу `PLAYLISTS`** в `.dlna_files.db` (`d2526f8`, без SOAP-клиента к порту `8200`) |
| **Будущий порт `MediaInventoryPort`** | OCP-контракт для адаптеров `SmbInventoryAdapter`, `MinidlnaSoapInventoryAdapter`, `KeeneticOpkgAgentAdapter` | **Оставлен как архитектурный задел** на будущее (если потребуется получать список файлов с Keenetic) |

### Реализация проверки `PLAYLISTS` (`backend/adapters/outbound/dlna_index.py`)

Адаптер `SqliteDlnaPlaylistIndex` читает только компактную таблицу **`PLAYLISTS (NAME, PATH, ITEMS, FOUND, TIMESTAMP)`**:

* **Префикс пути роутера:** в `PATH` хранится `/tmp/mnt/<uuid>/Music/...`. Функция `extract_dlna_rel_path()` отрезает префикс до `/<root.name>/` (или `/Music/`), сохраняя все внутренние пробелы (например, `Yello -  Timelab (2026)`, `( 546 706-2 )`) и нормализуя Unicode в `NFC`.
* **Двойное экранирование амперсанда:** в `NAME` символ `&` превращается в `&amp;amp;` (например, `00B - Erik Truffaz &amp;amp; Murcof C90`). Поэтому сопоставление всегда выполняется строго по **`PATH`**, а `NAME` используется только для предупреждения `has_amp_escape` (`⚠` в UI).
* **Формат времени:** `TIMESTAMP` — Unix epoch в секундах (UTC), сравнивается со `st_mtime` файла `.m3u` с допуском `DLNA_MTIME_TOLERANCE_SEC = 2.0` с.
* **Безопасный read-only режим:** подключение открывается строго через `?mode=ro`, с fallback на `?mode=ro&immutable=1` при `sqlite3.OperationalError`; файлы `-wal` / `-shm` не создаются, соединение закрывается сразу.

### Матрица статусов (`classify_dlna_playlist_status`)

| Статус | Условие | Бейдж в UI | Смысл |
|---|---|---|---|
| `indexed_ok` | Найден в `PLAYLISTS`, `items > 0`, `found == items`, `timestamp >= mtime - 2` с | зелёный `DLNA X/X` | Плейлист актуален, все треки видны Pioneer N-50A |
| `partial` | Найден в `PLAYLISTS`, но `items <= 0` или `found < items` | жёлтый / красный `DLNA found/items` | MiniDLNA нашёл не все треки (битый путь или `.cue`) |
| `stale` | Найден в `PLAYLISTS`, но `timestamp < mtime - 2` с (прошлые `found`/`items` сохраняются в подсказке) | жёлтый `DLNA устарел` | Файл перезаписан после индексации — перезапустите Media Server |
| `missing` | Записи нет в `PLAYLISTS` | жёлтый `Нет в DLNA` | Новый или ещё не проиндексированный плейлист — перезапустите Media Server |
| `unavailable` | `.dlna_files.db` отсутствует, является симлинком или недоступна для чтения | серый `DLNA н/д` | Проверка отключена/недоступна, приложение работает штатно |

В `ScanPlaylists` сначала ищется точное `NFC`-совпадение, а затем регистронезависимый индекс (`casefold`) с защитой от неоднозначных коллизий.

---

## 9. Безопасность, надёжность и совместимость с macOS/SMB

* **Границы корня `Music`:** `file_rel_path` синтаксически проверяется на нулевой байт, абсолютные пути (POSIX и Windows) и сегменты `..` в `LocateCatalogTrack`, а физически проверяется через `is_path_within_root()` и `resolve_subdir()`.
* **Запрет симлинков:** `SmbAudioScanner.scan_file()`, `scan_directory()`, `SqliteDlnaPlaylistIndex`, `export_tracklist.py` и `build_catalog_db.py` пропускают или блокируют симлинки. `SecurityBoundaryError` **никогда** не подавляется и не вызывает fallback-поиск.
* **Безопасный доступ к MiniDLNA:** только read-only URI, мгновенное закрытие соединения, отказ читать симлинк `.dlna_files.db`, мягкая деградация в `unavailable` при сбоях SMB/SQLite.
* **Безопасное чтение легаси `make_m3u.py`:** разбор через `ast` без `exec` / `eval`.
* **Подтверждение опасных действий:** `DeletePlaylists` требует явного `confirmed=True`; интерфейс показывает модальное окно с перечнем путей и удалением парных AppleDouble `._*`.
* **Защита от перезаписи `.m3u`:** без `overwrite=True` сервер возвращает HTTP `409`; запись выполняется атомарно (временный файл `~tapemix_*` -> `os.replace`).
* **macOS NFD vs NFC:** все сопоставления путей (`LocateCatalogTrack`, `SmbAudioScanner.scan_file()`, `build_catalog_db.py`, `dlna_index.py`, `ScanPlaylists`) приводятся к `NFC`.
* **Игнорирование AppleDouble (`._*`):** служебные файлы macOS исключаются из сканера аудио, экспорта, дельта-синка и backfill, но отображаются и удаляются вместе с плейлистом во вкладке «Плейлисты».

---

## 10. Запуск, тестирование и Git-процесс

### Запуск веб-приложения

    python3 app.py
    # или с явными параметрами:
    python3 app.py --host 127.0.0.1 --port 8000

### Запуск тестов

    python3 -m unittest discover -s tests -v

### Диагностика MiniDLNA и Keenetic (read-only)

    # На Mac (проверка .dlna_files.db и таблицы PLAYLISTS):
    ls -la /Volumes/MediaServer-1/Music/.dlna_files.db*
    sqlite3 -readonly /Volumes/MediaServer-1/Music/.dlna_files.db "PRAGMA journal_mode;"
    sqlite3 -readonly /Volumes/MediaServer-1/Music/.dlna_files.db \
      "SELECT NAME, PATH, ITEMS, FOUND, TIMESTAMP FROM PLAYLISTS LIMIT 10;"

    # По SSH в Entware (поиск files.db) и проверка UPnP-порта:
    find /opt /tmp -name "files.db" 2>/dev/null
    curl -sI http://192.168.1.1:8200/

### Особенности Git и `.gitignore`

* Локальная база `music_catalog.db` (`*.db`, `*.db-wal`, `*.db-shm`, `*.sqlite3`) не отслеживается Git.
* Сгенерированные `tracklists*`, `*.txt` (кроме `!requirements.txt`), `*.m3u`, `*.m3u8`, `old_files/`, `~tapemix_*`, `.DS_Store`, `._*`, `__pycache__/`, `pyrefly.toml` игнорируются.
* Резервные копии вида `music_catalog.db.bak` удаляются вручную (шаблон `*.bak` в `.gitignore` отдельно не указан).
* Не запускайте `git clean -fdx` вслепую при наличии новых неотслеживаемых исходников.

---

## 11. История коммитов и этапов разработки

### Ранние коммиты (v1)

* **`2b713be`** — `first commit`
* **`b29ec7a`** — `second commit`
* **`6f93883`** — `fix: support cross-folder .m3u playlists via root-relative paths`
* **`2afe9c4`** — `Update README`

### Контрольная точка v2.0.0

* **`4de3674` (`tag: v2.0.0`)** — `refactor: complete Clean Architecture v2 and modular ES frontend`
  * Перенос бэкенда в слои `domain`, `application`, `adapters` с Composition Root в `app.py` и unit-тестами.
  * Изоляция внешнего I/O за портами/адаптерами: потокобезопасный кэш SMB-сканера, атомарная запись `.m3u`, read-only SQLite FTS5-каталог и ACL к легаси-CLI.
  * Разделение фронтенда на нативные ES-модули (`config`, Pub/Sub `store`, доменные хелперы, `services/api.js` и `prefs.js`, UI-примитивы, 4 вкладки Humble View).
  * Очистка `__pycache__` / `.DS_Store` и обновление `.gitignore` (`music_catalog.db`, `!requirements.txt`, `~tapemix_*`).
  * Сквозная проверка поиска FTS5 и `+ A` / `+ B` через `/api/catalog/locate-track`.

### Шаг 7 — Апгрейд каталога, `SingleFileScannerPort`, дельта-синк и MiniDLNA

* **`f1fc625`** — `feat(catalog): store track file_rel_path for direct lookup and backfill` *(Шаг 7A)*
  * В схему `tracks` добавлены `file_rel_path`, `file_size`, `file_mtime` и индекс `idx_tracks_file_rel_path`.
  * В `build_catalog_db.py` добавлен `--backfill-paths` (сопоставление 1-к-1, `--dry-run`, фиксы `stem_norm`, среза `artist_norm` с обеих сторон и названий из одной пунктуации).
  * В `export_tracklist.py` добавлены `--music-root`, `--out-json`, `--out-md`, однократный `stat()`, фильтрация служебных папок и `NULL` для `file_rel_path` у single-file `.cue`-образов.
  * `LocateCatalogTrack` переведён на приоритет валидированного `file_rel_path` (с NFC/NFD-нормализацией, поиском переименований внутри папки и безопасным fallback).
  * Добавлен `tests/test_locate_catalog_track.py`; закрыты 20 замечаний Pyrefly; пересобрана БД (`4374` из `4374` треков с `file_rel_path`, $100\%$).
* **`ff4996b`** — `feat(catalog): add SingleFileScannerPort for single-track lookup` *(Этап 1)*
  * В `backend/application/ports.py` выделен узкий порт `SingleFileScannerPort`.
  * В `SmbAudioScanner` добавлен `scan_file()`, переиспользующий `_build_track()`, горячий кэш директорий, кэш длительностей и проверки границ/симлинков.
  * Порт подключён в `LocateCatalogTrack` и `app.py`; расширен `tests/test_locate_catalog_track.py` (`54` зелёных теста, `0` замечаний Pyrefly).
* **`eae7523`** — `feat(catalog): add incremental --sync mode to build_catalog_db.py` *(Этап 2А)*
  * Добавлен `--sync --music-root` (с `--dry-run`, `--verbose`, `--category-map`) по `(file_rel_path, file_size, file_mtime)` без вызовов `mutagen` для неизменённых файлов.
  * Добавлен счётчик `duplicate_releases_known` (уже учтённые дубли не вызывают лишнюю пересборку `FTS5`); убраны 13 лишних `str()` (Pyrefly `0`).
  * Добавлен `tests/test_catalog_sync.py`.
* **`d2526f8` (`HEAD -> main`, `origin/main`, `origin/HEAD`)** — `feat(playlists): check MiniDLNA PLAYLISTS readiness for Pioneer N-50A` *(Этап 2Б)*
  * Добавлены модели `DlnaPlaylistEntry`, `DlnaPlaylistStatus`, `DlnaScanSummary`, функции `normalize_dlna_rel_path()` и `classify_dlna_playlist_status()` в `domain/models.py`.
  * Добавлен порт `DlnaPlaylistIndexPort` и поля сводки в `PlaylistScanResult`.
  * Реализован read-only адаптер `backend/adapters/outbound/dlna_index.py` (с префиксом Keenetic `/tmp/mnt/<uuid>/Music/`, сохранением пробелов, fallback `immutable=1`, проверками симлинков и `mtime`).
  * Обновлены `ScanPlaylists`, `schemas.py`, `app.py`, `static/index.html`, `static/js/tabs/playlists.js` и добавлен `tests/test_dlna_index.py`.

---

## 12. Текущее состояние коллекции и практические нюансы

### Срез пересборки `music_catalog.db` (после Шага 7A)

* **Исполнителей:** `193`
* **Релизов:** `397` (объединено `4` точных дубля; групп с несколькими изданиями: `26`)
* **Треков:** `4374` из `4374` с `file_rel_path` ($100\%$)
* **Общая длительность:** `357:24:28`
* **Сверка `--sync --dry-run`:** `4423` файла на диске против `4374` в `tracks` — разница ровно `49` файлов внутри `4` папок-дублей (*Erik Truffaz — Bugge & Friends* и три релиза *Jacques Loussier Trio*), уже объединённых через `release_categories`.

### Рекомендации по эксплуатации

* **Символ `&` в именах плейлистов:** MiniDLNA на Keenetic отображает `&` как `&amp;amp;` на экране Pioneer N-50A. По возможности используйте `and`, `+` или `x`.
* **Однофайловые `.cue`-образы:** MiniDLNA и `.m3u` не делят один образ на отдельные треки; в `music_catalog.db` для таких треков `file_rel_path` намеренно остаётся `NULL`.
* **Обновление списка на Pioneer N-50A:** если во вкладке «Плейлисты» горит `Нет в DLNA` или `DLNA устарел`, перезапустите Media Server в веб-интерфейсе Keenetic Giga и повторите сканирование.
* **Лишние копии папок-дублей:** если держать две физические копии ради категорий не нужно, удаление лишней копии избавит `--sync` от повторного чтения 49 файлов.

---

## 13. Неохваченные детали и возможные следующие шаги

### Что при необходимости можно уточнить позже

* Конец файла `tapemix_studio_v2_clean_architecture.md` (после строки `catalog.js`).
* Детали исходников тех модулей, которые не прикреплялись целиком в текущем чате: `parser.py`, `matcher.py`, `m3u_rules.py`, `text_norm.py`, `sqlite_catalog.py`, `m3u_file_writer.py`, `path_guard.py`, `legacy_*.py`, `store.js`, `static/js/domain/*.js`, `jcard_modal.js`, `export_compact_catalog.py`, `compact_tracklists.py`.
* Внутренние изменения самых первых коммитов (`2b713be`, `b29ec7a`, `6f93883`, `2afe9c4`) — при необходимости можно посмотреть через `git show --stat`.

### Возможные следующие улучшения

* Добавить `*.bak` в `.gitignore` (отдельным маленьким коммитом).
* Синхронизировать `README.md` с актуальным состоянием на `d2526f8` (команда `--sync`, колонка `DLNA`, `SingleFileScannerPort`).
* При росте коллекции — реализовать порт `MediaInventoryPort` из ADR-001 (например, OPKG-манифест на Keenetic Giga или UPnP `ContentDirectory:1`).
* Выводить статус DLNA сразу после сохранения `.m3u` в «Конструкторе» или отдельной кнопкой обновления статуса.
* Убрать 4 оставшиеся папки-дубли на диске для полностью «нулевого» холостого чтения в `--sync --dry-run`.