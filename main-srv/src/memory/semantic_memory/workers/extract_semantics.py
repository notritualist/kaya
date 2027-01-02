"""
main-srv/src/memory/semantic_memory/workers/extract_semantics.py

Worker handler for the semantic_extraction task (sleep mode).

Flow (one run = one "крутка"):
1. Load settings and the semantic_memory_extract prompt.
2. Load dialogue messages not yet extracted/refused.
3. Select messages within the per-run token ceiling (max_extraction_tokens).
4. Build the context header and the dialogue chunk.
5. Call the model, record metrics/artifacts.
6. Validate quotes, apply source/anti-echo rules, insert candidates.
7. Mark messages done, enqueue normalization for new candidates.
8. If more messages remain, enqueue another extraction run.
"""

__version__ = "0.1.0"
__description__ = "Semantic memory extraction worker handler"

import logging
from typing import Any, Dict

from db_manager.db_manager import load_postgres_config
from services.service_metrics import (
    create_orchestrator_step,
    complete_step_success,
    complete_step_error,
    complete_task_success,
    complete_task_error,
)
from services.tokens_counter import count_tokens
from services.console_notices import build_semantic_notice, notify_owner
from memory.semantic_memory import facade
from memory.semantic_memory.settings import (
    load_semantic_memory_settings,
    MAX_EXTRACTION_TOKENS,
    MAX_CONTENT_TOKENS,
)
from memory.semantic_memory.extraction import (
    parse_model_items,
    derive_raw_candidate,
    filter_agent_delta,
    select_messages_within_budget,
    build_chunk_header,
    build_chunk_text,
    CONTEXT_SUBJECTS_LIMIT,
    MAX_EXTRACTION_ATTEMPTS,
)
from memory.semantic_memory.workers.common import call_model_and_record

# Логгер для модуля
logger = logging.getLogger(__name__)

# Имя промпта в orchestrator.prompts.
PROMPT_EXTRACT_SEMANTICS = "semantic_memory_extract"


def extract_semantics_task(task_id: str, input_data: Dict[str, Any]) -> None:
    """
    Обработчик задачи semantic_extraction.

    Args:
        task_id: UUID задачи оркестратора.
        input_data: входные данные задачи (ожидается dialogue_id).
    """
    db_config = load_postgres_config()
    dialogue_id = str(input_data.get("dialogue_id") or "")
    if not dialogue_id:
        error_msg = f"Missing dialogue_id in task {task_id} input_data"
        logger.error(error_msg)
        complete_task_error(task_id, "semantic_extraction", error_msg)
        return

    step_id = None
    try:
        settings_map = load_semantic_memory_settings(db_config)
        prompt = facade.load_prompt(db_config, PROMPT_EXTRACT_SEMANTICS)
        if not prompt:
            raise RuntimeError(f"Prompt '{PROMPT_EXTRACT_SEMANTICS}' not found")
        prompt_params = prompt.get("params") or {}
        model_name = prompt_params.get("model_name")

        # === 1. Сообщения диалога, ещё не извлечённые/не отклонённые ===
        eligible = facade.load_eligible_messages(db_config, dialogue_id)
        if not eligible:
            task_output = {
                "dialogue_id": dialogue_id,
                "messages_ids": [],
                "candidate_ids": [],
            }
            complete_task_success(task_id, task_output)
            return

        # === 2. Отбор сообщений в пределах потолка за крутку ===
        selected = select_messages_within_budget(
            eligible,
            settings_map[MAX_EXTRACTION_TOKENS],
            lambda text: count_tokens(text, model_name),
        )
        selected_ids = [str(m["id"]) for m in selected]

        # Шаг создаём ПОСЛЕ отбора: в input_data — реально обрабатываемые сообщения.
        step_id = create_orchestrator_step(
            task_id=task_id,
            step_number=1,
            step_type_name="semantic_extraction",
            input_data={
                "dialogue_id": dialogue_id,
                "messages_ids": selected_ids,
                "messages_count": len(selected_ids),
            },
        )

        # === 3. Заголовок контекста и текст чанка ===
        dialogue_info = facade.load_dialogue_info(db_config, dialogue_id)
        subject_names = facade.get_known_subject_names(db_config, CONTEXT_SUBJECTS_LIMIT)
        header = build_chunk_header(
            dialogue_info.get("dialogue_topic") if dialogue_info else None,
            subject_names,
        )
        user_content = build_chunk_text(header, selected)

        # === 4. Отмечаем сообщения как взятые в работу (pending, attempts++) ===
        facade.mark_extraction_pending(db_config, dialogue_id, selected_ids)

        # === 5. Вызов модели + метрики/артефакты ===
        messages = [
            {"role": "system", "content": prompt["text"]},
            {"role": "user", "content": user_content},
        ]
        result = call_model_and_record(step_id, prompt["id"], prompt_params, messages)
        if not result.get("success"):
            error_msg = result.get("error") or "Unknown model generation error"
            facade.mark_extraction_failed(db_config, selected_ids, error_msg, MAX_EXTRACTION_ATTEMPTS)
            complete_step_error(step_id, "semantic_extraction", error_msg)
            complete_task_error(task_id, "semantic_extraction", error_msg)
            return

        # === 6. Разбор ответа модели и валидация пунктов кодом ===
        items = parse_model_items(result.get("response", ""))
        candidates = []
        rejected = 0
        rejected_reasons: list[str] = []
        for item in items:
            cand, reason_text = derive_raw_candidate(
                item, selected, settings_map[MAX_CONTENT_TOKENS], model_name
            )
            if cand is not None:
                candidates.append(cand)
            else:
                rejected += 1
                rejected_reasons.append(reason_text)
                logger.debug("Candidate rejected: %s", reason_text)

        # === 6b. Дельта-дедуп агентских кандидатов (только новое относительно памяти) ===
        agent_hashes = [
            c.get("content_hash")
            for c in candidates
            if c.get("source_actor_type") == "system" and c.get("content_hash")
        ]
        existing_hashes = facade.get_existing_content_hashes(db_config, agent_hashes)
        candidates, agent_deduplicated = filter_agent_delta(candidates, existing_hashes)

        # === 7. Запись сырых кандидатов и отметка сообщений как извлечённых ===
        candidate_ids = facade.insert_raw_candidates(
            db_config, candidates, dialogue_id, chunk_ord=1
        )
        facade.mark_extraction_done(db_config, selected_ids)

        # === 8. Постановка классификации и продолжения извлечения ===
        if candidate_ids:
            facade.enqueue_classification(candidate_ids)

        remaining = facade.load_eligible_messages(db_config, dialogue_id)
        if remaining:
            facade.enqueue_extraction(dialogue_id)
        else:
            # Все сообщения диалога извлечены: сообщаем владельцу консоли,
            # сколько кандидатов ждут подтверждения (sm_row.is_actual).
            total_candidates = facade.count_dialogue_candidates(db_config, dialogue_id)
            if total_candidates:
                notify_owner(build_semantic_notice(dialogue_id, total_candidates))

        step_output = {
            "dialogue_id": dialogue_id,
            "messages_ids": selected_ids,
            "items_returned": len(items),
            "candidate_ids": candidate_ids,
            "candidates_created": len(candidate_ids),
            "candidates_rejected": rejected,
            "rejected_reasons": rejected_reasons,
            "agent_candidates_deduplicated": agent_deduplicated,
            "remaining_messages": len(remaining),
        }
        complete_step_success(step_id, step_output)
        complete_task_success(task_id, step_output)
        logger.info(
            "Semantic extraction done: messages=%d candidates=%d rejected=%d remaining=%d",
            len(selected_ids), len(candidate_ids), rejected, len(remaining),
        )

    except Exception as exc:
        logger.exception("Error in semantic extraction (task=%s): %s", task_id[:8], exc)
        if step_id:
            complete_step_error(step_id, "semantic_extraction", str(exc))
        complete_task_error(task_id, "semantic_extraction", str(exc))
