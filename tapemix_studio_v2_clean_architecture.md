# Архитектура TapeMix Studio v2 (Clean Architecture по Роберту Мартину)

## 1. Честный разбор ошибок плана v1 и текущего кода

Первая версия плана (`utils / services / api`) — это **группировка по техническим слоям**, а не Clean Architecture. Если просто разрезать текущий `app.py` по таким папкам, старые архитектурные проблемы переедут вместе с кодом:

1. **Нарушение Правила зависимостей (Dependency Rule):**
   * В текущем `app.py` инфраструктурные функции (`_open_catalog_db`, `resolve_root_or_400`, `sanitize_m3u_filename`) бросают `HTTPException` из FastAPI. Ядро приложения знает, что оно работает по HTTP.
   * Невозможно переиспользовать логику в CLI-скрипте или протестировать без поднятия веб-сервера.
2. **Primitive Obsession и грязные словари:**
   * Трек передаётся везде как нетипизированный `dict` с временными полями `_n_title`, `_c_title`, `_n_folder`, которые потом вычищаются костылём `public_track()`.
   * Если переименовать ключ в одном месте, ошибка всплывёт только в браузере в рантайме.
3. **Прямая протечка легаси-скриптов в ядро:**
   * `app.py` напрямую импортирует `clean_playlists`, `export_tracklist`, `make_m3u` через правку `sys.path`. Любое изменение в старых скриптах ломает весь бэкенд.
4. **Смешение бизнес-сценария и I/O в контроллерах:**
   * В `api_catalog_locate_track` прямо внутри HTTP-роута выполняется медленный `os.walk` по сетевому SMB-диску.
   * В `api_save_m3u` перемешаны проверка симлинков, расчёт общей папки, запись на диск (неатомарная — при обрыве сети файл испортится) и чтение кэша.
5. **Глобальное мутабельное состояние `_SCAN_CACHE`:**
   * Неинкапсулированный глобальный словарь на уровне модуля: нет TTL, нет потокобезопасности (FastAPI крутит sync-эндпоинты в пуле потоков!).
6. **Нарушение Humble Object Pattern на фронтенде:**
   * Логика вычисления дублей, доминирующего артиста, имени `00A - ...`, лимитов ленты и форматирования J-card зашита в функции, которые одновременно трогают `document.getElementById(...)`.
   * Вкладка «Каталог БД» напрямую вызывает `addTrackFromLibrary()` -> `syncAutoFilenames()` -> `renderSides()` -> жёсткая связность между вкладками.
7. **Хардкод персональных констант:**
   * Строки `Pioneer N-50A → Sony TC-K970ES`, `http://192.168.1.1`, пресеты кассет зашиты прямо в JS-шаблон.
8. **Отсутствие тестов на критичные алгоритмы:**
   * Парсер (`parse_single_block`) и матчер (`match_entry`) — самая сложная и хрупкая часть проекта, но сейчас их нельзя проверить за миллисекунды без SMB-шары.

---

## 2. Главный принцип: Правило зависимостей (Dependency Rule)

Концентрические круги архитектуры. **Любой `import` может указывать только внутрь:**

```text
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
```

* **`domain`** не импортирует **ничего**, кроме стандартной библиотеки Python (`dataclasses`, `re`, `ast`, `unicodedata`, `pathlib`).
* **`application`** импортирует только `domain` и описывает нужные внешние зависимости через `typing.Protocol` (**Dependency Inversion Principle**).
* **`adapters`** реализуют эти `Protocol` (SQLite, SMB, легаси-скрипты) и переводят HTTP-запросы в вызовы Use Cases.
* **`app.py`** — **Composition Root**: единственное место, где всё собирается вместе.

---

## 3. Целевая структура проекта (Screaming Architecture)

Папки «кричат» о том, что делает система (кассетные миксы, каталог, плейлисты), а не о фреймворке:

```text
tapemix_studio/
├── app.py                        # Composition Root (~60–80 строк): сборка зависимостей + запуск uvicorn
├── clean_playlists.py            # Легаси CLI (не трогаем — прячем за адаптер)
├── export_tracklist.py           # Легаси CLI (не трогаем — прячем за адаптер)
├── make_m3u.py                   # Легаси CLI (не трогаем — читаем безопасно через AST-адаптер)
├── build_catalog_db.py           # Утилита сборки SQLite-базы
├── export_compact_catalog.py     # Утилита компактного экспорта
├── music_catalog.db              # SQLite FTS5 база коллекции
│
├── backend/
│   ├── __init__.py
│   ├── settings.py               # Конфигурация из окружения / дефолты (пути, лимиты, аудиоформаты)
│   │
│   ├── domain/                   # ЧИСТОЕ ЯДРО (0 внешних зависимостей, 100% тестируется в памяти)
│   │   ├── models.py             # @dataclass(frozen=True): Track, CatalogTrack, ParsedEntry, MatchResult,
│   │   │                         #   LibraryScanResult, PlaylistInfo, SavedPlaylist, FolderListing
│   │   ├── errors.py             # DomainError, ValidationError, NotFoundError,
│   │   │                         #   ConflictError, SecurityBoundaryError, InfrastructureError
│   │   ├── text_norm.py          # norm_loose, norm_compact, parse_disc_track, strip_trailing_duration, fmt_time
│   │   ├── parser.py             # Разбор Python-кортежей, Markdown-таблиц, J-card, табуляции, текста
│   │   ├── matcher.py            # Скоринг альбома/названия/номера трека -> MatchResult (без _n_* полей!)
│   │   └── m3u_rules.py          # Бизнес-правила .m3u под MiniDLNA: санитизация имени, расчёт общей папки
│   │                             #   (чтобы не было ../), запрет .m3u8 -> .m3u, проверка форматов
│   │
│   ├── application/              # СЦЕНАРИИ И КОНТРАКТЫ (Use Cases + Ports)
│   │   ├── ports.py              # typing.Protocol: MusicRootPort, FolderBrowserPort, AudioScannerPort,
│   │   │                         #   CatalogRepositoryPort, M3UWriterPort, PlaylistRepositoryPort,
│   │   │                         #   TracklistExporterPort, LegacyMakeM3UPort
│   │   └── use_cases/
│   │       ├── library.py        # ListRoots, BrowseFolder, ScanLibrary, ExportTracklist
│   │       ├── builder.py        # ImportFromMakeM3U, ParseAndMatchTracklist, SaveM3USide
│   │       ├── catalog.py        # GetCatalogStatus, SearchCatalog, ResolveTracklist, LocateCatalogTrack
│   │       └── playlists.py      # ScanPlaylists, PreviewPlaylist, DeletePlaylists
│   │
│   └── adapters/                 # ГРАНИЦА С ВНЕШНИМ МИРОМ
│       ├── outbound/             # Реализации Ports (I/O, БД, сеть, легаси-обёртки)
│       │   ├── path_guard.py     # Проверка корней Music, защита от path traversal и симлинков
│       │   ├── smb_scanner.py    # Обход SMB, извлечение тегов + потокобезопасный кэш (threading.Lock)
│       │   ├── sqlite_catalog.py # Read-only SQLite + FTS5 + ограниченный поиск папки релиза с кэшем индекса папок
│       │   ├── m3u_file_writer.py# Атомарная запись UTF-8 LF (.tmp -> os.replace), защита от битых файлов на SMB
│       │   ├── legacy_clean_playlists.py  # ACL-адаптер к clean_playlists.py
│       │   ├── legacy_export_tracklist.py # ACL-адаптер к export_tracklist.py
│       │   └── legacy_make_m3u.py         # Безопасное AST-чтение make_m3u.py (без exec/eval)
│       └── inbound/              # HTTP-слой (FastAPI)
│           ├── error_handlers.py # ЕДИНСТВЕННЫЙ маппер DomainError -> HTTP 400/403/404/409/500/503
│           ├── schemas.py        # Pydantic-модели запросов и ответов (DTO только на границе HTTP)
│           ├── deps.py           # FastAPI Depends() для доступа к Use Cases из app.state
│           ├── routes_library.py # /api/config, /api/browse, /api/scan, /api/export-tracklist
│           ├── routes_builder.py # /api/import-make-m3u, /api/parse-and-match, /api/save-m3u
│           ├── routes_catalog.py # /api/catalog/status, /search, /resolve, /locate-track
│           └── routes_playlists.py # /api/playlists/scan, /preview, /delete
│
├── tests/                        # Мгновенные unit-тесты (< 0.2 сек, без SMB, без FastAPI, без SQLite)
│   ├── fakes.py                  # In-memory реализации портов
│   ├── test_parser.py            # Кортежи, MD-таблицы, J-card, SIDE A/B split, кириллица
│   ├── test_matcher.py           # Выбор точной версии, неоднозначность, не найден, спецверсии в скобках
│   ├── test_m3u_rules.py         # Общая родительская папка, санитизация имён, .m3u8 -> .m3u
│   └── test_save_m3u_use_case.py # Конфликт перезаписи, симлинки, выход за корень, расчёт времени
│
└── static/                       # Нативные ES-модули (0 сборки, 0 npm/Vite, каждый файл 80–180 строк)
    ├── index.html                # Чистый каркас + подключение main.js (~260 строк)
    ├── css/
    │   └── styles.css            # Только стили (variables, layout, components)
    └── js/
        ├── main.js               # Bootstrap, подписки на store, маршрутизация вкладок
        ├── config.js             # Пресеты лент, дефолты J-card (Pioneer N-50A, Sony TC-K970ES) и ссылка Keenetic
        ├── store.js              # Минимальный Pub/Sub Store + actions (единый источник состояния)
        ├── domain/               # ЧИСТЫЙ JS без DOM и без fetch (100% логики конструктора)
        │   ├── tape.js           # Лимиты ленты, MM:SS, расчёт запаса/перебора и пауз
        │   ├── duplicates.js     # Поиск дублей по файлу / названию / core-названию
        │   ├── naming.js         # Вывод доминирующего артиста и имени 00A - Artist C90.m3u
        │   └── jcard.js          # Чистая генерация текста J-card и легенды по годам
        ├── services/             # Сайд-эффекты браузера
        │   ├── api.js            # Единая обёртка fetch() + типизированные ошибки ApiError
        │   └── prefs.js          # Чтение/запись localStorage с версией схемы
        ├── ui/                   # Переиспользуемые примитивы
        │   ├── dom.js            # $, esc, trackKey
        │   ├── toast.js          # Уведомления
        │   ├── modal.js          # Управление модалками + askConfirm
        │   ├── folder_modal.js   # Выбор папки на шаре
        │   └── jcard_modal.js    # Окно предпросмотра/копирования J-card
        └── tabs/                 # Humble Views: только рисуют state и вызывают store actions
            ├── builder.js        # Вставка списков, рендер Side A/B, сохранение .m3u
            ├── library.js        # Таблица текущей папки + фильтр + экспорт tracklists
            ├── catalog.js        # FTS5-поиск по music_catalog.db + кнопки +A / +B
            └── playlists.js      # Сканирование, предпросмотр и безопасное удаление плейлистов
```

---

## 4. Ключевые инженерные улучшения (глубже, чем просто «разбить файлы»)

### 4.1. Индексация треков в `matcher.py` без грязных `_n_*` полей
Вместо мутации словарей и последующего вырезания `public_track()` создаём внутренний value object `IndexedTrack(track: Track, norm_title: str, compact_title: str, norm_album: str, norm_folder: str, norm_rel_dir: str, norm_stem: str)` внутри `matcher.py`. Наружу всегда возвращается только чистый неизменяемый `Track`.

### 4.2. Потокобезопасный кэш и быстрое нахождение файлов из БД
* В `smb_scanner.py` словарь кэша защищается `threading.Lock()` (FastAPI выполняет обычные `def`-роуты в нескольких потоках).
* В `LocateCatalogTrack` убираем повторный `os.walk` по SMB на каждый клик `+ A`:
  * *Сразу:* адаптер кэширует карту `folder_name_lower -> [rel_paths]` с кнопкой/флагом сброса.
  * *Следующей итерацией (в `build_catalog_db.py`):* сохранять точный `rel_path` релиза (а при желании и `file_rel_path` трека) прямо в `music_catalog.db`, чтобы `LocateCatalogTrack` находил файл за `O(1)` без обхода сети.

### 4.3. Атомарная запись `.m3u` на сетевую шару SMB
В `m3u_file_writer.py` пишем сначала во временный файл `.tapemix_<uuid>.tmp` (или без ведущей точки `~tapemix_tmp.m3u`, чтобы macOS не создавал лишний `._*` AppleDouble и MiniDLNA не дёргался раньше времени — удаляем/атомарно подменяем `os.replace(tmp, out_path)`). Если SMB отвалится посреди записи, старый рабочий плейлист останется целым.

### 4.4. Единый источник состояния на фронтенде (Pub/Sub Store)
Вместо прямых вызовов между вкладками (`catalog.js` -> `builder.js`):
* `catalog.js` вызывает `store.addTrack("A", track)`.
* `store.js` обновляет `state.sideA`, пересчитывает `autoFileA` через `domain/naming.js` и уведомляет подписчиков.
* `builder.js` и бейджи в шапке сами перерисовываются из одного места.

### 4.5. Антикоррупционный слой (Anti-Corruption Layer) для легаси-скриптов
Старые скрипты `clean_playlists.py`, `export_tracklist.py`, `make_m3u.py` продолжают работать из терминала как раньше. Но внутри `backend/domain` и `backend/application` о них **никто не знает** — их касаются только 3 тонких файла в `backend/adapters/outbound/legacy_*.py`.

---

## 5. Принципы SOLID и Component Principles в действии

| Принцип | Где нарушалось в старом коде | Как решено в архитектуре v2 |
|---|---|---|
| **SRP** (единственная ответственность) | `app.py` (700+ строк) делал всё: HTTP, SQLite, SMB, парсинг, скоринг, запись файлов | 1 модуль / Use Case = 1 причина для изменения |
| **OCP** (открытость/закрытость) | Добавить новый источник треков (например, JSON или другой индекс) -> править роуты | Достаточно добавить новую реализацию `CatalogRepositoryPort` |
| **ISP** (разделение интерфейсов) | Общая зависимость от монолитных модулей | Узкие `Protocol` на 1–3 метода (`M3UWriterPort`, `AudioScannerPort` и т.д.) |
| **DIP** (инверсия зависимостей) | Бизнес-логика зависела от `FastAPI`, `sqlite3`, `clean_playlists` | Ядро и Use Cases зависят от абстракций `ports.py`; сборка только в `app.py` |
| **ADP** (ациклические зависимости) | Взаимные вызовы в JS (`catalog` -> `library` -> `builder`) | Строгий граф: `tabs -> store -> domain` и `adapters -> application -> domain` |
| **Humble Object** | Доменная логика в DOM-обработчиках и HTTP-роутах | Чистые `domain/*.py`, `domain/*.js` отдельно от FastAPI и DOM |

---

## 6. Где НЕ нужно переусложнять (Прагматизм / YAGNI)

Роберт Мартин сам предупреждает: *архитектура должна снижать стоимость изменений, а не плодить бойлерплейт*. Поэтому сознательно **НЕ** делаем:
* **Никаких DI-фреймворков** (`dependency-injector` и т.п.) — в `app.py` всё честно собирается 20 строками обычного Python.
* **Никаких лишних `Protocol` для чистой логики** — `parser.py` и `matcher.py` это чистые функции, оборачивать их в интерфейсы бессмысленно.
* **Никакого React / Vite / npm / TypeScript build-step** — для локальной утилиты нативные ES-модули дают ту же модульность без сборки.
* **Никакого дублирующего маппера сущностей** там, где `dataclasses.asdict()` или простой конструктор справляются в 3 строки.

---

## 7. Безопасный план миграции (Strangler Fig — маленькими партиями)

Чтобы ни один файл не обрезался и приложение всегда оставалось рабочим:

1. **Шаг 1 — Фундамент ядра (`backend/settings.py`, `backend/domain/*`):**
   * Выносим модели, доменные ошибки, нормализацию текста, парсер, матчер, правила `.m3u`.
   * Критерий готовности: весь `domain` импортируется без FastAPI/SMB/БД и покрыт быстрыми тестами.
2. **Шаг 2 — Тесты ядра (`tests/test_parser.py`, `tests/test_matcher.py`, `tests/test_m3u_rules.py`):**
   * Закрываем регрессии до переноса I/O (проверяем `SIDE A`/`B`, скобки `(Aranjuez Version)`, `00A`, общую родительскую папку).
3. **Шаг 3 — Порты и Use Cases (`backend/application/*`):**
   * Описываем `ports.py` и 4 файла сценариев (`library.py`, `builder.py`, `catalog.py`, `playlists.py`).
4. **Шаг 4 — Адаптеры и новый `app.py` (`backend/adapters/*` + Composition Root):**
   * Реализуем `outbound` (потокобезопасный кэш, атомарный `.m3u`, read-only FTS5, ACL для легаси) и тонкие `inbound`-роуты + `error_handlers.py`.
   * Проверяем `pytest` и запуск `python3 app.py` (`/docs` + все эндпоинты).
5. **Шаг 5 — Фронтенд: CSS, чистый HTML и ядро JS (`static/css/styles.css`, `static/index.html`, `static/js/domain/*`, `store.js`, `services/*`):**
   * Вычищаем обрыв `index.html`, выносим все стили и чистую JS-логику без DOM.
6. **Шаг 6 — UI-примитивы и вкладки (`static/js/ui/*`, `static/js/tabs/*`, `main.js`):**
   * Собираем 4 компактные вкладки, включая рабочие кнопки **`+ A` / `+ B`** во вкладке «Каталог БД».
7. **Шаг 7 — Доп. апгрейд каталога (опционально):**
   * Добавляем хранение точного `file_rel_path` / канонического `rel_path` в `build_catalog_db.py`, чтобы полностью убрать поиск по SMB в `LocateCatalogTrack`.