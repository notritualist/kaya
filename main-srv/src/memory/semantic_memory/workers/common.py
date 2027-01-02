"""
main-srv/src/memory/semantic_memory/workers/common.py

Shared LLM-call helper for semantic memory workers.

Responsibilities:
- Call ModelService.generate() with the worker prompt params.
- Record LLM metrics, artifacts, reasoning and link the metric to the step.
- Return the unified provider result to the worker.
"""

__version__ = "0.1.0"
__description__ = "Shared LLM call helper for semantic memory workers"

import logging
import socket
from typing import Any, Dict, List

from model_service.model_service import ModelService
from services.service_metrics import (
    save_llm_metrics,
    save_llm_artifacts,
    save_reasoning,
    set_step_llm_metric_id,
)

# Логгер для модуля
logger = logging.getLogger(__name__)


def call_model_and_record(
    step_id: str,
    prompt_id: str,
    prompt_params: Dict[str, Any],
    messages: List[Dict[str, str]],
) -> Dict[str, Any]:
    """
    Вызывает модель по параметрам промпта и записывает метрики/артефакты.

    Args:
        step_id: UUID шага оркестратора (для привязки метрик и рассуждений).
        prompt_id: UUID промпта из orchestrator.prompts.
        prompt_params: params промпта (содержит model_name и полный набор параметров).
        messages: список сообщений для модели.

    Returns:
        Унифицированный результат провайдера. При ошибке генерации возвращается
        результат с success=False (метрики в этом случае не пишутся).
    """
    model_name = prompt_params.get("model_name")
    if not model_name:
        return {
            "success": False,
            "response": "",
            "reasoning_content": "",
            "metrics": {},
            "error": "Missing 'model_name' in prompt params",
        }

    # Все параметры, кроме имени модели, уходят в generate (лишние отфильтрует
    # провайдер). model_name передаётся отдельным ключом для роутинга.
    generate_params = {k: v for k, v in prompt_params.items() if k != "model_name"}

    model = ModelService()
    result = model.generate(messages=messages, model_name=model_name, **generate_params)

    if not result.get("success"):
        return result

    metrics = result.get("metrics", {})
    timings = metrics.get("timings", {})
    usage = metrics.get("usage", {})
    predicted_ms = timings.get("predicted_ms")
    resp_time = predicted_ms / 1000 if predicted_ms is not None else None

    llm_metric_id = save_llm_metrics(
        orchestrator_step_id=step_id,
        prompt_id=prompt_id,
        host=socket.gethostname(),
        model=metrics.get("model", "unknown"),
        param=generate_params,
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
        usage_extra=metrics.get("usage_extra"),
    )

    save_llm_artifacts(
        llm_metric_id=llm_metric_id,
        orchestrator_step_id=step_id,
        messages=messages,
        raw_response=result.get("raw_response", ""),
        final_params=generate_params,
    )

    try:
        set_step_llm_metric_id(step_id, llm_metric_id)
    except Exception as exc:
        logger.warning("Failed to link llm_metric_id to step: %s", exc)

    reasoning_text = result.get("reasoning_content")
    if reasoning_text and reasoning_text.strip():
        try:
            save_reasoning(
                orchestrator_step_id=step_id,
                content=reasoning_text.strip(),
                content_type="messages",
            )
        except Exception as exc:
            logger.warning("Failed to save reasoning: %s", exc)

    result["llm_metric_id"] = llm_metric_id
    return result
