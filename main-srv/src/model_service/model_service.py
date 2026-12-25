"""
main-srv/src/model_service/model_service.py

Single entry point for LLM generation with provider routing.

Architecture:
- Singleton: one router instance per application.
- Routing rules are loaded from configs/model_routing.yaml (fnmatch patterns).
- Providers are created lazily and cached per provider name.
- All providers return the same unified response format.
- The calling code (response_composer) does not know which provider is used.

Usage example:
    model = ModelService()
    result = model.generate(
        messages=[...],
        model_name="Qwen3.5-9B-Q4_K_M.gguf",  # routing key
        temperature=0.7,
        top_p=0.8,
        top_k=20,
        min_p=0.0,
        max_tokens=131072,
        presence_penalty=1.5,
        repetition_penalty=1.0,
        stop=["<|im_end|>"],
    )
"""

__version__ = "0.1.0"
__description__ = "Model router: unified interface for multiple LLM providers"

import logging
import fnmatch
import yaml
from pathlib import Path
from typing import Dict, Any, List, Optional
from threading import Lock

from .providers.base import LLMProvider
from .providers.local_llama import LocalLlamaProvider
from .providers.external_dashscope import DashScopeProvider

# Логгер для модуля
logger = logging.getLogger(__name__)


class ModelService:
    """
    Singleton-роутер для LLM-провайдеров.
    
    Логика выбора провайдера:
    1. Получает model_name из вызова generate()
    2. Сопоставляет с правилами из routing.rules (по порядку priority)
    3. Возвращает экземпляр соответствующего провайдера
    4. Делегирует вызов generate() провайдеру
    """
    
    _instance: Optional["ModelService"] = None
    _init_lock: Lock = Lock()
    
    def __new__(cls, config_path: Optional[str] = None) -> "ModelService":
        """Возвращает единственный экземпляр роутера (Singleton)."""
        with cls._init_lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
        return cls._instance
    
    def __init__(self, config_path: Optional[str] = None):
        """Загружает правила роутинга и конфигурацию провайдеров."""
        if getattr(self, "_initialized", False):
            return
        self._initialized = True
        
        # Загрузка конфигурации
        self.config = self._load_config(config_path)
        self.routing_rules = self.config.get("routing", {}).get("rules", [])
        self.providers_config = self.config.get("providers", {})
        
        # Кэш провайдеров (ленивая инициализация)
        self._providers: Dict[str, LLMProvider] = {}
        self._providers_lock: Lock = Lock()
        
        logger.info("ModelService router initialized with %d routing rules", len(self.routing_rules))
    
    def _load_config(self, config_path: Optional[str]) -> Dict[str, Any]:
        """Загрузка конфигурации из YAML."""
        if config_path is None:
            # Конфиг лежит в main-srv/configs/ (согласно архитектуре)
            config_file = Path(__file__).parent.parent.parent / "configs" / "model_routing.yaml"
        else:
            config_file = Path(config_path)
        
        with config_file.open("r", encoding="utf-8") as f:
            return yaml.safe_load(f)
    
    def _resolve_provider_name(self, model_name: str) -> Optional[str]:
        """
        Сопоставляет имя модели с провайдером по правилам роутинга.
        
        Правила применяются по порядку priority (убывание).
        Используется fnmatch для pattern matching (*.gguf, qwen-* и т.д.)
        
        Returns:
            str | None: имя провайдера из конфига или None
        """
        # Сортируем правила по priority (убывание)
        sorted_rules = sorted(
            [r for r in self.routing_rules if r.get("enabled", True)],
            key=lambda x: x.get("priority", 0),
            reverse=True
        )
        
        for rule in sorted_rules:
            pattern = rule.get("pattern", "*")
            if fnmatch.fnmatch(model_name, pattern):
                provider_name = rule.get("provider")
                # Проверяем, включен ли провайдер в конфиге
                if self.providers_config.get(provider_name, {}).get("enabled", False):
                    logger.debug("Model '%s' routed to provider '%s' (pattern: %s)", 
                               model_name, provider_name, pattern)
                    return provider_name
        
        logger.warning("No matching routing rule for model '%s'", model_name)
        return None
    
    def _get_provider(self, provider_name: str, model_name: str) -> Optional[LLMProvider]:
        """
        Возвращает или создаёт экземпляр провайдера (ленивая инициализация).
        """
        with self._providers_lock:
            if provider_name in self._providers:
                return self._providers[provider_name]
            
            provider_config = self.providers_config.get(provider_name)
            if not provider_config:
                logger.error("Provider '%s' not found in config", provider_name)
                return None
            
            provider_type = provider_config.get("type")
            
            if provider_type == "llama_server":
                provider = LocalLlamaProvider(provider_config)
            elif provider_type == "openai_compatible":
                provider = DashScopeProvider(provider_config)
            else:
                logger.error("Unknown provider type: %s", provider_type)
                return None
            
            self._providers[provider_name] = provider
            logger.info("Provider '%s' initialized for model '%s'", provider_name, model_name)
            return provider
    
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
        Генерация ответа через соответствующий провайдер.

        Все sampling-параметры имеют значения по умолчанию, поэтому вызов
        не падает, если в промпте (orchestrator.prompts.params) каких-то
        параметров не хватает или, наоборот, есть лишние — лишние уходят в
        **extra_params и фильтруются внутри провайдера.

        model_name определяет, какой провайдер будет использован (роутинг).

        Returns:
            dict: Унифицированный формат ответа (см. LLMProvider.generate)
        """
        # 1. Определяем провайдера по имени модели
        provider_name = self._resolve_provider_name(model_name)
        if not provider_name:
            return {
                "success": False,
                "response": "",
                "reasoning_content": "",
                "metrics": {},
                "error": f"No provider found for model '{model_name}'"
            }
        
        # 2. Получаем экземпляр провайдера
        provider = self._get_provider(provider_name, model_name)
        if not provider:
            return {
                "success": False,
                "response": "",
                "reasoning_content": "",
                "metrics": {},
                "error": f"Failed to initialize provider '{provider_name}'"
            }
        
        # 3. Делегируем вызов провайдеру
        result = provider.generate(
            messages=messages,
            model_name=model_name,
            temperature=temperature,
            top_p=top_p,
            top_k=top_k,
            min_p=min_p,
            max_tokens=max_tokens,
            presence_penalty=presence_penalty,
            repetition_penalty=repetition_penalty,
            frequency_penalty=frequency_penalty,
            stop=stop,
            **extra_params
        )

        # 4. Добавляем в результат служебные поля маршрутизации, чтобы вышестоящий
        #    код (response_composer) записал их в metrics.llm_metrics:
        #    - provider_name — имя провайдера (local_llama, dashscope, deepseek, grok...);
        #    - source — источник запроса из конфига (local-api | external-api).
        provider_config = self.providers_config.get(provider_name, {})
        result["provider_name"] = provider_name
        result["source"] = provider_config.get("source", "local-api")

        return result
    
    def is_available(self, model_name: Optional[str] = None) -> bool:
        """Проверка доступности провайдера для модели."""
        if model_name:
            provider_name = self._resolve_provider_name(model_name)
            if provider_name:
                provider = self._get_provider(provider_name, model_name)
                return provider.is_available() if provider else False  # ← Проверка на None
            return False
        
        # Проверка всех провайдеров
        for name, cfg in self.providers_config.items():
            if cfg.get("enabled", False):
                provider = self._get_provider(name, "")
                if provider and provider.is_available():  # ← Проверка на None
                    return True
        return False
    
    def get_model_info(self, model_name: str) -> Dict[str, Any]:
        """Возвращает информацию о модели через соответствующего провайдера."""
        provider_name = self._resolve_provider_name(model_name)
        if provider_name:
            provider = self._get_provider(provider_name, model_name)
            if provider:
                return provider.get_model_info(model_name)
        return {}
    
    def close(self):
        """Корректное закрытие всех провайдеров."""
        with self._providers_lock:
            for provider in self._providers.values():
                provider.close()
            self._providers.clear()
        logger.debug("All providers closed")
    
    def __enter__(self):
        """Поддержка контекстного менеджера: with ModelService() as model."""
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """Закрывает провайдеры при выходе из контекстного менеджера."""
        self.close()
        return False