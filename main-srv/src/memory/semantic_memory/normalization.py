"""
main-srv/src/memory/semantic_memory/normalization.py

Pure normalization decision logic for semantic memory candidates.

Responsibilities:
- Decide the action for a candidate after model normalization:
  no-op (hash unchanged), new version (hash changed) or rejected (guard failed).

The module is pure (no database access) and unit-testable directly.
"""

__version__ = "0.1.0"
__description__ = "Normalization decision logic for semantic memory candidates"

from typing import Any, Dict

from memory.semantic_memory.hashing import content_hash, validate_normalization

# =============================================================================
# Константы действий нормализации
# =============================================================================

# Хеш не изменился: лишь проставить normalized_at, новую версию не создавать.
ACTION_NOOP = "noop"

# Хеш изменился: создать новую версию строки, старую пометить is_current=false.
ACTION_NEW_VERSION = "new_version"

# Результат модели небезопасен/пуст: отбросить, оставить строку как есть.
ACTION_REJECTED = "rejected"


def plan_normalization(
    original_content: str,
    original_hash: str,
    normalized_content: str,
) -> Dict[str, Any]:
    """
    Определяет действие нормализации для одного кандидата.

    Логика:
    1. Пустой результат модели -> rejected.
    2. Гард сохранности (числа/имена/отрицания) не пройден -> rejected.
    3. Хеш нормализованного совпал с исходным -> noop (только normalized_at).
    4. Хеш изменился -> new_version (новая версия строки, старая is_current=false).

    Args:
        original_content: текущий content кандидата.
        original_hash: текущий content_hash кандидата.
        normalized_content: content, предложенный моделью.

    Returns:
        dict с ключами action, content, content_hash, reason.
    """
    if not normalized_content or not normalized_content.strip():
        return {
            "action": ACTION_REJECTED,
            "content": original_content,
            "content_hash": original_hash,
            "reason": "empty normalized content",
        }

    ok, reason = validate_normalization(original_content, normalized_content)
    if not ok:
        return {
            "action": ACTION_REJECTED,
            "content": original_content,
            "content_hash": original_hash,
            "reason": reason,
        }

    new_hash = content_hash(normalized_content)
    if new_hash == original_hash:
        return {
            "action": ACTION_NOOP,
            "content": original_content,
            "content_hash": original_hash,
            "reason": "hash unchanged",
        }

    return {
        "action": ACTION_NEW_VERSION,
        "content": normalized_content,
        "content_hash": new_hash,
        "reason": "content changed",
    }
