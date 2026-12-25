"""
main-srv/src/model_service/providers/local_llama.py

Provider for the local llama-server (OpenAI-compatible /v1/chat/completions).

Features:
- HTTP calls with a configurable timeout and retry/backoff.
- Extracts content and reasoning_content from Qwen3.5 responses.
- Stores the logical model name instead of the server-side file path.
- Retries once when the model returns empty content.
- Collects usage and timing metrics for metrics.llm_metrics.
"""

__version__ = "0.1.0"
__description__ = "Local llama-server provider via HTTP API"

import json
import logging
import time
from pathlib import Path
from typing import Dict, Any, List, Optional
import httpx

from .base import LLMProvider

# Логгер для модуля
logger = logging.getLogger(__name__)

# Допустимые значения finish_reason для ENUM public.llm_finish_reason.
# Любое другое значение провайдер нормализует в None, чтобы INSERT в метрики не падал.
ALLOWED_FINISH_REASONS = {
    "stop",
    "length",
    "tool_calls",
    "content_filter",
    "function_call",
    "insufficient_system_resource",
}

# Параметры llama-server (OpenAI-совместимый API), которые разрешено
# прокидывать из промпта как дополнительные. Остальные игнорируются, чтобы
# избыточные параметры из промпта не роняли сервер.
SUPPORTED_EXTRA_PARAMS = {
    "chat_template_kwargs",  # например {"enable_thinking": true} для Qwen3.5
    "reasoning_budget_tokens",  # лимит токенов reasoning (-1 = без лимита, см. llama-server)
    "reasoning_budget_message",  # сообщение, вставляемое при исчерпании бюджета reasoning
    "seed",
    "ignore_eos",
    "repeat_last_n",
    "typical_p",
    "tfs_z",
    "mirostat",
    "mirostat_eta",
    "mirostat_tau",
    "xtc_probability",
    "xtc_threshold",
    "dry_multiplier",
    "dry_base",
    "dry_allowed_length",
    "dry_penalty_last_n",
}


class LocalLlamaProvider(LLMProvider):
    """
    Провайдер для llama-server с поддержкой:
    - повторных попыток при сетевых ошибках (retry/backoff из конфига)
    - извлечения reasoning_content как отдельного поля
    - одной повторной генерации при пустом ответе
    - сбора метрик (timings, usage)
    - сохранения логического имени модели вместо серверного пути
    """
    
    def __init__(self, config: Dict[str, Any]):
        """Сохраняет конфигурацию и создаёт HTTP-клиент с таймаутами."""
        self.config = config
        self.base_url = config["base_url"]
        self.timeout = config["timeout"]
        self.retry_config = config.get("retry", {})
        self.models_config = config.get("models", {})
        
        self.client = httpx.Client(
            timeout=httpx.Timeout(
                connect=10.0,
                read=self.timeout,
                write=30.0,
                pool=60.0
            ),
            headers={"Content-Type": "application/json"}
        )
        
        logger.info("LocalLlamaProvider initialized: %s", self.base_url)
    
    def _call_server(self, payload: Dict[str, Any], model_name: str) -> Dict[str, Any]:
        """
        HTTP-вызов к llama-server с повторными попытками.
        """
        max_attempts = self.retry_config.get("max_attempts", 3)
        backoff_base = self.retry_config.get("backoff_seconds", 1.0)
        last_error: Optional[str] = None
        
        for attempt in range(1, max_attempts + 1):
            try:
                response = self.client.post(
                    url=self.base_url,
                    json=payload,
                    timeout=self.timeout
                )
                response.raise_for_status()
                return {"success": True, "data": response.json(), "error": ""}
                
            except httpx.TimeoutException as e:
                last_error = f"Timeout: {e}"
                logger.warning("Attempt %d/%d: %s", attempt, max_attempts, last_error)
                
            except httpx.HTTPStatusError as e:
                if e.response.status_code >= 500:
                    last_error = f"Server {e.response.status_code}: {e}"
                    logger.warning("Attempt %d/%d: %s", attempt, max_attempts, last_error)
                else:
                    return {
                        "success": False,
                        "data": None,
                        "error": f"HTTP {e.response.status_code}: {e.response.text}"
                    }
                    
            except httpx.RequestError as e:
                last_error = f"Network: {e}"
                logger.warning("Attempt %d/%d: %s", attempt, max_attempts, last_error)
                
            except Exception as e:
                last_error = f"Unexpected: {type(e).__name__}: {e}"
                logger.error("Critical error: %s", last_error, exc_info=True)
                break
            
            if attempt < max_attempts:
                time.sleep(backoff_base * (2 ** (attempt - 1)))
        
        return {"success": False, "data": None, "error": last_error or "Unknown error"}
    
    def _parse_response(self, raw_data: Dict[str, Any], model_name: str) -> Dict[str, Any]:
        """
        Парсит ответ llama-server и извлекает content + reasoning_content.
        """
        try:
            choice = raw_data["choices"][0]
            message = choice["message"]
            content = message.get("content", "")
            reasoning = message.get("reasoning_content", "")  # ← отдельное поле!

            # finish_reason нормализуем к значениям ENUM public.llm_finish_reason.
            raw_finish_reason = choice.get("finish_reason")
            finish_reason = raw_finish_reason if raw_finish_reason in ALLOWED_FINISH_REASONS else None

            usage = raw_data.get("usage", {})
            timings = raw_data.get("timings", {})
            model_info = self.models_config.get(model_name, {})

            # llama-server возвращает в поле model полный путь к файлу модели.
            # В метрики пишем фактическое имя файла (basename), чтобы в
            # metrics.llm_metrics попадала реально обслуживаемая модель, а не
            # логическое имя из промпта. Если сервер имя не вернул — откатываемся
            # на логическое model_name, переданное клиентом.
            server_model_raw = raw_data.get("model") or ""
            server_model_name = Path(server_model_raw).name if server_model_raw else ""
            metric_model_name = server_model_name or model_name

            return {
                "success": True,
                "response": content,
                "reasoning_content": reasoning,
                # Полный сырой ответ llama-server (как есть, JSON-строкой)
                # для metrics.llm_artifacts.raw_response.
                "raw_response": json.dumps(raw_data, ensure_ascii=False),
                "metrics": {
                    "usage": {
                        "prompt_tokens": usage.get("prompt_tokens", 0),
                        "completion_tokens": usage.get("completion_tokens", 0),
                        "total_tokens": usage.get("total_tokens", 0)
                    },
                    "timings": {
                        "cache_n": timings.get("cache_n", 0),
                        "prompt_ms": timings.get("prompt_ms", 0.0),
                        "prompt_per_token_ms": timings.get("prompt_per_token_ms", 0.0),
                        "prompt_per_second": timings.get("prompt_per_second", 0.0),
                        "predicted_per_second": timings.get("predicted_per_second", 0.0),
                        "predicted_ms": timings.get("predicted_ms", 0.0)
                    },
                    "model": metric_model_name,
                    "id": raw_data.get("id", ""),
                    # Идентификатор запроса от сервера (единообразно с внешними API)
                    "external_request_id": raw_data.get("id", ""),
                    "finish_reason": finish_reason,
                    # Доп. данные, которые отдал сервер, но для которых нет отдельных колонок
                    "usage_extra": {"timings": timings} if timings else None,
                    "host_nctx": model_info.get("n_ctx", 262144)
                },
                "error": ""
            }
        except (KeyError, IndexError, TypeError) as e:
            return {
                "success": False,
                "response": "",
                "reasoning_content": "",
                "metrics": {},
                "error": f"Parse error: {type(e).__name__}: {e}"
            }
    
    def generate(
        self,
        messages: List[Dict[str, str]],
        model_name: str = "",
        temperature: float = 0.7,
        top_p: float = 0.8,
        top_k: int = 20,
        min_p: float = 0.0,
        max_tokens: int = 131072,
        presence_penalty: float = 0.0,
        repetition_penalty: float = 1.0,
        frequency_penalty: float = 0.0,
        stop: Optional[List[str]] = None,
        **extra_params
    ) -> Dict[str, Any]:
        """
        Генерация через llama-server.
        """
        # Валидация: обязателен только список сообщений
        if not messages:
            return {
                "success": False, "response": "", "reasoning_content": "",
                "metrics": {}, "error": "Invalid input parameters: messages is empty"
            }
        
        # Формирование payload: только поля, которые понимает llama-server.
        # Избыточные параметры из промпта не попадают в запрос, поэтому
        # сервер не падает на них.
        payload = {
            "model": model_name,
            "messages": messages,
            "stream": False,
            "temperature": temperature,
            "top_p": top_p,
            "top_k": top_k,
            "min_p": min_p,
            "max_tokens": max_tokens,
            "presence_penalty": presence_penalty,
            "repetition_penalty": repetition_penalty,
            "frequency_penalty": frequency_penalty,
        }
        if stop:
            payload["stop"] = stop

        # Дополнительные параметры (например chat_template_kwargs) прокидываем
        # только из whitelist, чтобы незнакомые ключи не уезжали в сервер.
        for key, value in extra_params.items():
            if key in SUPPORTED_EXTRA_PARAMS:
                payload[key] = value
            else:
                logger.debug("Ignoring unsupported extra parameter: %s", key)
        
        # Вызов сервера
        raw = self._call_server(payload, model_name)
        if not raw["success"]:
            return {
                "success": False, "response": "", "reasoning_content": "",
                "metrics": {}, "error": raw["error"]
            }
        
        result = self._parse_response(raw["data"], model_name)
    
        # Проверка на пустой ответ + одна попытка регенерации
        if not result.get("response", " ").strip():
            # ИЗМЕНЕНО: Это восстанавливаемая ошибка, понижаем уровень лога
            logger.warning(
                "Empty response from model %s on first attempt, retrying... "
                "(Possible server-side cache invalidation or transient glitch)",
                model_name
            )
            retry_raw = self._call_server(payload, model_name)
            if retry_raw["success"]:
                retry = self._parse_response(retry_raw["data"], model_name)
                if retry.get("response", " ").strip():
                    logger.debug("Retry succeeded for model %s", model_name)
                    return retry
            # Если retry не помог — только тогда ошибка
            return {
                "success": False,
                "response": " ",
                "reasoning_content": result.get("reasoning_content", " "),
                "metrics": result.get("metrics", {}),
                "error": "Empty response after retry"
            }
        
        return result
    
    def is_available(self) -> bool:
        """Проверка доступности llama-server через health-check."""
        try:
            response = self.client.get(
                self.base_url.replace("/chat/completions", "/models"),
                timeout=5.0
            )
            return response.status_code == 200
        except Exception:
            return False
    
    def get_model_info(self, model_name: str) -> Dict[str, Any]:
        """Возвращает информацию о модели из конфига."""
        return self.models_config.get(model_name, {
            "n_ctx": 262144,
            "supports_reasoning": True,
            "max_tokens": 131072
        })
    
    def close(self) -> None:
        """Закрытие HTTP-соединений."""
        if hasattr(self, "client"):
            self.client.close()