"""
main-srv/src/services/service_metrics.py

Utility module for orchestrator statuses, LLM metrics and artifacts.

Responsibilities:
- Mark tasks and steps as running, completed or failed.
- Create orchestrator steps of a given step type.
- Save LLM request metrics to metrics.llm_metrics (local-api and external-api).
- Save full LLM artifacts (messages, raw response, reasoning reference, final params,
  agent version) to metrics.llm_artifacts for analytics and debugging.
- Save reasoning to orchestrator.reasonings.
- Link LLM metrics to orchestrator steps.

Architecture:
- Functions accept IDs and data, execute SQL and return IDs or None.
- Latencies and error timestamps are calculated in PostgreSQL.
- The agent version is taken globally from version.py.

Main functions:
- mark_task_running / complete_task_success / complete_task_error
- create_orchestrator_step / complete_step_success / complete_step_error
- save_llm_metrics / save_llm_artifacts
- save_reasoning / set_step_llm_metric_id / set_step_reasoning_id
"""

__version__ = "0.1.0"
__description__ = "Utility module for updating statuses and saving metrics"

import logging
import psycopg
from psycopg.types.json import Jsonb
from typing import Optional, Dict, Any, List
from datetime import datetime, timezone

# Локальные импорты
from db_manager.db_manager import load_postgres_config

# Единая версия проекта — как в main.py
from version import __version__ as agent_version

# Логгер для модуля
logger = logging.getLogger(__name__)


def mark_task_running(task_id: str) -> None:
    """
    Помечает задачу как выполняющуюся (status='running').
    
    Вызывается оркестратором перед запуском обработчика в потоке.
    
    Args:
        task_id (str): UUID задачи из orchestrator.orchestrator_tasks
        
    Returns:
        None
    """
    db_config: dict = load_postgres_config()
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE orchestrator.orchestrator_tasks
                SET status = 'running'::task_status,
                    started_at = NOW()
                WHERE id = %s
            """, (task_id,))
            conn.commit()
    logger.debug("Task %s is marked as running", task_id[:8])


def complete_task_success(task_id: str, output_data: Optional[Dict[str, Any]] = None) -> None:
    """
    Завершает задачу успешно (status='completed').
    
    Args:
        task_id (str): UUID задачи
        output_data (dict, optional): Результаты выполнения задачи в формате JSON
    """
    db_config: dict = load_postgres_config()
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE orchestrator.orchestrator_tasks
                SET 
                    status = 'completed'::task_status,
                    completed_at = NOW(),
                    output_data = %s,
                    run_latency = EXTRACT(EPOCH FROM (NOW() - started_at)),
                    total_latency = EXTRACT(EPOCH FROM (NOW() - created_at))
                WHERE id = %s
            """, (Jsonb(output_data) if output_data else None, task_id))
            conn.commit()
    logger.info("Task %s completed successfully", task_id[:8])


def complete_task_error(
        task_id: str,
        error_module: str,
        error_message: str
    ) -> None:
        """
        Завершает задачу с ошибкой (status='failed').
        
        Args:
            task_id (str): UUID задачи
            error_module (str): Имя модуля, где произошла ошибка (для трассировки)
            error_message (str): Текст ошибки
            
        Returns:
            None
        """
        db_config: dict = load_postgres_config()
        with psycopg.connect(**db_config) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    UPDATE orchestrator.orchestrator_tasks
                    SET status = 'failed'::task_status,
                        completed_at = NOW(),
                        error_module = %s,
                        error_message = %s,
                        error_timestamp = NOW(),
                        total_latency = EXTRACT(EPOCH FROM (NOW() - created_at)),
                        run_latency = EXTRACT(EPOCH FROM (NOW() - started_at))
                    WHERE id = %s
                """, (error_module, error_message, task_id))
                conn.commit()
        logger.warning("Task %s completed with error: %s", task_id[:8], error_message)


def create_orchestrator_step(
    task_id: str,
    step_number: int,
    step_type_name: str,
    input_data: Optional[Dict[str, Any]] = None
) -> str:
    """
    Создаёт новый шаг оркестратора для задачи.
        
    Args:
        task_id (str): UUID родительской задачи
        step_number (int): Порядковый номер шага в задаче (начинается с 1)
        step_type_name (str): Имя типа шага из orchestrator.step_types.step_name
        input_data (dict, optional): Входные данные шага в формате JSON
                
    Returns:
        str: UUID созданного шага
    """
    db_config: dict = load_postgres_config()
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            # Получаем ID типа шага
            cur.execute("""
                SELECT id FROM orchestrator.step_types 
                WHERE step_name = %s
            """, (step_type_name,))
            row = cur.fetchone()
            if not row:
                raise RuntimeError(f"Step type '{step_type_name}' not found in orchestrator.step_types")
            step_type_id = row[0]
            
            # Создаём шаг
            cur.execute("""
                INSERT INTO orchestrator.orchestrator_steps (
                    task_id,
                    step_number,
                    step_type_id,
                    status,
                    input_data,
                    agent_version,
                    created_at
                ) VALUES (
                    %s, %s, %s, 'pending'::task_status, %s, %s, NOW()
                )
                RETURNING id
            """, (
                task_id,
                step_number,
                step_type_id,
                Jsonb(input_data) if input_data else None,
                agent_version
            ))
            row = cur.fetchone()
            if row is None:
                raise RuntimeError("INSERT into orchestrator.orchestrator_steps returned no id")
            step_id = str(row[0])
            conn.commit()
            
    logger.debug("Step %s created for task %s (type: %s)", step_id[:8], task_id[:8], step_type_name)
    return step_id


def complete_step_success(step_id: str, output_data: Optional[Dict[str, Any]] = None) -> None:
    """
    Завершает шаг успешно (status='completed').
    
    Args:
        step_id (str): UUID шага
        output_data (dict, optional): Результаты выполнения шага
    """
    db_config: dict = load_postgres_config()
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE orchestrator.orchestrator_steps
                SET 
                    status = 'completed'::task_status,
                    completed_at = NOW(),
                    output_data = %s,
                    latency = EXTRACT(EPOCH FROM (NOW() - created_at))
                WHERE id = %s
            """, (Jsonb(output_data) if output_data else None, step_id))
            conn.commit()
    logger.debug("Step %s completed successfully", step_id[:8])


def complete_step_error(
    step_id: str,
    error_module: str,
    error_message: str
) -> None:
    """
    Завершает шаг с ошибкой (status='failed').
    
    Args:
        step_id (str): UUID шага
        error_module (str): Имя модуля, где произошла ошибка
        error_message (str): Текст ошибки
    """
    db_config: dict = load_postgres_config()
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE orchestrator.orchestrator_steps
                SET 
                    status = 'failed'::task_status,
                    completed_at = NOW(),
                    error_module = %s,
                    error_message = %s,
                    error_timestamp = NOW(),
                    latency = EXTRACT(EPOCH FROM (NOW() - created_at))
                WHERE id = %s
            """, (error_module, error_message, step_id))
            conn.commit()
    logger.warning("Step %s completed with error: %s", step_id[:8], error_message)


def save_llm_metrics(
    orchestrator_step_id: str,
    prompt_id: str,
    host: str,
    model: str,
    param: Dict[str, Any],
    cache_n: int,
    prompt_tokens: int,
    completion_tokens: int,
    total_tokens: int,
    host_nctx: int,
    prompt_ms: Optional[float] = None,
    prompt_per_token_ms: Optional[float] = None,
    prompt_per_second: Optional[float] = None,
    predicted_per_second: Optional[float] = None,
    resp_time: Optional[float] = None,
    net_latency: Optional[float] = None,
    full_time: Optional[float] = None,
    error_status: bool = False,
    error_message: Optional[str] = None,
    source: str = "local-api",
    provider: Optional[str] = None,
    finish_reason: Optional[str] = None,
    external_request_id: Optional[str] = None,
    usage_extra: Optional[Dict[str, Any]] = None
) -> str:
    """
    Сохраняет метрики LLM-запроса в metrics.llm_metrics.

    Таблица хранит запросы и к локальному llama-server (source='local-api'),
    и к внешним облачным LLM API (source='external-api').

    Args:
        orchestrator_step_id (str): UUID шага оркестратора, инициировавшего запрос
        prompt_id (str): UUID использованного промпта
        host (str): Имя хоста, где выполнялся запрос
        model (str): Название модели
        param (dict): Параметры генерации (temperature, top_p и т.д.)
        cache_n (int): Количество токенов, взятых из кэша
        prompt_tokens (int): Токены во входном промпте
        completion_tokens (int): Токены в сгенерированном ответе
        total_tokens (int): Общее количество обработанных токенов
        host_nctx (int): Размер контекста (n_ctx) на хосте
        prompt_ms (float, optional): Время обработки промпта в мс (NULL, если не применимо)
        prompt_per_token_ms (float, optional): Среднее время на токен промпта (NULL, если не применимо)
        prompt_per_second (float, optional): Скорость обработки промпта (токенов/сек; NULL, если не применимо)
        predicted_per_second (float, optional): Скорость декодирования ответа (т/с; для external-api — NULL)
        resp_time (float, optional): Общее время генерации ответа в секундах
        net_latency (float, optional): Сетевая задержка в секундах (NULL, если не измерена)
        full_time (float, optional): Полное время выполнения запроса в секундах
        error_time (TIMESTAMPTZ): Заполняется автоматически только при error_status=True
        error_status (bool): Флаг ошибки (по умолчанию False)
        error_message (str, optional): Текст ошибки, если была
        source (str): Источник запроса: 'local-api' или 'external-api'
        provider (str, optional): Имя провайдера из model_routing.yaml
        finish_reason (str, optional): Причина завершения генерации от API
        external_request_id (str, optional): id запроса внешнего API
        usage_extra (dict, optional): Доп. поля usage внешних API (JSONB)

    Returns:
        str: UUID записи метрики
    """
    db_config: dict = load_postgres_config()
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO metrics.llm_metrics (
                    orchestrator_step_id,
                    prompt_id,
                    host,
                    model,
                    param,
                    cache_n,
                    prompt_tokens,
                    completion_tokens,
                    total_tokens,
                    host_nctx,
                    prompt_ms,
                    prompt_per_token_ms,
                    prompt_per_second,
                    predicted_per_second,
                    resp_time,
                    net_latency,
                    full_time,
                    error_status,
                    error_message,
                    error_time,
                    source,
                    provider,
                    finish_reason,
                    external_request_id,
                    usage_extra,
                    agent_version,
                    timestamp
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s, NOW()
                )
                RETURNING id
            """, (
                orchestrator_step_id,
                prompt_id,
                host,
                model,
                Jsonb(param),
                cache_n,
                prompt_tokens,
                completion_tokens,
                total_tokens,
                host_nctx,
                prompt_ms,
                prompt_per_token_ms,
                prompt_per_second,
                predicted_per_second,
                resp_time,
                net_latency,
                full_time,
                error_status,
                error_message,
                datetime.now(timezone.utc) if error_status else None,
                source,
                provider,
                finish_reason,
                external_request_id,
                Jsonb(usage_extra) if usage_extra else None,
                agent_version
            ))
            row = cur.fetchone()
            if row is None:
                raise RuntimeError("INSERT into metrics.llm_metrics returned no id")
            metric_id = str(row[0])
            conn.commit()

    logger.debug("LLM metrics saved: %s (step: %s)", metric_id[:8], (orchestrator_step_id or "none")[:8])
    return metric_id


def save_reasoning(
    orchestrator_step_id: str,
    content: str,
    content_type: str  # 'messages', 'reflection'
) -> Optional[str]:
    """
    Сохраняет рассуждение (Chain of Thought) в orchestrator.reasonings.
        
    Args:
        orchestrator_step_id (str): UUID шага, в рамках которого сгенерировано рассуждение
        content (str): Текст рассуждения
        content_type (str): Тип рассуждения из ENUM reasoning_content_type
               
    Returns:
        str | None: UUID записи рассуждения или None, если не сохранено
    """
    if not content or not content.strip():
        return None
        
    db_config: dict = load_postgres_config()
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO orchestrator.reasonings (
                    orchestrator_step_id,
                    reasoning_content,
                    reasoning_content_type,
                    agent_version,
                    timestamp
                ) VALUES (
                    %s, %s, %s, %s, NOW()
                )
                RETURNING id
            """, (
                orchestrator_step_id,
                content,
                content_type,
                agent_version
            ))
            row = cur.fetchone()
            if row is None:
                raise RuntimeError("INSERT into orchestrator.reasonings returned no id")
            reasoning_id = str(row[0])
            conn.commit()
            
    logger.debug("Reasoning saved: %s (step: %s)", reasoning_id[:8], orchestrator_step_id[:8])
    return reasoning_id


def set_step_llm_metric_id(step_id: str, llm_metric_id: str) -> None:
    """
    Привязывает запись метрики LLM к шагу оркестратора.
    
    Args:
        step_id (str): UUID шага в orchestrator.orchestrator_steps
        llm_metric_id (str): UUID метрики в metrics.llm_metrics
    """
    db_config: dict = load_postgres_config()
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE orchestrator.orchestrator_steps
                SET llm_metric_id = %s
                WHERE id = %s
            """, (llm_metric_id, step_id))
            conn.commit()
    logger.debug("Linked llm_metric_id %s to step %s", llm_metric_id[:8], step_id[:8])


def set_step_reasoning_id(step_id: str, reasoning_id: str) -> None:
    """
    Привязывает запись рассуждения к шагу оркестратора.
    
    Примечание: в текущей схеме рассуждение уже ссылается на шаг через 
    orchestrator.reasonings.orchestrator_step_id. Эта функция может использоваться
    для дополнительной индексации или кэширования, если потребуется в будущем.
    
    В текущей реализации — заглушка для совместимости с интерфейсом.
    
    Args:
        step_id (str): UUID шага
        reasoning_id (str): UUID рассуждения
    """
    # В текущей схеме V001 связь идёт "снизу вверх" (reasoning → step),
    # поэтому обратная ссылка не требуется. Функция оставлена для будущего расширения.
    logger.debug("Reasoning %s already linked to step %s via FK", reasoning_id[:8], step_id[:8])
    pass


def save_llm_artifacts(
    llm_metric_id: str,
    orchestrator_step_id: Optional[str],
    messages: List[Dict[str, str]],
    raw_response: str,
    final_params: Dict[str, Any]
) -> str:
    """
    Сохраняет полные текстовые артефакты LLM-запроса для аналитики.

    Args:
        llm_metric_id: UUID из metrics.llm_metrics
        orchestrator_step_id: UUID шага оркестратора
        messages: Полный массив messages [{role, content}, ...]
        raw_response: Полный сырой ответ LLM-сервера/API (JSON-строка как есть,
                      включая content, reasoning_content, usage, id, timings)
        final_params: Фактически использованные параметры генерации

    Returns:
        str: UUID созданной записи
    """
    db_config = load_postgres_config()
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO metrics.llm_artifacts (
                    llm_metric_id, orchestrator_step_id,
                    messages_json, raw_response,
                    final_params, agent_version
                ) VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (
                llm_metric_id, orchestrator_step_id,
                Jsonb(messages), raw_response,
                Jsonb(final_params), agent_version
            ))
            row = cur.fetchone()
            if row is None:
                raise RuntimeError("INSERT into metrics.llm_artifacts returned no id")
            artifact_id = str(row[0])
            conn.commit()
    logger.debug(f"LLM artifacts saved: {artifact_id[:8]} (metric: {llm_metric_id[:8]})")
    return artifact_id