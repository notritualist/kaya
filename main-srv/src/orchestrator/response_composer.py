"""
main-srv/src/orchestrator/response_composer.py

Composes the final response to the user for a user_answer_generation task.

Flow:
1. Load the user message and its dialogue from dialogues.row_messages.
2. Use the message dialogue_id; do not switch to another or a completed dialogue.
3. Load the agent_core_identity prompt and its generation params.
4. Render knowledge placeholders with neutral defaults.
5. Build dialogue history by token budget through orchestrator.context_builder.
6. Trim older turns when the history does not fit the model context.
7. Call ModelService.generate() through the routed provider.
8. Save reasoning, LLM metrics and full LLM artifacts with a reasoning reference.
9. Save the agent response to dialogues.row_messages.
10. Complete the orchestrator step and task.

Notes:
- All responses are bound to the dialogue via dialogue_id (no session_id in
  dialogues.row_messages).
- The step stores llm_metric_id in its own column, so output_data does not
  duplicate it.
- The current message is always sent with the user role for this task type.
"""

__version__ = "0.1.0"
__description__ = "Module for generating the final response to the user"


import logging
import socket
import psycopg
from psycopg.rows import dict_row
from datetime import datetime, timezone
from typing import Optional, Dict, Any

# Локальные импорты проекта
from db_manager.db_manager import load_postgres_config
from model_service.model_service import ModelService
from orchestrator.context_builder import (
    build_history_context,
    count_message_tokens,
    load_dialogue_history,
    load_history_token_limit,
    truncate_text_to_tokens,
)
from services.service_metrics import (
    mark_task_running,
    create_orchestrator_step,
    complete_step_success,
    complete_step_error,
    complete_task_success,
    complete_task_error,
    save_llm_metrics,
    save_reasoning,
    set_step_reasoning_id,
    set_step_llm_metric_id,
    save_llm_artifacts,
)
from services.local_place import get_local_datetime_string
from version import __version__ as agent_version

# Логгер для модуля
logger = logging.getLogger(__name__)


# =============================================================================
# === МОДЕЛЬ ФОРМИРОВАНИЯ КОНТЕКСТА ПО ТОКЕНАМ =================================
# =============================================================================
# - n_ctx сервера = 262144 токена (из configs/model_routing.yaml)
# - DEFAULT_MAX_TOKENS = 131072 (половина контекста: резерв на генерацию ответа)
# - available_for_context = (n_ctx - max_tokens) * CONTEXT_SAFETY_MARGIN_PERCENT
#   Запас 10% покрывает округления и служебную разметку chat-template.
# - history_token_limit загружается из settings.dialogues
#   (param_name = 'history_token_limit'). Если параметра нет, используется
#   весь доступный остаток контекста.
# - Итоговый бюджет истории = min(history_token_limit,
#   available_for_context - system_tokens - current_message_tokens).
# - История режется целыми turn: сначала убирается хвост, затем второй
#   sticky-turn и только в крайнем случае первый.
# =============================================================================
DEFAULT_MAX_TOKENS: int = 131072
CONTEXT_SAFETY_MARGIN_PERCENT: float = 0.9  # 10% запас


def _render_system_prompt(prompt_text: str) -> str:
    """
    Подставляет данные в системный промпт.

    Плейсхолдеры:
        {{knowledge_self}}      →  Базовые сведения об агенте (память о себе)
        {{knowledge_user}}      →  Накопленные сведения о пользователе
        {{knowledge_topic}}     →  Накопленные знания по теме вопроса
        {{current_datetime}}    →  Текущая локальная дата и время хоста (Debian)

    Если данных пока нет, подставляются нейтральные заглушки. Они не должны
    заставлять модель отказываться от ответа на общие вопросы.

    Подстановка идёт через простое замещение строк: если в тексте промпта
    какого-то плейсхолдера нет (например, у процедурных промптов), то этот
    текст просто не изменяется — дата/время туда не добавляются.
    """
    replacements = {
        "{{knowledge_self}}": "Сведений о себе пока нет.",
        "{{knowledge_user}}": "Сведений о пользователе пока нет.",
        "{{knowledge_topic}}": "Специальных знаний по этому вопросу пока нет; опираюсь на историю диалога и общие знания.",
        # Текущую дату и время вычисляем в момент рендера промпта.
        "{{current_datetime}}": get_local_datetime_string(),
    }

    rendered = prompt_text
    for placeholder, value in replacements.items():
        rendered = rendered.replace(placeholder, value)
    return rendered


def compose_final_response(task_id: str, input_data: Dict[str, Any]) -> None:
    """
    Генерирует финальный ответ пользователю по задаче user_answer_generation.

    Логика:
    1. Загружает сообщение пользователя и его диалог.
    2. Работает только с dialogue_id исходного сообщения, не переключаясь
       на другой или завершённый диалог.
    3. Читает промпт agent_core_identity и параметры генерации.
    4. Подставляет плейсхолдеры промпта (по умолчанию — нейтральные тексты).
    5. Собирает историю текущего диалога по token-бюджету.
    6. При переполнении обрезает историю целыми turn; текущее сообщение
       обрезается только в крайнем случае.
    7. Вызывает ModelService.generate() через выбранного провайдера.
    8. Сохраняет рассуждение, метрики LLM и полные артефакты.
    9. Сохраняет ответ агента в dialogues.row_messages.
    10. Завершает шаг и задачу со статусом completed.
    """
    db_config = load_postgres_config()
    mark_task_running(task_id)
    message_id = input_data.get("message_id")
    
    if not message_id:
        error_msg = f"Missing message_id in task {task_id} input_data"
        logger.error(error_msg)
        complete_task_error(task_id, error_module="response_composer", error_message=error_msg)
        return

    # === 1. Загрузка исходного сообщения пользователя ===
    with psycopg.connect(**db_config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("""
                SELECT m.id, m.row_text, m.dialogue_id, m.actor_id, m.timestamp,
                       d.status AS dialogue_status
                FROM dialogues.row_messages m
                JOIN dialogues.dialogues d ON d.id = m.dialogue_id
                WHERE m.id = %s
            """, (message_id,))
            msg = cur.fetchone()
            if not msg:
                error_msg = f"Message {message_id} not found in dialogues.row_messages"
                logger.error(error_msg)
                complete_task_error(task_id, error_module="response_composer", error_message=error_msg)
                return

            user_content = msg["row_text"]
            dialogue_id = str(msg["dialogue_id"])
            user_actor_id = str(msg["actor_id"])
            user_msg_timestamp = msg["timestamp"]
            dialogue_status = str(msg["dialogue_status"])

            logger.debug(f"Loaded user message {message_id[:8]} from dialogue {dialogue_id[:8]}")

    # === 2. Диалог берём из сообщения ===
    # Новый диалог создаётся в SessionManager.save_message(). Здесь нельзя
    # вызывать ensure_active_dialogue(): он может вернуть другой диалог сессии
    # и подтянуть чужую/завершённую историю.
    if dialogue_status != "active":
        logger.info(
            "Message dialogue %s has status '%s'; using its own history without switching",
            dialogue_id[:8],
            dialogue_status,
        )

    # === 3. Загрузка промпта и параметров генерации ===
    with psycopg.connect(**db_config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            # Ищем актуальный системный промпт (testing или active)
            cur.execute("""
                SELECT id, text, params
                FROM orchestrator.prompts
                WHERE name = 'agent_core_identity'
                  AND status IN ('testing'::prompt_status, 'active'::prompt_status)
                ORDER BY created_at DESC
                LIMIT 1
            """)
            prompt = cur.fetchone()
            if not prompt:
                error_msg = "Prompt 'agent_core_identity' not found in database"
                logger.error(error_msg)
                complete_task_error(task_id, error_module="response_composer", error_message=error_msg)
                return

            prompt_id = str(prompt["id"])
            raw_system_prompt = prompt["text"]
            model_params = prompt["params"] or {}

            
    # === 4. Подстановка плейсхолдеров в системный промпт ===
    system_prompt = _render_system_prompt(raw_system_prompt)
    logger.debug("System prompt rendered")

    # === 5. Расчёт лимитов токенов ===
    model = ModelService()

    model_name = model_params.get("model_name")
    if not model_name:
        error_msg = "Missing 'model_name' in prompt params"
        logger.error(error_msg)
        complete_task_error(task_id, error_module="response_composer", error_message=error_msg)
        return

    # Получаем n_ctx через роутер
    model_info = model.get_model_info(model_name)
    n_ctx = int(model_info.get("n_ctx", 32768))

    # Получаем max_tokens из промпта или используем дефолт
    max_tokens = int(model_params.get("max_tokens") or DEFAULT_MAX_TOKENS)

    # Максимально допустимое количество токенов под контекст (с запасом)
    available_for_context = max(
        0,
        int((n_ctx - max_tokens) * CONTEXT_SAFETY_MARGIN_PERCENT),
    )

    system_tokens = count_message_tokens(system_prompt, model_name)
    current_message_tokens = count_message_tokens(user_content, model_name)

    # === 6. Сборка истории по token-бюджету ===
    history_rows = load_dialogue_history(
        db_config=db_config,
        dialogue_id=dialogue_id,
        current_message_id=message_id,
        current_timestamp=user_msg_timestamp,
    )
    history_token_limit = load_history_token_limit(db_config)
    context_result = build_history_context(
        history_rows=history_rows,
        history_token_limit=history_token_limit,
        available_for_context=available_for_context,
        system_tokens=system_tokens,
        current_message_tokens=current_message_tokens,
        model_name=model_name,
    )

    history_messages = context_result.messages
    history_message_ids = context_result.message_ids

    # Текущее сообщение для этой задачи всегда идёт ролью user.
    # TODO: Для будущих задач, где сообщение может быть инициировано агентом,
    # потребуется отдельно определять роль текущего сообщения.
    messages = [
        {"role": "system", "content": system_prompt},
        *history_messages,
        {"role": "user", "content": user_content},
    ]

    total_input_tokens = (
        system_tokens + context_result.history_tokens + current_message_tokens
    )
    current_message_trimmed = False

    # Крайняя мера: если system + текущее сообщение не влезают, обрезаем
    # текущее сообщение по токенам с конца. Это единственный warning при обрезке.
    if total_input_tokens > available_for_context:
        allowed_current_tokens = max(
            0,
            available_for_context - system_tokens - context_result.history_tokens,
        )
        trimmed_user_content = truncate_text_to_tokens(user_content, allowed_current_tokens, model_name)
        removed_tokens = max(
            0,
            current_message_tokens - count_message_tokens(trimmed_user_content, model_name),
        )
        logger.warning(
            "Current message trimmed: removed %d tokens from the end, available=%d",
            removed_tokens,
            available_for_context,
        )
        user_content = trimmed_user_content
        current_message_tokens = count_message_tokens(user_content, model_name)
        total_input_tokens = (
            system_tokens + context_result.history_tokens + current_message_tokens
        )
        current_message_trimmed = True
        messages = [
            {"role": "system", "content": system_prompt},
            *history_messages,
            {"role": "user", "content": user_content},
        ]

    # === 7. Создание шага оркестратора ===
    step_input = {
        "message_id": message_id,
        "prompt_id": prompt_id,
        "token_count": total_input_tokens,
        "history_messages_count": len(history_messages),
        "history_tokens": context_result.history_tokens,
        "history_budget": context_result.history_budget,
        "history_message_ids": history_message_ids,
        "context_trimmed": context_result.context_trimmed,
    }

    # Детали обрезки пишем только когда она реально была.
    if context_result.context_trimmed or current_message_trimmed:
        step_input["trimming"] = {
            "history_messages": context_result.trimmed_messages_count,
            "history_tokens": context_result.trimmed_tokens,
            "current_message": current_message_trimmed,
        }

    step_id = create_orchestrator_step(
        task_id=task_id,
        step_number=1,
        step_type_name="user_answer_generation",
        input_data=step_input,
    )

    # === 8. Вызов модели ===
    logger.debug(f"Calling ModelService.generate with {len(messages)} messages")

    # Фильтруем остальные параметры (без model_name)
    safe_params = {
        k: v for k, v in model_params.items()
        if k in [
            "temperature", "top_p", "top_k", "min_p", "max_tokens",
            "presence_penalty", "repetition_penalty", "stop", "chat_template_kwargs",
            "reasoning_budget_tokens", "reasoning_budget_message", "enable_thinking"
        ]
    }

    try:
        result = model.generate(
            messages=messages,
            model_name=model_name,  # ← ЯВНО ПЕРЕДАЁМ
            **safe_params
        )
    except Exception as e:
        logger.exception(f"ModelService generation failed: {e}")
        complete_step_error(step_id, error_module="ModelService", error_message=str(e))
        complete_task_error(task_id, error_module="response_composer", error_message=str(e))
        return

    if not result.get("success"):
        error_msg = result.get("error", "Unknown model generation error")
        logger.error(f"Model returned failure: {error_msg}")
        complete_step_error(step_id, error_module="response_composer", error_message=error_msg)
        complete_task_error(task_id, error_module="response_composer", error_message=error_msg)
        return

    # === 9. Обработка ответа модели ===
    # === 10. Извлечение ответа и рассуждения ===
    # llama-server с Qwen3.5 возвращает reasoning_content как отдельное поле
    clean_response: str = result.get("response", "") or result.get("content", "")
    reasoning_text: Optional[str] = result.get("reasoning_content") or result.get("reasoning")

    if not clean_response:
        clean_response = "[Empty response]"
        logger.warning("Generated response is empty")

    # === 11. Сохранение рассуждений (если есть) ===
    reasoning_id = None
    if reasoning_text and reasoning_text.strip():
        reasoning_id = save_reasoning(
            orchestrator_step_id=step_id,
            content=reasoning_text.strip(),
            content_type="messages"
        )
        if reasoning_id:
            set_step_reasoning_id(step_id, reasoning_id)
            logger.debug(f"Reasoning saved: {reasoning_id[:8]}")

    # === 12. Запись метрик LLM ===
    metrics = result.get("metrics", {})
    timings = metrics.get("timings", {})
    usage = metrics.get("usage", {})

    # Время генерации ответа: predicted_ms — это время декодирования
    # (от llama-server) или полное время запроса (для внешнего API).
    # Если поле не пришло — оставляем NULL, а не 0.
    predicted_ms = timings.get("predicted_ms")
    resp_time = predicted_ms / 1000 if predicted_ms is not None else None

    llm_metric_id = save_llm_metrics(
        orchestrator_step_id=step_id,
        prompt_id=prompt_id,
        host=socket.gethostname(),
        model=metrics.get("model", "unknown"),
        param=model_params,
        cache_n=timings.get("cache_n", 0),
        prompt_tokens=usage.get("prompt_tokens", 0),
        completion_tokens=usage.get("completion_tokens", 0),
        total_tokens=usage.get("total_tokens", 0),
        host_nctx=metrics.get("host_nctx", 0),
        prompt_ms=timings.get("prompt_ms"),
        prompt_per_token_ms=timings.get("prompt_per_token_ms"),
        prompt_per_second=timings.get("prompt_per_second"),
        predicted_per_second=timings.get("predicted_per_second"),
        resp_time=resp_time,
        net_latency=timings.get("net_latency"),
        full_time=timings.get("full_time"),
        error_status=False,
        source=result.get("source", "local-api"),
        provider=result.get("provider_name"),
        finish_reason=metrics.get("finish_reason"),
        external_request_id=metrics.get("external_request_id"),
        usage_extra=metrics.get("usage_extra")
    )

    # === 13 Сохранение артефактов (полный промпт + сырой ответ сервера + параметры) ===
    save_llm_artifacts(
        llm_metric_id=llm_metric_id,
        orchestrator_step_id=step_id,
        messages=messages,
        raw_response=result.get("raw_response", ""),
        final_params=safe_params,
    )

    # === 14. Расчёт задержки ответа (answer_latency) ===
    answer_timestamp = datetime.now(timezone.utc)
    if user_msg_timestamp.tzinfo is None:
        user_msg_timestamp = user_msg_timestamp.replace(tzinfo=timezone.utc)
    answer_latency = (answer_timestamp - user_msg_timestamp).total_seconds()

    # === 15. Сохранение ответа в dialogues.row_messages ===
    try:
        with psycopg.connect(**db_config) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id FROM users.actors WHERE type = 'system'::actor_type LIMIT 1")
                sys_actor = cur.fetchone()
                if not sys_actor:
                    raise RuntimeError("System actor not found in users.actors")
                system_actor_id = sys_actor[0]

                cur.execute("""
                    INSERT INTO dialogues.row_messages (
                        parent_message_id,
                        actor_id,
                        actor_type,
                        responded_by_actor_id,
                        dialogue_id,
                        row_text,
                        answer_latency,
                        orchestrator_step_id,
                        agent_version,
                        timestamp
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                """, (
                    message_id,
                    system_actor_id,
                    "system",
                    user_actor_id,
                    dialogue_id,
                    clean_response,
                    answer_latency,
                    step_id,
                    agent_version,
                    answer_timestamp
                ))
                row = cur.fetchone()
                if row is None:
                    raise RuntimeError("INSERT into dialogues.row_messages returned no id")
                response_id = str(row[0])
                conn.commit()
                logger.info(f"Agent response saved: {response_id[:8]}, latency={answer_latency:.2f}s")
                

    except Exception as e:
        logger.error(f"Failed to save response to DB: {e}", exc_info=True)
        complete_step_error(step_id, error_module="response_composer", error_message=str(e))
        complete_task_error(task_id, error_module="response_composer", error_message=str(e))
        return

    # === 16. Привязка метрик к шагу оркестратора ===
    # llm_metric_id хранится в orchestrator.orchestrator_steps, а не в сообщениях
    try:
        set_step_llm_metric_id(step_id, llm_metric_id)
    except Exception as e:
        logger.warning(f"Failed to link llm_metric_id to step: {e}")

    # === 17. Завершение шага и задачи ===
    # В output_data шага не дублируем llm_metric_id: он уже хранится
    # в колонке orchestrator.orchestrator_steps.llm_metric_id.
    step_output = {
        "response_message_id": response_id,
        "reasoning_id": reasoning_id,
    }
    # У задачи отдельной колонки метрики нет, поэтому для неё оставляем ссылку.
    task_output = {
        **step_output,
        "llm_metric_id": llm_metric_id,
    }
    complete_step_success(step_id, output_data=step_output)
    complete_task_success(task_id, output_data=task_output)
    logger.info(f"Task {task_id[:8]} and step {step_id[:8]} completed successfully")