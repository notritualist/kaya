"""
main-srv/src/model_service/providers/external_dashscope.py

DashScope (Alibaba Cloud) provider via OpenAI-compatible Chat Completions API.

Features:
- Real HTTP calls with retry/backoff and a configurable timeout.
- Resolves the API key from the environment or the project root .env.
- Extracts content and reasoning_content from the response.
- Collects usage, external request id, finish_reason and extra usage fields
  for metrics.llm_metrics (source='external-api').
- Measures total request latency on the client side.
"""

__version__ = "0.1.0"
__description__ = "DashScope provider via OpenAI-compatible API"

import json
import logging
import os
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

# Корень проекта Kaya (external_dashscope.py -> .../kaya)
PROJECT_ROOT = Path(__file__).parents[4]
DOTENV_PATH = PROJECT_ROOT / ".env"


def _read_env_file_value(dotenv_path: Path, key: str) -> Optional[str]:
    """
    Читает значение переменной из .env-файла (формат KEY=VALUE).

    Простой ручной парсер без внешних зависимостей (по образцу db_manager):
    пропускает пустые строки и комментарии, поддерживает префикс `export`,
    убирает окружающие кавычки.

    Args:
        dotenv_path: путь к .env-файлу
        key: имя переменной
    Returns:
        str | None: значение переменной или None, если не найдено
    """
    if not dotenv_path.exists():
        return None
    try:
        for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, _, value = line.partition("=")
            name = name.strip()
            if name.startswith("export "):
                name = name[len("export "):].strip()
            if name == key:
                return value.strip().strip('"').strip("'")
    except Exception as e:
        logger.warning("Failed to read .env file %s: %s", dotenv_path, e)
    return None


def _resolve_api_key(env_name: str) -> Optional[str]:
    """
    Ищет API-ключ: сначала в окружении процесса, затем в корневом .env.

    Если ключ нигде не найден — возвращает None (провайдер не выполняет
    запросы, is_available() вернёт False), запуск при этом не падает.
    """
    api_key = os.environ.get(env_name)
    if api_key is None:
        api_key = _read_env_file_value(DOTENV_PATH, env_name)
    return api_key


class DashScopeProvider(LLMProvider):
    """
    Провайдер для DashScope (Alibaba Cloud) через OpenAI-compatible API.
    Выполняет реальные HTTP-запросы и собирает метрики для metrics.llm_metrics.
    """
    
    def __init__(self, config: Dict[str, Any]):
        """Сохраняет конфигурацию и создаёт HTTP-клиент с API-ключом."""
        self.config = config
        self.base_url = config["base_url"]
        self.timeout = config["timeout"]
        self.retry_config = config.get("retry", {})
        api_key_env = config.get("api_key_env", "DASHSCOPE_API_KEY")
        self.api_key = _resolve_api_key(api_key_env)
        
        if not self.api_key:
            logger.warning(
                "DashScope API key not found in env var %s or root .env", api_key_env
            )
        
        self.client = httpx.Client(
            timeout=httpx.Timeout(
                connect=10.0,
                read=self.timeout,
                write=30.0,
                pool=60.0
            ),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}" if self.api_key else ""
            }
        )
        
        logger.info("DashScopeProvider initialized: %s", self.base_url)
    
    def _call_server(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        HTTP-вызов к внешнему OpenAI-compatible API с повторными попытками.

        Возвращает словарь:
            {"success": True, "data": <json ответа>, "error": ""}
        или
            {"success": False, "data": None, "error": "<текст ошибки>"}
        """
        max_attempts = self.retry_config.get("max_attempts", 2)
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
                status_code = e.response.status_code
                # 5xx и 429 — временные ошибки, пробуем ещё раз; остальные 4xx — ошибка сразу.
                if status_code >= 500 or status_code == 429:
                    last_error = f"Server {status_code}: {e}"
                    logger.warning("Attempt %d/%d: %s", attempt, max_attempts, last_error)
                else:
                    return {
                        "success": False,
                        "data": None,
                        "error": f"HTTP {status_code}: {e.response.text}"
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
    
    def _parse_response(
        self,
        raw_data: Dict[str, Any],
        model_name: str,
        full_time: float
    ) -> Dict[str, Any]:
        """
        Разбирает ответ OpenAI-compatible API и собирает метрики для metrics.llm_metrics.

        Args:
            raw_data: JSON-ответ внешнего API
            model_name: логическое имя модели (запасное, если API не вернул model)
            full_time: полное время HTTP-запроса в секундах (замер на клиенте)
        """
        try:
            choice = raw_data["choices"][0]
            message = choice["message"]

            content = message.get("content") or ""
            reasoning = message.get("reasoning_content") or ""

            usage = raw_data.get("usage") or {}
            prompt_tokens = usage.get("prompt_tokens", 0) or 0
            completion_tokens = usage.get("completion_tokens", 0) or 0
            total_tokens = usage.get("total_tokens", 0) or 0

            # Дополнительные поля usage, которых нет у локального провайдера:
            # cached_tokens, reasoning_tokens и т.п. Складываем их в JSONB usage_extra.
            usage_extra: Dict[str, Any] = {}
            if usage.get("prompt_tokens_details"):
                usage_extra["prompt_tokens_details"] = usage["prompt_tokens_details"]
            if usage.get("completion_tokens_details"):
                usage_extra["completion_tokens_details"] = usage["completion_tokens_details"]
            if raw_data.get("system_fingerprint"):
                usage_extra["system_fingerprint"] = raw_data["system_fingerprint"]

            # Токены промпта, обслуженные из кэша внешнего API (если API их вернул).
            cached_tokens = 0
            prompt_details = usage.get("prompt_tokens_details") or {}
            if isinstance(prompt_details, dict):
                cached_tokens = prompt_details.get("cached_tokens", 0) or 0

            # finish_reason нормализуем к значениям ENUM public.llm_finish_reason.
            raw_finish_reason = choice.get("finish_reason")
            finish_reason = raw_finish_reason if raw_finish_reason in ALLOWED_FINISH_REASONS else None

            # Внешний API не отдаёт скорость декодирования и тайминги промпта,
            # поэтому соответствующие поля остаются None (NULL в БД), а не
            # выдумываются. Точно известное время — полное время запроса.
            return {
                "success": True,
                "response": content,
                "reasoning_content": reasoning,
                # Полный сырой ответ API (как есть, JSON-строкой)
                # для metrics.llm_artifacts.raw_response.
                "raw_response": json.dumps(raw_data, ensure_ascii=False),
                "metrics": {
                    "usage": {
                        "prompt_tokens": prompt_tokens,
                        "completion_tokens": completion_tokens,
                        "total_tokens": total_tokens
                    },
                    "timings": {
                        "cache_n": cached_tokens,
                        "prompt_ms": None,
                        "prompt_per_token_ms": None,
                        "prompt_per_second": None,
                        "predicted_per_second": None,
                        "predicted_ms": full_time * 1000.0,
                        "net_latency": None,
                        "full_time": full_time
                    },
                    "model": raw_data.get("model") or model_name,
                    "id": raw_data.get("id", ""),
                    "external_request_id": raw_data.get("id", ""),
                    "finish_reason": finish_reason,
                    "usage_extra": usage_extra or None,
                    "host_nctx": self.get_model_info(model_name).get("n_ctx", 0)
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
        Генерация через внешний DashScope API (OpenAI-compatible).
        Возвращает тот же формат, что и LocalLlamaProvider.
        """
        if not messages:
            return {
                "success": False, "response": "", "reasoning_content": "",
                "metrics": {}, "error": "Invalid input parameters: messages is empty"
            }

        if not self.api_key:
            return {
                "success": False, "response": "", "reasoning_content": "",
                "metrics": {}, "error": "DashScope API key is not configured"
            }

        # Payload собираем только из полей, которые понимает OpenAI-compatible API DashScope.
        # top_k / min_p / repetition_penalty не отправляем — их может не быть в API.
        payload: Dict[str, Any] = {
            "model": model_name,
            "messages": messages,
            "stream": False,
            "temperature": temperature,
            "top_p": top_p,
            "max_tokens": max_tokens,
            "presence_penalty": presence_penalty,
            "frequency_penalty": frequency_penalty
        }
        if stop:
            payload["stop"] = stop

        # Для reasoning-моделей Qwen можно управлять режимом размышлений.
        # enable_thinking может прийти напрямую или в llama-стиле через
        # chat_template_kwargs (единый вид params для local-api и external-api).
        enable_thinking = extra_params.get("enable_thinking")
        if enable_thinking is None:
            chat_template_kwargs = extra_params.get("chat_template_kwargs") or {}
            if isinstance(chat_template_kwargs, dict):
                enable_thinking = chat_template_kwargs.get("enable_thinking")
        if enable_thinking is not None:
            payload["enable_thinking"] = enable_thinking

        logger.debug("DashScopeProvider.generate: model=%s messages=%d", model_name, len(messages))

        start_time = time.monotonic()
        raw = self._call_server(payload)
        full_time = time.monotonic() - start_time

        if not raw["success"]:
            return {
                "success": False, "response": "", "reasoning_content": "",
                "metrics": {}, "error": raw["error"]
            }

        return self._parse_response(raw["data"], model_name, full_time)

    def is_available(self) -> bool:
        """Проверка доступности через тестовый запрос."""
        if not self.api_key:
            return False
        try:
            response = self.client.get(
                self.base_url.replace("/chat/completions", "/models"),
                timeout=5.0
            )
            return response.status_code == 200
        except Exception:
            return False
    
    def get_model_info(self, model_name: str) -> Dict[str, Any]:
        """Информация о модели из конфига."""
        models = self.config.get("models", {})
        return models.get(model_name, {
            "n_ctx": 262144,
            "supports_reasoning": True,
            "max_tokens": 131072
        })
    
    def close(self) -> None:
        """Закрывает HTTP-соединения провайдера."""
        if hasattr(self, "client"):
            self.client.close()
