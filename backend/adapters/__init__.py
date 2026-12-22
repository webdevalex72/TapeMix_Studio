# backend/adapters/__init__.py
"""
Слой adapters — граница между сценариями TapeMix Studio и внешним миром.

Содержит два подпакета:
  - outbound/ — реализации портов (файловая система, SMB, SQLite FTS5, легаси-скрипты).
  - inbound/  — входящий HTTP-слой на FastAPI (создадим на Шаге 4B).
"""