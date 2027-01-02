"""
main-srv/src/memory/semantic_memory/workers/classify.py

Worker handler for the semantic_classify task (sleep mode, no CoT).

Flow (one run):
1. Load the semantic_memory_classify prompt and the node_types dictionary.
2. Load not-yet-classified raw candidates by ids from the task.
3. Knowledge class is fixed by the candidate subject type (code, not the model):
   subject user -> user class; agent -> agent class; third_party/none -> world class.
   If a class has exactly one type in the dictionary, the type is assigned by code
   without the model call; otherwise the model picks one type from the types of
   that class (prompt placeholders {{type_list}}/{{types}} are rendered from the
   dictionary) and the answer is validated against dictionary names and class.
4. Apply explicit source rules by knowledge class (source_actor_type + is_direct):
   system: agent -> reject; world -> world/hypothesis/low; user -> reject;
   user:   agent -> agent/fact/high; world -> world/fact/medium;
           user -> user/fact/high (direct) or user/hypothesis/medium (indirect).
   Rejected raw candidates are deleted.
5. Mark classified_at (user_id author and subject_kind/subject_entity_id are
   already set by code at candidate insert).
6. Enqueue normalization for classified; re-enqueue classification for leftovers.
"""

__version__ = "0.1.0"
__description__ = "Semantic memory classification worker handler (9 types, no CoT)"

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
from memory.semantic_memory import facade
from memory.semantic_memory.extraction import (
    SUBJECT_KIND_TO_KNOWLEDGE_CLASS,
    apply_source_rules,
    render_type_placeholders,
)
from memory.semantic_memory.workers.common import call_model_and_record

# Логгер для модуля
logger = logging.getLogger(__name__)

# Имя промпта в orchestrator.prompts.
PROMPT_CLASSIFY = "semantic_memory_classify"


def _parse_types(response_text: str, allowed_types: set) -> Dict[str, str]:
    """Разбирает ответ классификатора в словарь id -> type (только из справочника)."""
    result: Dict[str, str] = {}
    try:
        data = json.loads(response_text or "{}")
    except (ValueError, TypeError):
        return result
    if not isinstance(data, dict):
        return result
    for item in (data.get("items") or []):
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or "").strip()
        t = str(item.get("type") or "").strip()
        if cid and t in allowed_types:
            result[cid] = t
    return result


def classify_task(task_id: str, input_data: Dict[str, Any]) -> None:
    """
    Обработчик задачи semantic_classify.

    Args:
        task_id: UUID задачи оркестратора.
        input_data: входные данные задачи (ожидается список candidate_ids).
    """
    db_config = load_postgres_config()
    candidate_ids = [str(x) for x in (input_data.get("candidate_ids") or [])]
    if not candidate_ids:
        error_msg = f"Missing candidate_ids in task {task_id} input_data"
        logger.error(error_msg)
        complete_task_error(task_id, "semantic_classify", error_msg)
        return

    step_id = None
    try:
        prompt = facade.load_prompt(db_config, PROMPT_CLASSIFY)
        if not prompt:
            raise RuntimeError(f"Prompt '{PROMPT_CLASSIFY}' not found")
        prompt_params = prompt.get("params") or {}

        # Динамический справочник типов из БД: всё, что в нём есть, участвует
        # в классификации; класс знания типа тоже берётся из справочника.
        node_types = facade.get_node_types(db_config)
        class_by_name = {str(t["name"]): str(t["knowledge_class"]) for t in node_types}
        types_by_class: Dict[str, List[str]] = {}
        for t in node_types:
            types_by_class.setdefault(str(t["knowledge_class"]), []).append(str(t["name"]))

        rows = facade.load_candidates_for_classification(db_config, candidate_ids)
        if not rows:
            complete_task_success(task_id, {"processed_candidate_ids": []})
            return

        selected_ids = [str(r["id"]) for r in rows]

        step_id = create_orchestrator_step(
            task_id=task_id,
            step_number=1,
            step_type_name="semantic_classify",
            input_data={
                "candidate_ids": selected_ids,
                "candidates_count": len(selected_ids),
            },
        )

        # Класс знания предписан типом субъекта (код, не модель). Если у класса
        # в справочнике ровно один тип — тип ставится кодом без вызова модели.
        expected_class: Dict[str, str] = {}
        auto_type: Dict[str, str] = {}
        model_rows: List[Dict[str, Any]] = []
        model_classes: List[str] = []
        for row in rows:
            cid = str(row["id"])
            subject_kind = str(row.get("subject_kind") or "none")
            cls = SUBJECT_KIND_TO_KNOWLEDGE_CLASS.get(subject_kind, "world")
            expected_class[cid] = cls
            class_types = types_by_class.get(cls) or []
            if len(class_types) == 1:
                auto_type[cid] = class_types[0]
            elif class_types:
                model_rows.append(row)
                if cls not in model_classes:
                    model_classes.append(cls)

        type_by_id: Dict[str, str] = {}
        if model_rows:
            model_type_names: List[str] = []
            for cls in model_classes:
                model_type_names.extend(types_by_class.get(cls) or [])
            allowed_names = set(model_type_names)
            model_node_types = [t for t in node_types if str(t["name"]) in allowed_names]
            prompt_text = render_type_placeholders(prompt["text"], model_node_types)
            payload_items = [
                {
                    "id": str(r["id"]),
                    "content": r.get("content") or "",
                    "subject": str(r.get("subject_kind") or "none"),
                }
                for r in model_rows
            ]
            user_content = json.dumps({"items": payload_items}, ensure_ascii=False)
            messages = [
                {"role": "system", "content": prompt_text},
                {"role": "user", "content": user_content},
            ]
            result = call_model_and_record(step_id, prompt["id"], prompt_params, messages)
            if not result.get("success"):
                error_msg = result.get("error") or "Unknown model generation error"
                complete_step_error(step_id, "semantic_classify", error_msg)
                complete_task_error(task_id, "semantic_classify", error_msg)
                return

            parsed = _parse_types(result.get("response", ""), allowed_names)
            for cid, t in parsed.items():
                # Тип принимается только из типов предписанного класса знания.
                if cid in expected_class and class_by_name.get(t) == expected_class[cid]:
                    type_by_id[cid] = t

        classified_ids: List[str] = []
        rejected_ids: List[str] = []
        leftover_ids: List[str] = []

        for row in rows:
            cid = str(row["id"])
            type_hint = auto_type.get(cid) or type_by_id.get(cid)
            if not type_hint:
                leftover_ids.append(cid)
                continue

            knowledge_class = class_by_name.get(type_hint)
            if not knowledge_class:
                leftover_ids.append(cid)
                continue

            is_direct = row.get("is_direct")
            if is_direct is None:
                is_direct = True
            rules = apply_source_rules(
                knowledge_class, bool(is_direct), str(row.get("source_actor_type") or "")
            )
            if rules is None:
                facade.delete_candidate(db_config, cid)
                rejected_ids.append(cid)
                continue

            knowledge_class, validity, confidence = rules
            facade.update_candidate_classification(
                db_config, cid, type_hint, knowledge_class, validity, confidence
            )
            classified_ids.append(cid)

        if classified_ids:
            facade.enqueue_normalization(classified_ids)
        if leftover_ids:
            facade.enqueue_classification(leftover_ids)

        step_output = {
            "processed_candidates": len(rows),
            "processed_candidate_ids": selected_ids,
            "classified_ids": classified_ids,
            "rejected_ids": rejected_ids,
            "leftover_candidate_ids": leftover_ids,
        }
        complete_step_success(step_id, step_output)
        complete_task_success(task_id, step_output)
        logger.info(
            "Semantic classify done: processed=%d classified=%d rejected=%d leftover=%d",
            len(rows), len(classified_ids), len(rejected_ids), len(leftover_ids),
        )

    except Exception as exc:
        logger.exception("Error in semantic classify (task=%s): %s", task_id[:8], exc)
        if step_id:
            complete_step_error(step_id, "semantic_classify", str(exc))
        complete_task_error(task_id, "semantic_classify", str(exc))
