"""
main-srv/src/services/local_place.py

Provides the current local date and time of the host OS (Debian) for prompt rendering.

Responsibilities:
- Return the current local date and time of the machine running the agent.

Notes:
- Only the local date and time are provided for now.
  TODO: add the user's place/location (city) later — not required at the moment.
"""

__version__ = "0.1.0"
__description__ = "Local host date and time provider for system prompt rendering"

import logging
from datetime import datetime
from typing import Optional

# Логгер для модуля
logger = logging.getLogger(__name__)

# Формат даты и времени, который подставляется в системный промпт.
# ISO-подобный вид (год-месяц-день часы:минуты:секунды) понятен модели
# и не зависит от локальных названий дней недели и месяцев.
DATETIME_FORMAT: str = "%Y-%m-%d %H:%M:%S"


def get_local_datetime_string(now: Optional[datetime] = None) -> str:
    """
    Возвращает текущую локальную дату и время хоста.

    Локальное время берётся из системного времени Debian (datetime.now()) и
    форматируется по DATETIME_FORMAT. Пример результата:
        "2026-12-25 19:42:03"

    Имя таймзоны и смещение НЕ выводятся — только локальные дата и время.

    TODO: позже добавить сюда локальное место (город/локацию) пользователя —
    сейчас это не требуется, выводим только дату и время.

    Args:
        now: необязательный datetime для инъекции (удобно для проверок);
             если не передан — берётся текущее локальное время системы.

    Returns:
        Отформатированная строка с локальными датой и временем.
    """
    # Берём текущее локальное время системы (без привязки к таймзоне).
    current = now or datetime.now()

    result = current.strftime(DATETIME_FORMAT)
    logger.debug("Local datetime string: %s", result)
    return result
