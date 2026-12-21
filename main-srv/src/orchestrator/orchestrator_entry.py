"""
main-srv/src/orchestrator/orchestrator_entry.py

Entry point for creating orchestrator tasks.

Responsibilities:
- Validates a user message and resolves its actor.
- Resolves task types from orchestrator.task_types.
- Creates the user_answer_generation task for a user message.
- Supports an optional parent_task_id for dependent tasks.
- Stamps every task with the global agent version.

Supported task type:
- user_answer_generation: generates the final response to the user.

Architecture:
- on_user_message() is the specialized entry point used by interfaces.
- create_orchestrator_task() is the generic validated task creator.
- All modules must create tasks through this module instead of direct INSERT.

Task creation flow for a user message:
1. on_user_message() reads actor_id from dialogues.row_messages.
2. It creates one user_answer_generation task with priority 0.85.
3. The orchestrator picks the task up on its next pulse.
"""

__version__ = "0.1.0"
__description__ = "Entry point for orchestrator"

import logging
import psycopg
from typing import Optional, Dict, Any
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from db_manager.db_manager import load_postgres_config


# Глобальная версия проекта (из pyproject.toml через version.py)
from version import __version__ as agent_version

# Логгер для модуля
logger = logging.getLogger(__name__)


def on_user_message(message_id: str, parent_task_id: Optional[str] = None) -> str:
    """
    Создаёт задачу генерации ответа при получении сообщения пользователя.
    
    Логика:
    1. Валидация message_id и загрузка actor_id из dialogues.row_messages.
    2. Поиск ID типа задачи user_answer_generation в orchestrator.task_types.
    3. Создание задачи генерации ответа с приоритетом 0.85.
    4. Возврат UUID созданной задачи.

    Args:
        message_id: UUID сообщения из dialogues.row_messages
        parent_task_id: UUID родительской задачи (None для первой задачи)

    Returns:
        str: UUID созданной задачи генерации ответа

    Raises:
        ValueError: если message_id пустой или не строка
        RuntimeError: если сообщение не найдено или тип задачи отсутствует в БД
    """
    if not message_id or not isinstance(message_id, str):
        raise ValueError("message_id must be a non-empty string")

    db_config = load_postgres_config()
    conn = None

    try:
        conn = psycopg.connect(**db_config)
        with conn.cursor(row_factory=dict_row) as cur:
            # === 1. Получаем actor_id из сообщения ===
            cur.execute(
                "SELECT actor_id FROM dialogues.row_messages WHERE id = %s",
                (message_id,)
            )
            msg_row = cur.fetchone()
            if not msg_row:
                raise RuntimeError(f"Message {message_id} not found in dialogues.row_messages")
            actor_id = str(msg_row['actor_id'])

            # === 2. Получаем ID типов задач ===
            cur.execute(
                "SELECT id, type_name FROM orchestrator.task_types WHERE type_name IN (%s)",
                ("user_answer_generation",)
            )
            type_rows = {row['type_name']: row['id'] for row in cur.fetchall()}
            
            if "user_answer_generation" not in type_rows:
                raise RuntimeError(
                    "Task type 'user_answer_generation' not found in orchestrator.task_types. "
                )

            generation_type_id = type_rows["user_answer_generation"]

            # === 3. Создаём задачу ГЕНЕРАЦИИ ответа пользователю ===
            cur.execute("""
                INSERT INTO orchestrator.orchestrator_tasks (
                    task_type_id,
                    parent_task_id,
                    input_data,
                    priority,
                    status,
                    agent_version,
                    created_at
                ) VALUES (
                    %(task_type_id)s,
                    %(parent_task_id)s,
                    %(input_data)s,
                    %(priority)s,
                    'pending',
                    %(agent_version)s,
                    NOW()
                )
                RETURNING id
            """, {
                "task_type_id": generation_type_id,
                "parent_task_id": parent_task_id,
                "input_data": Jsonb({"message_id": message_id}),
                "priority": 0.85,  # Приоритет высокий
                "agent_version": agent_version
            })
            row = cur.fetchone()
            if row is None:
                raise RuntimeError("INSERT into orchestrator.orchestrator_tasks returned no id")
            generation_task_id = str(row["id"])

            conn.commit()

            logger.info(
                f"Task created: generation={generation_task_id[:8]} (prio=0.85), "
                f"actor={actor_id[:8]}"
            )
            return generation_task_id

    except psycopg.Error as e:
        if conn:
            conn.rollback()
        logger.error(f"Database error while creating orchestrator tasks: {e}", exc_info=True)
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logger.error(f"Unexpected error in orchestrator_entry: {e}", exc_info=True)
        raise
    finally:
        if conn:
            conn.close()

def create_orchestrator_task(
    task_type_name: str,
    input_data: Dict[str, Any],
    priority: float = 0.5,
    parent_task_id: Optional[str] = None
) -> str:
    """
    Универсальная функция создания задачи оркестратора.

    Единственная точка входа для создания задач: все модули должны
    использовать её вместо прямого INSERT в orchestrator.orchestrator_tasks.

    Логика:
    1. Проверяем, что тип задачи существует в orchestrator.task_types.
    2. Создаём запись в orchestrator.orchestrator_tasks со статусом pending.
    3. Возвращаем UUID созданной задачи.

    Args:
        task_type_name: имя типа задачи (например, user_answer_generation)
        input_data: данные задачи в формате JSON (например, message_id)
        priority: приоритет задачи от 0.0 до 1.0 (по умолчанию 0.5)
        parent_task_id: UUID родительской задачи для зависимых задач

    Returns:
        str: UUID созданной задачи

    Raises:
        RuntimeError: если тип задачи не найден или произошла ошибка БД
    """
    db_config = load_postgres_config()
    
    try:
        with psycopg.connect(**db_config) as conn:
            with conn.cursor(row_factory=dict_row) as cur:
                # 1. Проверяем существование типа задачи
                cur.execute(
                    "SELECT id FROM orchestrator.task_types WHERE type_name = %s",
                    (task_type_name,)
                )
                row = cur.fetchone()
                if not row:
                    raise RuntimeError(
                        f"Task type '{task_type_name}' not found in orchestrator.task_types. "
                        "Ensure migration was applied."
                    )
                task_type_id = row["id"]
                
                # 2. Создаём задачу с parent_task_id
                cur.execute("""
                    INSERT INTO orchestrator.orchestrator_tasks (
                        task_type_id, parent_task_id, input_data, priority, status, 
                        agent_version, created_at
                    ) VALUES (
                        %s, %s, %s, %s, 'pending', %s, NOW()
                    )
                    RETURNING id
                """, (
                    task_type_id, 
                    parent_task_id, 
                    Jsonb(input_data), 
                    priority, 
                    agent_version
                ))
                
                row = cur.fetchone()
                if row is None:
                    raise RuntimeError("INSERT into orchestrator.orchestrator_tasks returned no id")
                task_id = str(row["id"])
                conn.commit()
                
                logger.info(
                    f"Orchestrator task created: type={task_type_name}, "
                    f"task_id={task_id[:8]}, priority={priority}, "
                    f"parent_task_id={parent_task_id[:8] if parent_task_id else 'None'}"
                )
                return task_id
                
    except psycopg.Error as e:
        logger.error(f"Database error creating orchestrator task: {e}", exc_info=True)
        raise RuntimeError(f"Failed to create orchestrator task: {e}") from e