"""
Пакет backend — вся серверная часть TapeMix Studio.

Как устроены слои по Clean Architecture (Роберт Мартин):
  - backend/domain/       -> самое сердце (правила, сущности, парсер, матчер).
                             НЕ знает про FastAPI, SQLite, SMB и старые скрипты.
  - backend/application/  -> сценарии пользователя (Use Cases) и контракты (Ports).
                             (Создадим на Шаге 3.)
  - backend/adapters/     -> «переходники» к внешнему миру: HTTP, SQLite, файлы,
                             легаси-скрипты. (Создадим на Шаге 4.)
  - backend/settings.py   -> настройки запуска, живут снаружи ядра.

Главное правило (Dependency Rule):
  Внешние слои могут импортировать внутренние, а внутренние про внешние — НИКОГДА.
  То есть: adapters -> application -> domain.
"""