"""
Доменные исключения — «язык ошибок» нашего приложения.

ЧТО БЫЛО ПЛОХО РАНЬШЕ:
  В старом app.py функции проверки имён файлов, путей и базы SQLite сразу кидали
  `fastapi.HTTPException(status_code=400)`. Из-за этого бизнес-логика была намертво
  прибита к HTTP и FastAPI: её нельзя было переиспользовать в CLI-скрипте или
  протестировать как обычную Python-функцию.

КАК ПРАВИЛЬНО ПО CLEAN ARCHITECTURE:
  Ядро говорит только о СМЫСЛЕ ошибки (валидация, не найдено, конфликт, выход за
  разрешённую папку). А какой именно HTTP-код вернуть (400 / 403 / 404 / 409 / 500) —
  это забота HTTP-адаптера. На Шаге 4 мы напишем один маленький файл
  `error_handlers.py`, который переведёт эти классы в HTTP-ответы.
"""

from __future__ import annotations


class DomainError(Exception):
    """Базовый класс для всех ошибок TapeMix Studio."""

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        # Короткий машиночитаемый код (по желанию) — удобен для логов и фронтенда.
        self.code = code or self.__class__.__name__


class ValidationError(DomainError):
    """Некорректные входные данные: пустое имя, запрещённые символы, плохой формат.
    На границе HTTP превратится в 400 Bad Request."""


class SecurityBoundaryError(DomainError):
    """Попытка выйти за пределы разрешённой папки Music или перезаписать симлинк.
    На границе HTTP превратится в 403 Forbidden."""


class NotFoundError(DomainError):
    """Нужный объект не найден: папка, трек, база catalog.db, файл плейлиста.
    На границе HTTP превратится в 404 Not Found."""


class ConflictError(DomainError):
    """Конфликт состояния: например, файл .m3u уже существует без флага перезаписи.
    На границе HTTP превратится в 409 Conflict."""


class InfrastructureError(DomainError):
    """Сбой внешнего мира (SMB-диск, чтение файла, SQLite, запуск подпроцесса).

    Небольшой прагматичный компромисс: кладём этот класс в общую иерархию,
    чтобы адаптеры могли завернуть «сырые» OSError / sqlite3.Error в понятную ошибку
    для единого обработчика на границе HTTP (500 / 503).
    """