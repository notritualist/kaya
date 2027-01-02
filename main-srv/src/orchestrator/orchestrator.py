"""
main-srv/src/orchestrator/orchestrator.py

Background loop of the AGI task orchestrator.

Responsibilities:
- Runs as a daemon thread started from main.py.
- Polls orchestrator.orchestrator_tasks with FOR UPDATE SKIP LOCKED.
- Executes one task at a time (single slot via _task_busy): a running task is
  always finished first before the agent state is switched.
- Switches the global agent state (sleep <-> active) based on dialogue activity
  and pending active tasks: sleep when no dialogs are active, active when a
  user message arrives.
- Picks only tasks whose type execution_mode matches the current agent state.
- Skips tasks whose parent_task_id is not completed yet.
- Dispatches user_answer_generation tasks to response_composer.
- Dispatches semantic_extraction and semantic_normalization tasks (sleep mode)
  to the semantic memory workers.
- Closes timed-out dialogues on every pulse via check_dialogue_timeouts.
- Marks pending/running tasks and steps as failed on startup.
- Reads the pulse interval and sleep inactivity threshold from settings.state.

Architecture:
- Tasks are created only through orchestrator.orchestrator_entry.
- Handlers are dispatched through a mapping dict and run in separate threads.
- Task/step statuses and metrics are updated through services.service_metrics.
"""

__version__ = "0.1.0"
__description__ = "AGI agent task orchestrator"

import threading
import time
import logging
import psycopg
from typing import Dict, Callable
from psycopg.rows import dict_row

# Локальные импорты
from db_manager.db_manager import load_postgres_config
from services.service_metrics import mark_task_running, complete_task_error
from dialog_services.dialogue_manager import check_dialogue_timeouts
from state_services.agent_state import (
    get_current_state,
    enter_state,
    get_sleep_after_minutes,
    has_recent_activity,
    has_pending_active_task,
    get_actor_of_pending_active_task,
)

# Логгер для модуля
logger = logging.getLogger(__name__)

# =============================================================================
# НАСТРОЙКИ ОРКЕСТРАТОРА
# =============================================================================

# Флаг работы основного цикла
_running: bool = False

# =============================================================================
# ФЛАГ ЗАНЯТОСТИ ДЛЯ КОНТРОЛЯ ПАРАЛЛЕЛИЗМА
# =============================================================================

# Одиночный слот исполнения: одновременно выполняется не более одной задачи
# оркестратора (любого типа). Это даёт гарантию «доделать текущую задачу перед
# сменой состояния» и не перегружает LLM.
_task_busy: bool = False
_task_lock: threading.Lock = threading.Lock()


def _cleanup_dangling_records(db_config: dict):
    """
    Очищает зависшие записи при старте оркестратора.
    Выполняется один раз при запуске.
    Обрабатывает:
    - задачи со статусом pending/running → failed,
    - шаги со статусом pending/running → failed
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            # Сброс зависших задач
            cur.execute("""
                UPDATE orchestrator.orchestrator_tasks
                SET 
                    status = 'failed'::task_status,
                    completed_at = NOW(),
                    error_module = 'orchestrator_startup',
                    error_message = 'System restart: task interrupted',
                    error_timestamp = NOW(),
                    run_latency = EXTRACT(EPOCH FROM (NOW() - started_at)),
                    total_latency = EXTRACT(EPOCH FROM (NOW() - created_at))
                WHERE status IN ('pending', 'running')
            """)
            tasks_count = cur.rowcount

            # Сброс зависших шагов
            cur.execute("""
                UPDATE orchestrator.orchestrator_steps
                SET 
                    status = 'failed'::task_status,
                    completed_at = NOW(),
                    error_module = 'orchestrator_startup',
                    error_message = 'System restart: step interrupted',
                    error_timestamp = NOW(),
                    latency = EXTRACT(EPOCH FROM (NOW() - created_at))
                WHERE status IN ('pending', 'running')
            """)
            steps_count = cur.rowcount

            conn.commit()

            if tasks_count > 0:
                logger.warning("Cleared %d dangling tasks on startup", tasks_count)
            if steps_count > 0:
                logger.warning("Cleared %d dangling steps on startup", steps_count)

def _get_pending_task(db_config: dict, execution_mode: str):
    """
    Извлекает следующую ожидающую задачу, допустимую в текущем состоянии.

    Берёт задачу, у которой тип имеет execution_mode, совпадающий с
    текущим состоянием агента ('sleep' или 'active'). Задачи выбираются
    по приоритету (выше — раньше) и времени создания (раньше — раньше).
    Пропускает задачи, у которых parent_task_id не завершён.
    Использует FOR UPDATE SKIP LOCKED для защиты от дублирования при многопоточности.

    Args:
        db_config (dict): параметры подключения к PostgreSQL
        execution_mode (str): режим выполнения ('sleep' или 'active')

    Returns:
        dict | None: словарь с полями 'id', 'input_data', 'parent_task_id',
                     'task_type', или None
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT t.id, t.input_data, t.parent_task_id, tt.type_name
                FROM orchestrator.orchestrator_tasks t
                JOIN orchestrator.task_types tt ON t.task_type_id = tt.id
                WHERE t.status = 'pending'::task_status
                  AND tt.execution_mode = %s::public.execution_mode
                ORDER BY t.priority DESC, t.created_at ASC
                LIMIT 1
                FOR UPDATE SKIP LOCKED
            """, (execution_mode,))
            task = cur.fetchone()

            if not task:
                return None

            # psycopg 3 возвращает UUID-колонки как uuid.UUID, а весь остальной
            # код проекта работает с ID как со строками — нормализуем сразу,
            # чтобы дальше не падало на `task_id[:8]`.
            task_id = str(task['id'])
            parent_id = task.get('parent_task_id')
            parent_id_str = str(parent_id) if parent_id else None

            # === ПРОВЕРКА ЗАВИСИМОСТИ ===
            if parent_id_str:
                cur.execute("""
                    SELECT status FROM orchestrator.orchestrator_tasks WHERE id = %s
                """, (parent_id_str,))
                parent_row = cur.fetchone()

                # Если родитель не завершён — пропускаем задачу в этом пульсе
                if not parent_row or parent_row['status'] != 'completed':
                    logger.debug(
                        f"Task {task_id[:8]} skipped: parent {parent_id_str[:8]} "
                        f"status={parent_row['status'] if parent_row else 'missing'}"
                    )
                    # Снимаем блокировку, возвращая задачу в очередь
                    conn.rollback()
                    return None

            return {
                "id": task_id,
                "input_data": task["input_data"],
                "parent_task_id": parent_id_str,
                "task_type": str(task["type_name"]),
            }

def _handle_answer_generation(task_id: str, input_data: dict) -> None:
    """
    Обработчик задачи генерации финального ответа пользователю.
    Запускается в отдельном потоке.
    
    Логика:
    1. Импортирует compose_final_response внутри функции (защита от циклических импортов).
    2. Вызывает композер.
    3. При ошибке — завершает задачу как failed.
    4. Всегда сбрасывает флаг занятости в finally.
    """
    global _task_busy
    try:
        from orchestrator.response_composer import compose_final_response
        compose_final_response(task_id=task_id, input_data=input_data)
    except Exception as exc:
        logger.exception("Error in response_composer (task_id=%s): %s", task_id[:8], exc)
        complete_task_error(
            task_id=task_id,
            error_module="response_composer",
            error_message=str(exc)
        )
    finally:
        with _task_lock:
            _task_busy = False


def _handle_semantic_extraction(task_id: str, input_data: dict) -> None:
    """
    Обработчик задачи извлечения семантической памяти (semantic_extraction).

    Запускается в отдельном потоке. Импорт воркера выполняется лениво, чтобы
    не создавать циклических импортов. Флаг занятости всегда сбрасывается.
    """
    global _task_busy
    try:
        from memory.semantic_memory.workers.extract_semantics import extract_semantics_task
        extract_semantics_task(task_id=task_id, input_data=input_data)
    except Exception as exc:
        logger.exception("Error in semantic extraction worker (task_id=%s): %s", task_id[:8], exc)
        complete_task_error(
            task_id=task_id,
            error_module="semantic_extraction",
            error_message=str(exc),
        )
    finally:
        with _task_lock:
            _task_busy = False


def _handle_semantic_classify(task_id: str, input_data: dict) -> None:
    """
    Обработчик задачи классификации семантической памяти (semantic_classify).

    Запускается в отдельном потоке. Импорт воркера выполняется лениво.
    Флаг занятости всегда сбрасывается.
    """
    global _task_busy
    try:
        from memory.semantic_memory.workers.classify import classify_task
        classify_task(task_id=task_id, input_data=input_data)
    except Exception as exc:
        logger.exception("Error in semantic classify worker (task_id=%s): %s", task_id[:8], exc)
        complete_task_error(
            task_id=task_id,
            error_module="semantic_classify",
            error_message=str(exc),
        )
    finally:
        with _task_lock:
            _task_busy = False


def _handle_semantic_normalization(task_id: str, input_data: dict) -> None:
    """
    Обработчик задачи нормализации семантической памяти (semantic_normalization).

    Запускается в отдельном потоке. Импорт воркера выполняется лениво.
    Флаг занятости всегда сбрасывается.
    """
    global _task_busy
    try:
        from memory.semantic_memory.workers.normalize import normalize_task
        normalize_task(task_id=task_id, input_data=input_data)
    except Exception as exc:
        logger.exception("Error in semantic normalization worker (task_id=%s): %s", task_id[:8], exc)
        complete_task_error(
            task_id=task_id,
            error_module="semantic_normalization",
            error_message=str(exc),
        )
    finally:
        with _task_lock:
            _task_busy = False

 
def load_pulse_seconds(db_config: dict) -> int:
    """Загружает orchestrator_pulse_seconds из settings.state"""
    try:
        with psycopg.connect(**db_config) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT value_float 
                    FROM settings.state 
                    WHERE param_name = 'orchestrator_pulse_seconds'
                """)
                row = cur.fetchone()
                return int(row[0]) if row and row[0] is not None else 1
    except Exception:
        logger.warning("Failed to load orchestrator_pulse_seconds from DB, using default=1")
        return 1

def _orchestrator_loop():
    """
    Основной цикл оркестратора.

    На каждом пульсе:
    1. Закрывает диалоги, у которых истёк таймаут неактивности.
    2. Если слот исполнения свободен — корректирует глобальное состояние:
       - sleep/off -> active, если есть ожидающая active-задача (пришло
         сообщение пользователя); фиксируется пользователь-инициатор;
       - active -> sleep, если нет активных диалогов с недавней активностью.
    3. Если слот свободен — извлекает задачу, допустимую в текущем состоянии
       (execution_mode совпадает с состоянием), по приоритету и времени создания.
    4. Проверяет зависимость parent_task_id (родитель должен быть completed).
    5. Помечает задачу running и запускает обработчик в отдельном потоке.

    Переходы состояний и извлечение задачи выполняются только при свободном
    слоте, поэтому текущая задача всегда доделывается перед сменой состояния.

    Ошибки логируются, цикл продолжает работу после паузы.
    """
    global _task_busy, _running

    db_config = load_postgres_config()
    pulse_seconds = load_pulse_seconds(db_config)
    sleep_after_minutes = get_sleep_after_minutes(db_config)

    logger.info(
        "Orchestrator started. Pulse interval: %d second(s), sleep after %s minute(s)",
        pulse_seconds,
        sleep_after_minutes,
    )

    while _running:
        try:
            # === ПРОВЕРКА ТАЙМАУТОВ ДИАЛОГОВ ===
            check_dialogue_timeouts(db_config)

            current_state = get_current_state(db_config)

            # === ПЕРЕХОДЫ СОСТОЯНИЙ (только при свободном слоте) ===
            if not _task_busy:
                pending_active = has_pending_active_task(db_config)

                if current_state in ("sleep", "off") and pending_active:
                    # Пришло сообщение пользователя — переходим в active и
                    # фиксируем, какой пользователь инициировал переход.
                    actor_id = get_actor_of_pending_active_task(db_config)
                    enter_state(db_config, "active", "user_message", actor_id)
                    current_state = "active"
                elif (
                    current_state == "active"
                    and not pending_active
                    and not has_recent_activity(db_config, sleep_after_minutes)
                ):
                    # Активных диалогов с недавней активностью нет — уходим в сон.
                    enter_state(db_config, "sleep", "inactivity_timeout")
                    current_state = "sleep"

            # === ИЗВЛЕЧЕНИЕ ЗАДАЧИ ПО РЕЖИМУ ТЕКУЩЕГО СОСТОЯНИЯ ===
            if not _task_busy and current_state in ("sleep", "active"):
                task = _get_pending_task(db_config, current_state)

                if task:
                    task_id = task["id"]
                    input_data = task["input_data"]
                    task_type = task["task_type"]

                    mark_task_running(task_id)

                    with _task_lock:
                        _task_busy = True

                    # Маппинг типов -> обработчиков
                    handlers: Dict[str, Callable] = {
                        "user_answer_generation": _handle_answer_generation,
                        "semantic_extraction": _handle_semantic_extraction,
                        "semantic_classify": _handle_semantic_classify,
                        "semantic_normalization": _handle_semantic_normalization,
                    }

                    target = handlers.get(task_type)
                    if not target:
                        complete_task_error(task_id, "orchestrator", f"Unknown task type: {task_type}")
                        with _task_lock:
                            _task_busy = False
                        continue

                    threading.Thread(
                        target=target,
                        args=(task_id, input_data),
                        daemon=True,
                        name=f"Orch-{task_type[:10]}-{task_id[:8]}"
                    ).start()

                    logger.debug(
                        "Launched task %s: %s (state=%s)",
                        task_type, task_id[:8], current_state
                    )

            time.sleep(pulse_seconds)

        except Exception as exc:
            logger.exception("Critical error in orchestrator loop: %s", exc)
            time.sleep(pulse_seconds)


def start_orchestrator() -> threading.Thread | None:
    """
    Запускает оркестратор в фоновом потоке.
    Выполняет очистку зависших записей перед стартом.
    Защищён от повторного запуска.
    
    Returns:
        threading.Thread | None: ссылка на поток или None, если уже запущен
    """
    global _running
    if _running:
        logger.warning("Orchestrator is already running")
        return None

    db_config = load_postgres_config()
    _cleanup_dangling_records(db_config)

    _running = True
    thread = threading.Thread(target=_orchestrator_loop, daemon=True, name="Orchestrator")
    thread.start()

    logger.info("Orchestrator background thread started")
    return thread

def stop_orchestrator():
    """
    Корректно останавливает оркестратор.
    Устанавливает флаг _running = False, после чего цикл завершится.
    """
    global _running
    _running = False
    logger.info("Orchestrator stopped")