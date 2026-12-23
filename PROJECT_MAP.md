# Карта проекта: tapemix_studio

Сформировано: `2026-12-23 07:24:27`  
Корень: `/Volumes/MediaServer-1/Code/tapemix_studio`  
Файлов (без мусора и пропущенных каталогов): **110** (9.0 MB, ~210727 строк текста)

Легенда Git: `T` — tracked, `U` — untracked, `I` — ignored.

## Дерево проекта

```text
tapemix_studio/
├── .cleanup_backup/  [пропущено] (59 файлов, 683.2 KB)
├── .git/  [пропущено] (199 файлов, 494.6 KB)
├── .vscode/  [пропущено] (1 файлов, 132 B)
├── backend/
│   ├── adapters/
│   │   ├── inbound/
│   │   │   ├── __init__.py  (1.0 KB, 26 стр.) [T]
│   │   │   ├── deps.py  (2.2 KB, 74 стр.) [T]
│   │   │   ├── error_handlers.py  (2.2 KB, 60 стр.) [T]
│   │   │   ├── routes_builder.py  (1.8 KB, 57 стр.) [T]
│   │   │   ├── routes_catalog.py  (2.6 KB, 82 стр.) [T]
│   │   │   ├── routes_library.py  (3.5 KB, 95 стр.) [T]
│   │   │   ├── routes_playlists.py  (1.8 KB, 56 стр.) [T]
│   │   │   └── schemas.py  (9.1 KB, 281 стр.) [T]
│   │   ├── outbound/
│   │   │   ├── __init__.py  (1.0 KB, 33 стр.) [T]
│   │   │   ├── dlna_index.py  (8.2 KB, 215 стр.) [T]
│   │   │   ├── legacy_clean_playlists.py  (9.3 KB, 223 стр.) [T]
│   │   │   ├── legacy_export_tracklist.py  (4.3 KB, 118 стр.) [T]
│   │   │   ├── legacy_make_m3u.py  (3.8 KB, 103 стр.) [T]
│   │   │   ├── m3u_file_writer.py  (3.5 KB, 91 стр.) [T]
│   │   │   ├── path_guard.py  (4.6 KB, 103 стр.) [T]
│   │   │   ├── smb_scanner.py  (15.0 KB, 388 стр.) [T]
│   │   │   └── sqlite_catalog.py  (12.6 KB, 336 стр.) [T]
│   │   └── __init__.py  (430 B, 8 стр.) [T]
│   ├── application/
│   │   ├── use_cases/
│   │   │   ├── __init__.py  (956 B, 39 стр.) [T]
│   │   │   ├── builder.py  (8.2 KB, 214 стр.) [T]
│   │   │   ├── catalog.py  (14.7 KB, 395 стр.) [T]
│   │   │   ├── library.py  (2.4 KB, 68 стр.) [T]
│   │   │   └── playlists.py  (6.5 KB, 197 стр.) [T]
│   │   ├── __init__.py  (595 B, 9 стр.) [T]
│   │   └── ports.py  (13.0 KB, 358 стр.) [T]
│   ├── domain/
│   │   ├── __init__.py  (2.4 KB, 100 стр.) [T]
│   │   ├── errors.py  (3.1 KB, 56 стр.) [T]
│   │   ├── m3u_rules.py  (6.2 KB, 160 стр.) [T]
│   │   ├── matcher.py  (8.9 KB, 240 стр.) [T]
│   │   ├── models.py  (11.1 KB, 321 стр.) [T]
│   │   ├── parser.py  (14.2 KB, 399 стр.) [T]
│   │   └── text_norm.py  (4.8 KB, 112 стр.) [T]
│   ├── __init__.py  (1.1 KB, 16 стр.) [T]
│   └── settings.py  (5.3 KB, 138 стр.) [T]
├── json_lists/
│   ├── tracklists_Collection.json  (918.1 KB, 28613 стр.) [I | защищён]
│   ├── tracklists_Collection.md  (103.6 KB, 2063 стр.) [I | защищён]
│   ├── tracklists_FAV.json  (1.1 MB, 33396 стр.) [I | защищён]
│   ├── tracklists_FAV.md  (121.3 KB, 2436 стр.) [I | защищён]
│   ├── tracklists_FAVNEW.json  (350.0 KB, 11062 стр.) [I | защищён]
│   ├── tracklists_FAVNEW.md  (36.6 KB, 763 стр.) [I | защищён]
│   ├── tracklists_HiRes.json  (420.6 KB, 13466 стр.) [I | защищён]
│   ├── tracklists_HiRes.md  (43.8 KB, 940 стр.) [I | защищён]
│   ├── tracklists_Research.json  (272.7 KB, 8754 стр.) [I | защищён]
│   └── tracklists_Research.md  (27.8 KB, 622 стр.) [I | защищён]
├── old_files/
│   ├── catalog_compact.txt  (150.0 KB, 809 стр.) [I]
│   ├── tracklists-Collection.json  (661.4 KB, 25043 стр.) [I]
│   ├── tracklists-Collection_albums.txt  (8.4 KB, 126 стр.) [I]
│   ├── tracklists-Collection_full.txt  (43.8 KB, 126 стр.) [I]
│   ├── tracklists-FAV.json  (775.8 KB, 29234 стр.) [I]
│   ├── tracklists-FAVNEW.json  (252.9 KB, 9695 стр.) [I]
│   ├── tracklists-FAVNEW.md  (37.4 KB, 779 стр.) [I]
│   ├── tracklists-FAVNEW_albums.txt  (2.5 KB, 42 стр.) [I]
│   ├── tracklists-FAVNEW_full.txt  (16.3 KB, 42 стр.) [I]
│   ├── tracklists-FAV_albums.txt  (9.8 KB, 150 стр.) [I]
│   ├── tracklists-FAV_full.txt  (54.4 KB, 150 стр.) [I]
│   ├── tracklists-HiRes.json  (304.5 KB, 11647 стр.) [I]
│   ├── tracklists-HiRes_albums.txt  (3.4 KB, 56 стр.) [I]
│   ├── tracklists-HiRes_full.txt  (21.2 KB, 56 стр.) [I]
│   ├── tracklists-Moritz.json  (2.7 KB, 104 стр.) [I]
│   ├── tracklists-NPM.json  (4.0 KB, 155 стр.) [I]
│   ├── tracklists-Pocket.json  (5.5 KB, 223 стр.) [I]
│   ├── tracklists-Research.json  (189.5 KB, 7312 стр.) [I]
│   ├── tracklists-Research_albums.txt  (2.1 KB, 35 стр.) [I]
│   ├── tracklists-Research_full.txt  (12.5 KB, 35 стр.) [I]
│   ├── tracklists-Truffaz.json  (73.9 KB, 2876 стр.) [I]
│   ├── tracklists.md  (105.7 KB, 2102 стр.) [I]
│   └── tracklists_Truffaz_new.json  (25.6 KB, 971 стр.) [I | проверить]
├── static/
│   ├── css/
│   │   └── styles.css  (15.3 KB, 897 стр.) [T]
│   ├── js/
│   │   ├── domain/
│   │   │   ├── duplicates.js  (3.1 KB, 94 стр.) [T]
│   │   │   ├── jcard.js  (3.6 KB, 102 стр.) [T]
│   │   │   ├── naming.js  (3.2 KB, 97 стр.) [T]
│   │   │   └── tape.js  (3.5 KB, 101 стр.) [T]
│   │   ├── services/
│   │   │   ├── api.js  (5.8 KB, 207 стр.) [T]
│   │   │   └── prefs.js  (3.3 KB, 87 стр.) [T]
│   │   ├── tabs/
│   │   │   ├── builder.js  (17.0 KB, 384 стр.) [T]
│   │   │   ├── catalog.js  (7.4 KB, 167 стр.) [T]
│   │   │   ├── library.js  (6.9 KB, 160 стр.) [T]
│   │   │   └── playlists.js  (15.3 KB, 354 стр.) [T]
│   │   ├── ui/
│   │   │   ├── dom.js  (639 B, 21 стр.) [T]
│   │   │   ├── folder_modal.js  (2.9 KB, 73 стр.) [T]
│   │   │   ├── jcard_modal.js  (1.5 KB, 44 стр.) [T]
│   │   │   ├── modal.js  (2.1 KB, 68 стр.) [T]
│   │   │   └── toast.js  (645 B, 21 стр.) [T]
│   │   ├── config.js  (867 B, 25 стр.) [T]
│   │   ├── main.js  (6.7 KB, 185 стр.) [T]
│   │   └── store.js  (9.0 KB, 280 стр.) [T]
│   └── index.html  (21.7 KB, 406 стр.) [T]
├── tests/
│   ├── fakes.py  (10.2 KB, 272 стр.) [T]
│   ├── test_catalog_sync.py  (18.7 KB, 420 стр.) [T]
│   ├── test_dlna_index.py  (15.4 KB, 404 стр.) [T]
│   ├── test_locate_catalog_track.py  (25.6 KB, 641 стр.) [T]
│   ├── test_m3u_rules.py  (4.3 KB, 103 стр.) [T]
│   ├── test_matcher.py  (8.2 KB, 187 стр.) [T]
│   ├── test_parser.py  (8.8 KB, 226 стр.) [T]
│   └── test_save_m3u_use_case.py  (10.8 KB, 268 стр.) [T]
├── .gitignore  (629 B) [T | защищён]
├── README.MD  (20.2 KB, 226 стр.) [T | защищён]
├── adr_001_dlna_keenetic_vs_music_catalog_db.md  (10.9 KB, 104 стр.) [T]
├── app.py  (6.3 KB, 195 стр.) [T]
├── build_catalog_db.py  (91.1 KB, 2526 стр.) [T]
├── clean_playlists.py  (23.9 KB, 514 стр.) [T]
├── compact_tracklists.py  (4.2 KB, 117 стр.) [T | проверить]
├── export_compact_catalog.py  (4.0 KB, 113 стр.) [T | проверить]
├── export_tracklist.py  (22.2 KB, 650 стр.) [T]
├── make_m3u.py  (5.2 KB, 143 стр.) [T]
├── music_catalog.db  (2.3 MB) [I | защищён]
├── pyrefly.toml  (172 B, 2 стр.) [I | защищён]
├── requirements.txt  (66 B, 4 стр.) [T | защищён]
├── tapemix_studio_v2.md  (60.1 KB, 559 стр.) [T | проверить]
└── tapemix_studio_v2_clean_architecture.md  (23.2 KB, 226 стр.) [T]
```

## Сводка по расширениям

| Расширение | Файлов | Размер |
| :--- | ---: | ---: |
| `.json` | 15 | 5.2 MB |
| `.db` | 1 | 2.3 MB |
| `.md` | 11 | 590.5 KB |
| `.py` | 49 | 449.3 KB |
| `.txt` | 12 | 324.6 KB |
| `.js` | 18 | 93.5 KB |
| `.html` | 1 | 21.7 KB |
| `.css` | 1 | 15.3 KB |
| `<без расш.>` | 1 | 629 B |
| `.toml` | 1 | 172 B |

## Пропущенные служебные каталоги

| Каталог | Файлов | Размер |
| :--- | ---: | ---: |
| `.cleanup_backup/` | 59 | 683.2 KB |
| `.git/` | 199 | 494.6 KB |
| `.vscode/` | 1 | 132 B |

## Мусор ОС и кэш (безопасная очистка)

Всего к очистке: **28.0 KB**

- `.DS_Store` (10.0 KB)
- `backend/.DS_Store` (6.0 KB)
- `backend/adapters/.DS_Store` (6.0 KB)
- `backend/application/.DS_Store` (6.0 KB)

## Кандидаты на ручную проверку

> Внимание: отсутствие статических ссылок не гарантирует, что файл не нужен (возможны динамические импорты или запуск из CLI).

| Путь | Тип | Размер | Git | Причина |
| :--- | :--- | ---: | :--- | :--- |
| `compact_tracklists.py` | file | 4.2 KB | tracked | нет статических ссылок в коде/конфигах |
| `export_compact_catalog.py` | file | 4.0 KB | tracked | нет статических ссылок в коде/конфигах |
| `tapemix_studio_v2.md` | file | 60.1 KB | tracked | имя похоже на дубликат или старую версию |
| `old_files/tracklists_Truffaz_new.json` | file | 25.6 KB | ignored | имя похоже на дубликат или старую версию |
