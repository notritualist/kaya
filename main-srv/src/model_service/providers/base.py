"""
main-srv/src/model_service/providers/base.py

Abstract base class for all LLM providers.

Defines the unified generate() contract, the availability check and the
model info lookup that every provider must implement.
"""

__version__ = "0.1.0"
__description__ = "Abstract base class for LLM providers"

from abc import ABC, abstractmethod
from typing import Dict, Any, List, Optional

class LLMProvider(ABC):
    """
    Базовый интерфейс провайдера LLM.
    
    Все провайдеры должны:
    - Принимать одинаковый набор параметров генерации
    - Возвращать унифицированный формат ответа
    - Самостоятельно обрабатывать ошибки и повторы
    """
    
    @abstractmethod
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
        Генерация ответа модели.

        Все sampling-параметры имеют значения по умолчанию, поэтому провайдер
        не падает, если в промпте каких-то параметров не хватает или есть
        лишние (лишние уходят в **extra_params и фильтруются провайдером).

        Args:
            messages: список сообщений в формате OpenAI
            model_name: имя модели (для внутреннего роутинга провайдера)
            temperature, top_p, top_k, min_p, max_tokens, presence_penalty,
                repetition_penalty, frequency_penalty, stop: параметры генерации
            **extra_params: дополнительные параметры (например, chat_template_kwargs)

        Returns:
            dict: Унифицированный формат ответа:
                {
                    "success": bool,
                    "response": str,              # чистый ответ (content)
                    "reasoning_content": str,     # рассуждение (отдельное поле), может быть пустым
                    "metrics": {
                        "usage": {...},           # prompt_tokens, completion_tokens, total_tokens
                        "timings": {...},         # prompt_ms, predicted_per_second, etc.
                        "model": str,             # фактически использованная модель
                        "id": str,                # ID запроса
                        "host_nctx": int          # n_ctx модели
                    },
                    "error": str                  # пусто при успехе
                }
        """
        pass
    
    @abstractmethod
    def is_available(self) -> bool:
        """
        Проверка доступности провайдера.
        
        Returns:
            bool: True если провайдер готов к работе
        """
        pass
    
    @abstractmethod
    def get_model_info(self, model_name: str) -> Dict[str, Any]:
        """
        Возвращает информацию о возможностях модели.
        
        Args:
            model_name: имя модели
            
        Returns:
            dict: {
                "n_ctx": int,
                "supports_reasoning": bool,
                "max_tokens": int,
                ...
            }
        """
        pass

    @abstractmethod
    def close(self) -> None:
        """
        Корректное закрытие ресурсов провайдера (HTTP-соединения, файлы и т.д.).
        """
        pass
