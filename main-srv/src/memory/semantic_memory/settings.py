"""
main-srv/src/memory/semantic_memory/settings.py

Settings for semantic memory (table settings.semantic_memory).

Responsibilities:
- Declare parameter-name constants and their default values.
- Load all settings from settings.semantic_memory with defaults as a fallback.
- Keep a single source of truth for the per-run token ceilings of the workers.

All values are "ceiling per one worker run" (крутка). Subdivision into chunks,
batches or model calls inside a run is the worker's own business and is NOT
controlled by these settings.
"""

__version__ = "0.1.0"
__description__ = "Semantic memory settings constants and loader"

import logging
from typing import Dict

import psycopg
from psycopg.rows import dict_row

# Логгер для модуля
logger = logging.getLogger(__name__)

# =============================================================================
# Константы настроек settings.semantic_memory
# =============================================================================
# Имена параметров в таблице settings.semantic_memory (колонка param_name).
# Фасад и воркеры читают настройки строго по этим константам, а при отсутствии
# значения используют DEFAULT_* ниже.

# Предельная суммарная длина извлекаемых сообщений за одну крутку воркера
# извлечения, в токенах. Воркер сам делит сообщения на части в пределах потолка.
MAX_EXTRACTION_TOKENS = "max_extraction_tokens"

# Предельная суммарная длина содержимого кандидатов, нормализуемых за одну
# крутку воркера нормализации, в токенах. Воркер сам делит кандидатов на части.
MAX_NORMALIZATION_TOKENS = "max_normalization_tokens"

# Предельная длина поля content одного кандидата, в токенах.
MAX_CONTENT_TOKENS = "max_content_tokens"

# Значения по умолчанию (используются, если параметр не найден в БД).
DEFAULT_MAX_EXTRACTION_TOKENS = 1200
DEFAULT_MAX_NORMALIZATION_TOKENS = 2000
DEFAULT_MAX_CONTENT_TOKENS = 120

# Полный набор дефолтов — единым словарём, чтобы загрузчик заполнял пропуски.
DEFAULT_SEMANTIC_MEMORY_SETTINGS: Dict[str, int] = {
    MAX_EXTRACTION_TOKENS: DEFAULT_MAX_EXTRACTION_TOKENS,
    MAX_NORMALIZATION_TOKENS: DEFAULT_MAX_NORMALIZATION_TOKENS,
    MAX_CONTENT_TOKENS: DEFAULT_MAX_CONTENT_TOKENS,
}


def load_semantic_memory_settings(db_config: dict) -> Dict[str, int]:
    """
    Загружает настройки семантической памяти из settings.semantic_memory.

    Логика:
    1. Берём полный набор дефолтов DEFAULT_SEMANTIC_MEMORY_SETTINGS.
    2. Читаем строки settings.semantic_memory (param_name, value_int, value_float).
    3. Если параметр есть в дефолтах — подставляем значение из БД
       (сначала value_int, затем value_float, приведённый к int).

    Args:
        db_config: параметры подключения к PostgreSQL.

    Returns:
        Словарь «имя параметра -> целочисленное значение» со всеми ключами.
        При ошибке чтения возвращаются дефолты (модуль не падает).
    """
    result: Dict[str, int] = dict(DEFAULT_SEMANTIC_MEMORY_SETTINGS)

    try:
        with psycopg.connect(**db_config) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("""
                    SELECT param_name, value_int, value_float
                    FROM settings.semantic_memory
                """)
                for row in cur.fetchall():
                    name = row["param_name"]
                    if name not in result:
                        continue
                    value = row["value_int"]
                    if value is None and row["value_float"] is not None:
                        value = int(row["value_float"])
                    if value is not None and int(value) > 0:
                        result[name] = int(value)
    except Exception as exc:
        logger.warning(
            "Failed to load settings.semantic_memory, using defaults: %s", exc
        )

    logger.debug("Semantic memory settings loaded: %s", result)
    return result
