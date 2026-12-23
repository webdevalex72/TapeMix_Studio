# TapeMix Studio — План миграции legacy-утилит в Clean Architecture

> **Статус:** Запланировано (на будущее, срочности нет)  
> **Составлено:** `2026-12-23`  
> **Базовый срез:** ветка `main`, коммит `d2526f8` (тег `v2.0.0` на `4de3674`), тесты `unittest` подтверждены как зелёные (69 тестов по сводке `tapemix_studio_v2.md`)  
> **Связанные документы:** `tapemix_studio_v2.md`, `tapemix_studio_v2_clean_architecture.md`, `adr_001_dlna_keenetic_vs_music_catalog_db.md`, `PROJECT_MAP.md`

---

## Содержание

1. [Контекст и цель](#1-контекст-и-цель)
2. [Исходная инвентаризация корня](#2-исходная-инвентаризация-корня)
3. [Обязательный контрольный цикл](#3-обязательный-контрольный-цикл)
4. [Пошаговый план миграции](#4-пошаговый-план-миграции)
   - [Шаг 0. Контрольная точка и расчистка фона](#шаг-0-контрольная-точка-и-расчистка-фона)
   - [Шаг 1. Характеризационные тесты](#шаг-1-характеризационные-тесты)
   - [Шаг 2. Выделение общих низкоуровневых хелперов](#шаг-2-выделение-общих-низкоуровневых-хелперов)
   - [Шаг 3. Пилотная миграция `clean_playlists.py`](#шаг-3-пилотная-миграция-clean_playlistspy)
   - [Шаг 4. Миграция `export_tracklist.py`](#шаг-4-миграция-export_tracklistpy)
   - [Шаг 5. Решение по `make_m3u.py`](#шаг-5-решение-по-make_m3upy)
   - [Шаг 6. Декомпозиция `build_catalog_db.py`](#шаг-6-декомпозиция-build_catalog_dbpy)
   - [Шаг 7 (опционально). Единый CLI-интерфейс](#шаг-7-опционально-единый-cli-интерфейс)
5. [Матрица рисков и митигация](#5-матрица-рисков-и-митигация)
6. [Критерии завершения](#6-критерии-завершения)

---

## 1. Контекст и цель

На текущем этапе **TapeMix Studio** уже следует принципам Clean Architecture: корневые утилиты `clean_playlists.py`, `export_tracklist.py` и `make_m3u.py` изолированы за Anti-Corruption Layer в `backend/adapters/outbound/legacy_*.py` и не протекают в `backend/domain/` или `backend/application/`.

**Проблемы, которые решает эта миграция (когда накопится усталость от поддержки):**

* **Дублирование инфраструктуры:** правила безопасного обхода SMB (`os.walk(..., followlinks=False)`), фильтрация системных папок NAS/macOS и `._*`, нормализация macOS `NFD` -> `NFC`, однократный `stat()` и чтение тегов `mutagen` / `.cue` размазаны между `backend/adapters/outbound/smb_scanner.py`, `export_tracklist.py`, `clean_playlists.py` и `build_catalog_db.py`.
* **Размытая граница корня:** рядом с точкой входа веб-сервера `app.py` (195 строк) лежат крупные самостоятельные скрипты (включая `build_catalog_db.py` на 2526 строк) и прослойка `legacy_*.py`.
* **Скрытая связка по расположению файлов:** адаптеры `legacy_*.py` и тесты `tests/test_catalog_sync.py` / `tests/test_locate_catalog_track.py` завязаны на расположение скриптов в корне репозитория.

**Стратегия:** постепенная замена по паттерну **Strangler Fig** отдельными небольшими коммитами — от самой простой утилиты (только stdlib) к самой крупной (`build_catalog_db.py`). Ядро `backend/domain/` остаётся строго на стандартной библиотеке Python.

---

## 2. Исходная инвентаризация корня

По данным `PROJECT_MAP.md` на `2026-12-23`:

| Файл | Размер / строки | Текущая роль и связи | План |
| :--- | :--- | :--- | :--- |
| `app.py` | 6.3 KB (195 стр.) | Composition Root FastAPI (`build_container()`, `create_app()`) | Оставить |
| `clean_playlists.py` | 23.9 KB (514 стр.) | Обёрнут в `backend/adapters/outbound/legacy_clean_playlists.py` (`LegacyCleanPlaylistsRepository`) | Шаг 3 (пилот) |
| `export_tracklist.py` | 22.2 KB (650 стр.) | Обёрнут в `backend/adapters/outbound/legacy_export_tracklist.py` (`LegacyTracklistExporter`, `load_export_tracklist_helpers()`) | Шаг 4 |
| `make_m3u.py` | 5.2 KB (143 стр.) | Читается через `ast` адаптером `backend/adapters/outbound/legacy_make_m3u.py` (`AstLegacyMakeM3UReader`) | Шаг 5 (выбор варианта) |
| `build_catalog_db.py` | 91.1 KB (2526 стр.) | Основной CLI для `music_catalog.db`; напрямую импортируется в `tests/test_catalog_sync.py` и `tests/test_locate_catalog_track.py` | Шаг 6 (2 коммита) |
| `compact_tracklists.py` | 4.2 KB (117 стр.) | Статических ссылок нет | Шаг 0 (проверить и убрать) |
| `export_compact_catalog.py` | 4.0 KB (113 стр.) | Статических ссылок нет | Шаг 0 (проверить и убрать) |

**Не трогать как «дубликаты»:**

* `tapemix_studio_v2.md` (60.1 KB, 559 стр.) — полная сводная документация до `d2526f8` (не дубликат).
* `README.MD` — уже синхронизирован с коммитом `d2526f8` (`--sync`, `SingleFileScannerPort`, проверка `DLNA`).

---

## 3. Обязательный контрольный цикл

Выполнять после **каждого** шага перед созданием коммита. К следующему шагу переходить только при зелёных тестах и нуле замечаний статических проверок:

```bash
python3 -m unittest discover -s tests -v
# Проверка типов (Pyrefly) и линтер (Ruff), если настроены в окружении:
# pyrefly check
# ruff check .
git diff --stat
```

Правило коммитов: **один шаг — отдельный небольшой коммит** (для `build_catalog_db.py` — два отдельных коммита).

---

## 4. Пошаговый план миграции

### Шаг 0. Контрольная точка и расчистка фона

**Цель:** начать миграцию с чистого дерева без постороннего мусора.

- [ ] Убедиться, что рабочее дерево чистое и зафиксирована точка отката (ветка или тег от актуального `main`):
  ```bash
  git status
  git checkout -b refactor/integrate-legacy-cli
  ```
- [ ] Проверить содержимое и историю двух неподключённых скриптов перед удалением:
  ```bash
  head -n 40 compact_tracklists.py export_compact_catalog.py
  git log -n 3 --oneline -- compact_tracklists.py export_compact_catalog.py
  ```
- [ ] Если `compact_tracklists.py` и `export_compact_catalog.py` больше не нужны (разовые утилиты для старых компактных экспортов), удалить их отдельным коммитом (они отслеживаются в Git и всегда восстанавливаются из истории).
- [ ] Очистить мелкий системный мусор (по `PROJECT_MAP.md`: 4 файла `.DS_Store`, 28.0 KB) через `project_audit.py --clean-junk` и удалить карантин `.cleanup_backup/` (59 файлов, 683.2 KB), когда убедитесь, что ничего из него не требуется.
- [ ] Добавить `*.bak` в `.gitignore` (чтобы ручные резервные копии вида `music_catalog.db.bak` не попадали в Git).
- [ ] Активные скрипты (`clean_playlists.py`, `export_tracklist.py`, `make_m3u.py`, `build_catalog_db.py`) на этом шаге не изменять.

---

### Шаг 1. Характеризационные тесты

**Цель:** зафиксировать текущее поведение `PlaylistRepositoryPort` и `TracklistExporterPort` контрактными тестами **до** переноса логики. (`build_catalog_db.py` уже прикрыт `tests/test_catalog_sync.py` и `tests/test_locate_catalog_track.py`.)

- [ ] Создать `tests/test_playlist_fs_repository.py` для контракта `PlaylistRepositoryPort`:
  - поиск поддерживаемых расширений: `.m3u`, `.m3u8`, `.pls`, `.xspf`, `.wpl`, `.asx`;
  - пропуск симлинков и служебных папок (`.Spotlight-V100`, `.Trashes`, `.fseventsd`, `.TemporaryItems`, `#recycle`, `@eaDir`);
  - исключение AppleDouble `._*` из списка найденных плейлистов;
  - предпросмотр файла с флагом усечения (`truncated`) для большого содержимого;
  - удаление плейлиста вместе с парным файлом `._*` (`sidecars_deleted`).
- [ ] Создать `tests/test_tracklist_exporter.py` для контракта `TracklistExporterPort`:
  - стабильность схемы выходных `tracklists.json` и `tracklists.md` (критично для `build_catalog_db.py --rebuild`);
  - работа флагов `--music-root`, `--out-json`, `--out-md` (канонические `rel_path`, `file_rel_path`, `file_size`, `file_mtime`);
  - разбор single-file `.cue` (автоопределение кодировок `utf-8-sig`, `cp1251`, `latin-1`, подмена расширения образа `.wav` -> `.flac`/`.ape`/`.wv`, `file_rel_path=None`);
  - нормализация macOS `NFD`/`NFC` и пропуск `._*` и симлинков.
- [ ] Прогнать оба новых теста **на текущих** `LegacyCleanPlaylistsRepository` и `LegacyTracklistExporter` — они обязаны пройти до любых правок в `backend/`.
- [ ] Закоммитить тесты отдельным коммитом (`test: add characterization tests for playlist repo and tracklist exporter`).

---

### Шаг 2. Выделение общих низкоуровневых хелперов

**Цель:** устранить дублирование правил обхода SMB, фильтрации системных файлов, нормализации путей и чтения аудиометаданных.

Новые модули создаются строго в **`backend/adapters/outbound/`** (не в `backend/domain/`, чтобы не нарушать правило pure stdlib):

- [ ] Создать `backend/adapters/outbound/fs_rules.py`:
  - единый список служебных каталогов NAS/macOS/VCS (объединить оба текущих списка):
    `@eaDir`, `#recycle`, `.Spotlight-V100`, `.Trashes`, `.fseventsd`, `.TemporaryItems`, `.AppleDouble`, `__pycache__`, `.git`;
  - предикаты проверки скрытых файлов и `._*` AppleDouble;
  - безопасный обход `os.walk(..., followlinks=False)` с пропуском симлинков и однократным `stat()` (экономия сетевых запросов по SMB);
  - хелпер нормализации путей в `NFC`;
  - сверка списков расширений аудио и плейлистов с `AppSettings` (`backend/settings.py`).
- [ ] Создать `backend/adapters/outbound/audio_meta.py` (или `cue_and_tags.py`):
  - чтение тегов через `mutagen` (lossy: MP3/AAC/Vorbis/Opus; lossless: FLAC/ALAC/WAV/AIFF/WV/APE/TAK/TTA; DSD: `DSD64`-`DSD512` для `.dsf`/`.dff`);
  - разбор single-file `.cue` с автоопределением кодировки (`utf-8-sig`, `cp1251`, `latin-1`) и подбором аудиообраза с тем же именем.
- [ ] Перевести на `fs_rules.py` и `audio_meta.py` **только** `backend/adapters/outbound/smb_scanner.py` (`SmbAudioScanner`). Legacy-скрипты на этом шаге не трогать.
- [ ] Прогнать контрольный цикл и зафиксировать коммит (`refactor(outbound): extract shared fs_rules and audio_meta helpers`).

---

### Шаг 3. Пилотная миграция `clean_playlists.py`

**Цель:** отработать полную замену legacy-адаптера на минимальном риске (`clean_playlists.py` использует только stdlib, без `mutagen`).

- [ ] Создать `backend/adapters/outbound/playlist_fs_repository.py`, реализующий `PlaylistRepositoryPort` поверх `fs_rules.py` и `LocalMusicRootGuard` (`path_guard.py`).
- [ ] Прогнать `tests/test_playlist_fs_repository.py` против **нового** адаптера (удобно параметризовать через `subTest` для старой и новой реализации).
- [ ] Переключить `build_container()` в `app.py` с `LegacyCleanPlaylistsRepository` на новый `PlaylistFsRepository`.
- [ ] Переписать корневой `clean_playlists.py` в тонкий интерактивный CLI (`argparse` + цикл подтверждения с `Enter = пропустить`), вызывающий `ScanPlaylists` и `DeletePlaylists` (опционально подключить `SqliteDlnaPlaylistIndex` для отображения статуса MiniDLNA в терминале).
- [ ] Удалить `backend/adapters/outbound/legacy_clean_playlists.py`.
- [ ] Прогнать контрольный цикл и вручную проверить `python3 clean_playlists.py --dry-run` на реальной папке (или временной директории).
- [ ] Закоммитить (`refactor(playlists): replace legacy_clean_playlists with native repository`).

---

### Шаг 4. Миграция `export_tracklist.py`

**Цель:** убрать `legacy_export_tracklist.py` и сделать экспорт `tracklists.json` / `tracklists.md` единым для веб-приложения и CLI.

- [ ] Найти все ссылки на `export_tracklist` и особенно на `load_export_tracklist_helpers()`:
  ```bash
  grep -rn "export_tracklist" backend/ tests/ app.py build_catalog_db.py
  ```
- [ ] Создать `backend/adapters/outbound/tracklist_exporter.py` поверх `fs_rules.py` и `audio_meta.py`, реализующий `TracklistExporterPort` (сохранить поддержку `--music-root`, `--out-json`, `--out-md` и `file_rel_path=None` для `.cue`).
- [ ] Прогнать `tests/test_tracklist_exporter.py` против нового адаптера.
- [ ] Дополнительно сверить структуру и ключи JSON старого и нового экспортёра на одном реальном альбоме и одной папке с single-file `.cue` (убедиться, что `build_catalog_db.py --rebuild` воспринимает вывод без расхождений).
- [ ] Переключить `build_container()` в `app.py` и все найденные вызовы `load_export_tracklist_helpers()` на новый модуль.
- [ ] Оставить в корневом `export_tracklist.py` тонкую CLI-обёртку (с сохранением вызова `python3 export_tracklist.py <папка>` и всех опциональных флагов) поверх `ExportTracklist`.
- [ ] Удалить `backend/adapters/outbound/legacy_export_tracklist.py`.
- [ ] Прогнать контрольный цикл и закоммитить (`refactor(library): migrate export_tracklist into outbound adapter`).

---

### Шаг 5. Решение по `make_m3u.py`

`make_m3u.py` по сути является не исполняемой утилитой, а входным файлом данных (`SIDE_A`, `SIDE_B`, `DEFAULT_ROOT`). Выбрать один вариант:

- [ ] **Вариант А — оставить импорт как внешний файл данных:**
  - переименовать `backend/adapters/outbound/legacy_make_m3u.py` в `ast_m3u_import.py` (убрать метку `legacy`, сохранить безопасное AST-чтение без `exec`/`eval`);
  - вынести путь к файлу данных в `AppSettings` (`backend/settings.py`), например в `imports/make_m3u.py` или путь из переменной окружения;
  - убрать `make_m3u.py` из корня проекта.
- [ ] **Вариант Б — отказаться полностью (если всё вставляется напрямую в «Конструктор»):**
  - удалить `make_m3u.py`, `backend/adapters/outbound/legacy_make_m3u.py`, `LegacyMakeM3UPort`, маршрут `GET /api/import-make-m3u` и обработку `has_make_m3u` во фронтенде (`static/js/`).
- [ ] Прогнать контрольный цикл и закоммитить выбранный вариант.

---

### Шаг 6. Декомпозиция `build_catalog_db.py`

Выполнять **строго в два отдельных коммита**, чтобы не менять код и тесты одновременно.

#### Коммит 6.1 — Перенос кода с сохранением временного фасада

- [ ] Разделить логику `build_catalog_db.py` на модули в `backend/adapters/outbound/` поверх `fs_rules.py` и `audio_meta.py`:
  - `catalog_schema.py` — `init_schema()`, `ensure_track_columns()`, расчёт `dedup_key` и `tape_fit`, представление `v_duplicate_editions`, пересборка `tracks_fts`;
  - `catalog_sync.py` — `sync_catalog_from_disk()` и `backfill_catalog_paths()` (с сохранением NFD/NFC, `duplicate_releases_known`, `.cue`-образов, пропуска `init_schema()` в чистом `--sync --dry-run`);
  - `catalog_builder.py` — `--rebuild` из `--files` и `--input-dir`;
  - `catalog_export.py` — `--export-md` и форматирование `--search`.
- [ ] В корневом `build_catalog_db.py` оставить `argparse`-CLI и **временные реэкспорты** публичных функций:
  ```python
  from backend.adapters.outbound.catalog_sync import (
      backfill_catalog_paths,
      sync_catalog_from_disk,
  )
  ```
- [ ] Прогнать `tests/test_catalog_sync.py` и `tests/test_locate_catalog_track.py` **без единой правки в тестах** — они сразу проверят новую модульную реализацию.
- [ ] Прогнать контрольный цикл (плюс сухой прогон `python3 build_catalog_db.py --db music_catalog.db --sync --music-root /Volumes/MediaServer-1/Music --dry-run`) и закоммитить (`refactor(catalog): split build_catalog_db into outbound modules`).

#### Коммит 6.2 — Перевод импортов в тестах и очистка фасада

- [ ] Перевести импорты в `tests/test_catalog_sync.py` и `tests/test_locate_catalog_track.py` напрямую на `backend.adapters.outbound.catalog_sync` (и смежные модули).
- [ ] Удалить временные реэкспорты из корневого `build_catalog_db.py`, оставив там только тонкий CLI-контроллер.
- [ ] Прогнать контрольный цикл и закоммитить (`refactor(tests): import catalog modules directly and drop facade re-exports`).

---

### Шаг 7 (опционально). Единый CLI-интерфейс

Выполнять, только если захочется полностью очистить корень репозитория:

- [ ] Создать `backend/cli.py` (или `backend/adapters/inbound/cli/`) с подкомандами `python3 -m backend.cli clean`, `export`, `catalog` поверх тех же Use Cases и outbound-адаптеров, что и FastAPI.
- [ ] Либо оставить в корне тонкие обёртки (`clean_playlists.py`, `export_tracklist.py`, `build_catalog_db.py`), либо перенести их в `scripts/` / `cli/`.
- [ ] Обновить разделы запуска и структуры в `README.MD` и `tapemix_studio_v2.md`.

---

## 5. Матрица рисков и митигация

| Узел | Риск | Защита |
| :--- | :--- | :--- |
| `export_tracklist.py` -> `build_catalog_db.py` | Расхождение полей JSON или `file_rel_path` для `.cue` ломает `--rebuild` | Сверить вывод старого и нового экспортёра на тесте и реальном альбоме + `.cue` до удаления `legacy_export_tracklist.py` |
| Разные списки служебных папок | В `clean_playlists.py` есть `.TemporaryItems`, а в `export_tracklist.py` — `.AppleDouble`, `__pycache__`, `.git` | Объединить оба списка в `fs_rules.py` и покрыть в тестах Шага 1 |
| Декомпозиция `build_catalog_db.py` | Потеря регрессий при одновременной правке кода и тестов | Два раздельных коммита (Шаг 6.1 с фасадом и Шаг 6.2 с переводом тестов) |
| SMB и macOS | Регрессия `NFD`/`NFC`, утечка через симлинки, побочные `-wal`/`-shm` | Покрыть `NFD`/`NFC` и симлинки в обоих новых тестах; не подавлять `SecurityBoundaryError` |
| Чистота слоя `domain/` | Случайный импорт `mutagen`, `sqlite3` или `fastapi` в `backend/domain/` | Все новые хелперы с I/O размещать только в `backend/adapters/outbound/` |
| Флаги CLI и привычки запуска | Поломка сохранённых команд из `README.MD` | Сохранить прежнюю сигнатуру `python3 export_tracklist.py <папка>`, `--sync`, `--backfill-paths`, `--dry-run`, `--ext` |

---

## 6. Критерии завершения

- [ ] В `backend/adapters/outbound/` нет файлов с префиксом `legacy_*`.
- [ ] Правила обхода SMB, фильтрации `._*`/системных папок, `NFD`/`NFC`, `mutagen` и разбора `.cue` живут в одном месте (`fs_rules.py` и `audio_meta.py`).
- [ ] `backend/domain/` по-прежнему не импортирует ничего, кроме стандартной библиотеки Python.
- [ ] Все корневые скрипты (или единый `backend.cli`) являются тонкими CLI-контроллерами поверх тех же портов и Use Cases, что и FastAPI.
- [ ] `python3 -m unittest discover -s tests -v` проходит полностью, `Pyrefly` и `Ruff` без замечаний.
- [ ] `--sync --dry-run` на реальной `music_catalog.db` не показывает ложных добавлений/удалений.
- [ ] `README.MD` и `PROJECT_MAP.md` обновлены под новую структуру.