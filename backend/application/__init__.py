# backend/application/__init__.py
"""
Слой application — сценарии использования (Use Cases) и контракты (Ports).

Правило зависимостей (Dependency Rule):
  - Этот слой импортирует только стандартную библиотеку Python и `backend.domain`.
  - Он НЕ знает про FastAPI, Pydantic, sqlite3, mutagen, SMB и легаси-скрипты.
  - Внешний мир подключается на Шаге 4 через адаптеры, реализующие `Protocol` из `ports.py`.
"""