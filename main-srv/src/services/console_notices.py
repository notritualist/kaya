"""
main-srv/src/services/console_notices.py

Console notices for the owner console user (in-process delivery).

Responsibilities:
- Let the console interface register itself as the active owner console.
- Build the semantic memory verification notice text (pure function).
- Print a notice to the owner console only when it is registered.

Background orchestrator threads call notify_owner(); the console interface
runs its input loop inside prompt_toolkit.patch_stdout() so plain print()
from another thread appears above the active prompt without breaking it.
"""

__version__ = "0.1.0"
__description__ = "Owner console notices for background agent workers"

import logging

# Логгер для модуля
logger = logging.getLogger(__name__)

# Флаг «owner-консоль активна в этом процессе». Включается только консольным
# интерфейсом с типом актора owner; в headless-режиме уведомления молчат.
_owner_console_enabled = False


def enable_owner_console() -> None:
    """Включает вывод уведомлений в консоль (только для актора owner)."""
    global _owner_console_enabled
    _owner_console_enabled = True
    logger.debug("Owner console notices enabled")


def disable_owner_console() -> None:
    """Выключает вывод уведомлений в консоль (консоль закрыта/не owner)."""
    global _owner_console_enabled
    _owner_console_enabled = False
    logger.debug("Owner console notices disabled")


def is_owner_console_enabled() -> bool:
    """Проверяет, зарегистрирована ли owner-консоль в этом процессе."""
    return _owner_console_enabled


def build_semantic_notice(dialogue_id: str, candidates_count: int) -> str:
    """
    Собирает текст уведомления о собранных кандидатах семантической памяти.

    Текст на английском (техническое сообщение консоли): сколько кандидатов
    собрано из какого диалога и что нужно подтвердить их в БД, выставив
    semantic_memory.sm_row.is_actual = true — только подтверждённые
    кандидаты пойдут в векторизацию и дедупликацию.
    """
    return (
        f"\n💾 [Semantic Memory] I have collected {candidates_count} candidate(s) "
        f"from dialogue {dialogue_id}. Please verify them in the database "
        f"(semantic_memory.sm_row.is_actual = true); only confirmed candidates "
        f"are vectorized and deduplicated.\n"
    )


def notify_owner(message: str) -> None:
    """
    Печатает сообщение в консоль владельца, если owner-консоль активна.

    Вызывается из фоновых потоков (воркеры оркестратора). При выключенной
    консоли молча ничего не делает.
    """
    if not _owner_console_enabled:
        return
    print(message, flush=True)
