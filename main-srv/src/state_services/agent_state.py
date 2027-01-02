"""
main-srv/src/state_services/agent_state.py

Agent global state machine (off / sleep / active) working directly with the database.

Responsibilities:
- Read and change the global agent state via state.agent_lifecycle.
- Guarantee a single open lifecycle record (the current state) via a partial unique index.
- Close dangling lifecycle records on startup and initialize the initial state.
- Record the user (actor) who triggered a transition for multi-user traceability.
- Read the sleep inactivity threshold from settings.state.
- Detect dialogue activity and running tasks to drive transitions.

States:
- off    - agent process is not running (no open lifecycle record);
- sleep  - no active dialogues; background (sleep) tasks are allowed;
- active - at least one user is in dialogue; interactive (active) tasks are allowed.

Architecture:
- All transitions are performed atomically in a single transaction.
- The current state is the lifecycle row with ended_at IS NULL.
- No in-memory state is kept, so the module is safe for multiple interfaces.
"""

__version__ = "0.1.0"
__description__ = "Agent global state machine (off/sleep/active)"

import logging
import psycopg
from psycopg.rows import dict_row
from typing import Optional

# Глобальная версия проекта (из pyproject.toml через version.py)
from version import __version__ as agent_version

# Логгер для модуля
logger = logging.getLogger(__name__)

# Порог неактивности (в минутах) для перехода в sleep по умолчанию.
# Используется, если настройка sleep_after_inactive_minutes отсутствует в settings.state.
DEFAULT_SLEEP_AFTER_MINUTES: float = 10.0


def get_current_state(db_config: dict) -> str:
    """
    Возвращает текущее глобальное состояние агента.

    Текущее состояние — это единственная запись state.agent_lifecycle
    с ended_at IS NULL. Если открытой записи нет — агент выключен ('off').

    Args:
        db_config: параметры подключения к PostgreSQL

    Returns:
        str: 'off', 'sleep' или 'active'
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT state_type
                FROM state.agent_lifecycle
                WHERE ended_at IS NULL
                LIMIT 1
            """)
            row = cur.fetchone()
            if not row:
                return "off"
            return str(row["state_type"])


def enter_state(
    db_config: dict,
    new_state: str,
    reason: str,
    actor_id: Optional[str] = None,
) -> bool:
    """
    Переводит агента в новое состояние (sleep или active).

    Логика (в одной транзакции):
    1. Читает текущее состояние (открытая запись lifecycle).
    2. Если оно уже совпадает с new_state — ничего не делает.
    3. Закрывает текущую открытую запись (ended_at = NOW()).
    4. Вставляет новую открытую запись с новым состоянием и причиной.

    Args:
        db_config: параметры подключения к PostgreSQL
        new_state: новое состояние ('sleep' или 'active')
        reason: причина перехода (значение ENUM lifecycle_change_reason)
        actor_id: UUID пользователя, инициировавшего переход (для user_message)

    Returns:
        bool: True, если состояние было изменено; False — если уже было таким.
    """
    if new_state not in ("sleep", "active"):
        raise ValueError("enter_state supports only 'sleep' and 'active'")

    # UUID может прийти как объект uuid.UUID — приводим к строке для логов.
    actor_id_str = str(actor_id) if actor_id else None

    with psycopg.connect(**db_config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT state_type
                FROM state.agent_lifecycle
                WHERE ended_at IS NULL
                LIMIT 1
            """)
            current_row = cur.fetchone()
            current_state = str(current_row["state_type"]) if current_row else "off"

            if current_state == new_state:
                logger.debug("Agent state is already '%s'", new_state)
                return False

            # Закрываем текущую открытую запись (если она есть).
            cur.execute("""
                UPDATE state.agent_lifecycle
                SET ended_at = NOW()
                WHERE ended_at IS NULL
            """)

            # Вставляем новую открытую запись — это и есть новое текущее состояние.
            cur.execute("""
                INSERT INTO state.agent_lifecycle
                    (actor_id, state_type, reason_change, agent_version)
                VALUES
                    (%s, %s::public.agent_state_type, %s::public.lifecycle_change_reason, %s)
            """, (actor_id_str, new_state, reason, agent_version))
        conn.commit()

    logger.info(
        "Agent state changed: %s -> %s (reason=%s, actor=%s)",
        current_state,
        new_state,
        reason,
        actor_id_str[:8] if actor_id_str else "none",
    )
    return True


def shutdown(db_config: dict, reason: str = "system_shutdown") -> None:
    """
    Фиксирует выключение агента (переход в состояние off).

    Логика (в одной транзакции):
    1. Закрывает текущую открытую запись lifecycle (ended_at = NOW()).
    2. Вставляет уже закрытую запись 'off', документирующую выключение.

    После этого открытых записей нет — get_current_state() вернёт 'off'.

    Args:
        db_config: параметры подключения к PostgreSQL
        reason: причина выключения (значение ENUM lifecycle_change_reason)
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE state.agent_lifecycle
                SET ended_at = NOW()
                WHERE ended_at IS NULL
            """)
            cur.execute("""
                INSERT INTO state.agent_lifecycle
                    (state_type, started_at, ended_at, reason_change, agent_version)
                VALUES
                    ('off'::public.agent_state_type, NOW(), NOW(),
                     %s::public.lifecycle_change_reason, %s)
            """, (reason, agent_version))
        conn.commit()
    logger.info("Agent state changed to off (reason=%s)", reason)


def close_dangling_state(db_config: dict) -> None:
    """
    Очищает повисшее состояние при старте агента и выставляет начальное sleep.

    Логика (в одной транзакции):
    1. Закрывает все открытые записи lifecycle (после краша они остались
       с ended_at IS NULL) и запоминает, была ли такая запись.
    2. Вставляет начальную открытую запись 'sleep'. Причина: 'system_restart',
       если была повисшая открытая запись (краш), иначе 'system_start' (чистый старт).

    Args:
        db_config: параметры подключения к PostgreSQL
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            # Закрываем повисшие открытые записи (причина записи не меняется).
            cur.execute("""
                UPDATE state.agent_lifecycle
                SET ended_at = NOW()
                WHERE ended_at IS NULL
            """)
            dangling_count = cur.rowcount

            # После краша была открытая запись — старт считаем восстановлением.
            start_reason = "system_restart" if dangling_count > 0 else "system_start"

            cur.execute("""
                INSERT INTO state.agent_lifecycle
                    (state_type, reason_change, agent_version)
                VALUES
                    ('sleep'::public.agent_state_type,
                     %s::public.lifecycle_change_reason,
                     %s)
            """, (start_reason, agent_version))
        conn.commit()

    if dangling_count > 0:
        logger.warning(
            "Closed %d dangling agent state record(s); initialized state to sleep (system_restart)",
            dangling_count,
        )
    else:
        logger.info("Agent state initialized to sleep (system_start)")


def get_sleep_after_minutes(db_config: dict) -> float:
    """
    Загружает порог неактивности для перехода в sleep из settings.state.

    Args:
        db_config: параметры подключения к PostgreSQL

    Returns:
        float: порог в минутах (по умолчанию DEFAULT_SLEEP_AFTER_MINUTES)
    """
    try:
        with psycopg.connect(**db_config) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                cur.execute("""
                    SELECT value_float
                    FROM settings.state
                    WHERE param_name = 'sleep_after_inactive_minutes'
                """)
                row = cur.fetchone()
                if row and row["value_float"] is not None:
                    return float(row["value_float"])
    except Exception as exc:
        logger.warning("Failed to load sleep_after_inactive_minutes: %s", exc)
    return DEFAULT_SLEEP_AFTER_MINUTES


def has_recent_activity(db_config: dict, minutes: float) -> bool:
    """
    Проверяет, была ли недавняя активность в каком-либо диалоге за окно minutes.

    Используется оркестратором, чтобы понять, остаётся ли агент в active.
    Активность хранится в dialogues.dialogues.last_activity_at и обновляется
    при каждом сообщении. Статус диалога НЕ учитывается специально: после
    Ctrl+N текущий диалог закрывается (status='completed'), но недавняя
    активность должна удерживать агента в active до истечения таймаута
    неактивности, а не усыплять его мгновенно.

    Args:
        db_config: параметры подключения к PostgreSQL
        minutes: окно неактивности в минутах (порог перехода в sleep)

    Returns:
        bool: True, если есть диалог с last_activity_at не старше окна.
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT EXISTS (
                    SELECT 1
                    FROM dialogues.dialogues
                    WHERE last_activity_at >= NOW() - (%s * INTERVAL '1 minute')
                )
            """, (minutes,))
            row = cur.fetchone()
            return bool(row[0]) if row else False


def get_actor_of_pending_active_task(db_config: dict) -> Optional[str]:
    """
    Находит пользователя, чьё сообщение ждёт обработки в active-режиме.

    Нужен для трассировки: какой пользователь перевёл агента в active.
    Берётся самая приоритетная pending-задача с режимом active, и из её
    сообщения (input_data->>'message_id') извлекается actor_id.

    Args:
        db_config: параметры подключения к PostgreSQL

    Returns:
        str | None: UUID пользователя или None, если задачу/пользователя найти не удалось.
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT m.actor_id AS actor_id
                FROM orchestrator.orchestrator_tasks t
                JOIN orchestrator.task_types tt ON t.task_type_id = tt.id
                LEFT JOIN dialogues.row_messages m
                       ON m.id = (t.input_data->>'message_id')::uuid
                WHERE t.status = 'pending'::public.task_status
                  AND tt.execution_mode = 'active'::public.execution_mode
                ORDER BY t.priority DESC, t.created_at ASC
                LIMIT 1
            """)
            row = cur.fetchone()
            if row and row["actor_id"] is not None:
                return str(row["actor_id"])
            return None


def has_pending_active_task(db_config: dict) -> bool:
    """
    Проверяет, есть ли ожидающая задача с режимом выполнения active.

    Наличие такой задачи означает, что поступило сообщение пользователя
    и агент должен перейти в состояние active, чтобы его обработать.

    Args:
        db_config: параметры подключения к PostgreSQL

    Returns:
        bool: True, если есть pending-задача типа с execution_mode='active'.
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT EXISTS (
                    SELECT 1
                    FROM orchestrator.orchestrator_tasks t
                    JOIN orchestrator.task_types tt ON t.task_type_id = tt.id
                    WHERE t.status = 'pending'::public.task_status
                      AND tt.execution_mode = 'active'::public.execution_mode
                )
            """)
            row = cur.fetchone()
            return bool(row[0]) if row else False


def has_running_task(db_config: dict) -> bool:
    """
    Проверяет, выполняется ли сейчас какая-либо задача оркестратора.

    Используется интерфейсом, чтобы показать заглушку ожидания,
    когда агент в sleep доделывает фоновую задачу перед переходом в active.

    Args:
        db_config: параметры подключения к PostgreSQL

    Returns:
        bool: True, если есть задача со статусом running.
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT EXISTS (
                    SELECT 1
                    FROM orchestrator.orchestrator_tasks
                    WHERE status = 'running'::public.task_status
                )
            """)
            row = cur.fetchone()
            return bool(row[0]) if row else False
