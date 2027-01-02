"""
main-srv/src/memory/semantic_memory/workers/normalize.py

Worker handler for the semantic_normalization task (sleep mode).

Flow (one run = one "крутка"):
1. Load settings and the semantic_memory_normalize prompt.
2. Load not-yet-normalized candidates by ids from the task.
3. Select candidates within the per-run token ceiling (max_normalization_tokens).
4. Build the JSON payload and call the model (metrics/artifacts recorded).
5. Apply plan_normalization: no-op (normalized_at), new version, or reject.
6. If more candidates remain in the task, enqueue another normalization run.
"""

__version__ = "0.1.0"
__description__ = "Semantic memory normalization worker handler"

import json
import logging
from typing import Any, Dict, List

from db_manager.db_manager import load_postgres_config
from services.service_metrics import (
    create_orchestrator_step,
    complete_step_success,
    complete_step_error,
    complete_task_success,
    complete_task_error,
)
from services.tokens_counter import count_tokens
from memory.semantic_memory import facade
from memory.semantic_memory.settings import (
    load_semantic_memory_settings,
    MAX_NORMALIZATION_TOKENS,
)
from memory.semantic_memory.extraction import parse_model_items
from memory.semantic_memory.normalization import (
    plan_normalization,
    ACTION_NOOP,
    ACTION_NEW_VERSION,
)
from memory.semantic_memory.workers.common import call_model_and_record

# Логгер для модуля
logger = logging.getLogger(__name__)

# Имя промпта в orchestrator.prompts.
PROMPT_NORMALIZE = "semantic_memory_normalize"


def normalize_task(task_id: str, input_data: Dict[str, Any]) -> None:
    """
    Обработчик задачи semantic_normalization.

    Args:
        task_id: UUID задачи оркестратора.
        input_data: входные данные задачи (ожидается список candidate_ids).
    """
    db_config = load_postgres_config()
    candidate_ids = [str(x) for x in (input_data.get("candidate_ids") or [])]
    if not candidate_ids:
        error_msg = f"Missing candidate_ids in task {task_id} input_data"
        logger.error(error_msg)
        complete_task_error(task_id, "semantic_normalization", error_msg)
        return

    step_id = None
    try:
        settings_map = load_semantic_memory_settings(db_config)
        prompt = facade.load_prompt(db_config, PROMPT_NORMALIZE)
        if not prompt:
            raise RuntimeError(f"Prompt '{PROMPT_NORMALIZE}' not found")
        prompt_params = prompt.get("params") or {}
        model_name = prompt_params.get("model_name")

        # === 1. Загружаем ещё не нормализованные кандидаты ===
        rows = facade.load_candidates_for_normalization(db_config, candidate_ids)
        if not rows:
            complete_task_success(task_id, {"processed_candidate_ids": []})
            return

        # === 2. Отбор в пределах потолка токенов за крутку ===
        budget = settings_map[MAX_NORMALIZATION_TOKENS]
        selected: List[Dict[str, Any]] = []
        used = 0
        for row in rows:
            tokens = count_tokens(row.get("content") or "", model_name)
            if selected and used + tokens > budget:
                break
            selected.append(row)
            used += tokens
            if used >= budget:
                break

        selected_ids = [str(r["id"]) for r in selected]

        # Шаг создаём ПОСЛЕ отбора: в input_data — реально обрабатываемые кандидаты.
        step_id = create_orchestrator_step(
            task_id=task_id,
            step_number=1,
            step_type_name="semantic_normalization",
            input_data={
                "candidate_ids": selected_ids,
                "candidates_count": len(selected_ids),
            },
        )

        # === 3. Формируем JSON-полезную нагрузку для модели ===
        payload_items = [
            {
                "id": str(r["id"]),
                "content": r.get("content") or "",
                "gender": str(r.get("gender") or "unknown"),
            }
            for r in selected
        ]
        user_content = json.dumps({"items": payload_items}, ensure_ascii=False)

        # === 4. Вызов модели + метрики/артефакты ===
        messages = [
            {"role": "system", "content": prompt["text"]},
            {"role": "user", "content": user_content},
        ]
        result = call_model_and_record(step_id, prompt["id"], prompt_params, messages)
        if not result.get("success"):
            error_msg = result.get("error") or "Unknown model generation error"
            complete_step_error(step_id, "semantic_normalization", error_msg)
            complete_task_error(task_id, "semantic_normalization", error_msg)
            return

        # === 5. Разбор ответа и применение версионной логики ===
        items = parse_model_items(result.get("response", ""))
        normalized_map: Dict[str, str] = {}
        for item in items:
            cid = str(item.get("id") or "").strip()
            if cid:
                normalized_map[cid] = str(item.get("content") or "")

        noop_ids: List[str] = []
        new_versions: List[Dict[str, str]] = []
        rejected_ids: List[str] = []
        for row in selected:
            cid = str(row["id"])
            plan = plan_normalization(
                row.get("content") or "",
                row.get("content_hash") or "",
                normalized_map.get(cid, ""),
            )
            if plan["action"] == ACTION_NEW_VERSION:
                new_id = facade.apply_normalization_new_version(
                    db_config, cid, plan["content"], plan["content_hash"]
                )
                new_versions.append({"source_id": cid, "new_id": str(new_id) if new_id else ""})
            else:
                # noop или rejected (результат отброшен) — проставляем
                # normalized_at, версию не создаём (no-op по контракту).
                facade.apply_normalization_noop(db_config, cid)
                if plan["action"] == ACTION_NOOP:
                    noop_ids.append(cid)
                else:
                    rejected_ids.append(cid)
                    logger.debug("Normalization rejected for %s: %s", cid[:8], plan["reason"])

        # === 6. Если в задаче остались необработанные кандидаты — дослать ===
        selected_set = set(selected_ids)
        leftover_ids = [str(r["id"]) for r in rows if str(r["id"]) not in selected_set]
        if leftover_ids:
            facade.enqueue_normalization(leftover_ids)

        step_output = {
            "processed_candidates": len(selected),
            "processed_candidate_ids": selected_ids,
            "noop_ids": noop_ids,
            "new_versions": new_versions,
            "rejected_ids": rejected_ids,
            "leftover_candidates": len(leftover_ids),
            "leftover_candidate_ids": leftover_ids,
        }
        complete_step_success(step_id, step_output)
        complete_task_success(task_id, step_output)
        logger.info(
            "Semantic normalization done: processed=%d noop=%d new=%d rejected=%d leftover=%d",
            len(selected), len(noop_ids), len(new_versions), len(rejected_ids), len(leftover_ids),
        )

    except Exception as exc:
        logger.exception("Error in semantic normalization (task=%s): %s", task_id[:8], exc)
        if step_id:
            complete_step_error(step_id, "semantic_normalization", str(exc))
        complete_task_error(task_id, "semantic_normalization", str(exc))
