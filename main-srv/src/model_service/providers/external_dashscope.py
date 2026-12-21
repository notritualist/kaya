"""
main-srv/src/model_service/providers/external_dashscope.py

DashScope (Alibaba Cloud) provider stub with an OpenAI-compatible interface.

Current state:
- Implements the LLMProvider contract.
- Returns a canned response; real API calls are not implemented yet.
- Disabled in configs/model_routing.yaml by default.
"""

__version__ = "0.1.0"
__description__ = "DashScope provider stub (OpenAI-compatible API)"

import logging
import os
from pathlib import Path
from typing import Dict, Any, List, Optional
import httpx

from .base import LLMProvider

# Логгер для модуля
logger = logging.getLogger(__name__)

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
    Сейчас это заглушка: реальные HTTP-запросы не выполняются.
    """
    
    def __init__(self, config: Dict[str, Any]):
        """Сохраняет конфигурацию и создаёт HTTP-клиент с API-ключом."""
        self.config = config
        self.base_url = config["base_url"]
        self.timeout = config["timeout"]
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
        Генерация через DashScope API.
        Возвращает тот же формат, что и LocalLlamaProvider.
        """
        # TODO: Реализация вызова DashScope API
        # Пока возвращаем заглушку для тестирования роутинга
        
        logger.debug("DashScopeProvider.generate called with model=%s", model_name)
        
        return {
            "success": True,
            "response": f"[DashScope stub] Ответ для модели {model_name}",
            "reasoning_content": "[stub reasoning]",
            "metrics": {
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                "timings": {},
                "model": model_name,
                "id": "stub-id",
                "host_nctx": 262144
            },
            "error": ""
        }
    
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
