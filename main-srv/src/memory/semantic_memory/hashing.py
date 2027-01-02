"""
main-srv/src/memory/semantic_memory/hashing.py

Hashing and normalization safety guard for semantic memory.

Responsibilities:
- Compute a stable content hash (first-level dedup key) for candidate content.
- Validate that a normalized text preserves numbers, proper names and the
  polarity of negations compared to the original (hard safety guard).

The module is pure (no database access) so it can be unit-tested directly.
"""

__version__ = "0.1.0"
__description__ = "Content hashing and normalization guard for semantic memory"

import re
import hashlib
from typing import Tuple

# =============================================================================
# Константы
# =============================================================================

# Слова-отрицания, полярность которых обязана сохраняться при нормализации.
# Если их количество изменилось — результат нормализации отбрасывается.
NEGATION_WORDS = ("не", "ни", "нет", "нельзя")

# Регулярное выражение для слов-отрицаний (по границам слов, без регистра).
_NEGATION_RE = re.compile(r"\b(?:" + "|".join(NEGATION_WORDS) + r")\b", re.IGNORECASE)

# Имена собственные: слово, начинающееся с заглавной буквы (кириллица/латиница).
_CAP_WORD_RE = re.compile(r"[А-ЯЁA-Z][а-яёa-z]+")

# Все числовые последовательности (числа, даты и т.п.).
_NUMBER_RE = re.compile(r"\d+")

# Знаки конца предложения: заглавное слово после них считаем началом
# предложения, а не именем собственным (снижает ложные срабатывания гарда).
_SENTENCE_END_CHARS = ".!?…"


def normalize_text_for_hash(text: str) -> str:
    """
    Приводит текст к виду для вычисления хеша.

    Убирает пробелы по краям и схлопывает повторяющиеся пробелы/переносы в
    один пробел. Регистр и пунктуация сохраняются: их изменение должно менять
    хеш (иначе нормализация, поменявшая пунктуацию, не создала бы версию).
    """
    return re.sub(r"\s+", " ", (text or "").strip())


def content_hash(content: str) -> str:
    """
    Считает SHA-256 хеш поля content (первый уровень дедупа).

    Хеш чувствителен к регистру и пунктуации, но не к лишним пробелам.
    """
    return hashlib.sha256(normalize_text_for_hash(content).encode("utf-8")).hexdigest()


def _extract_numbers(text: str) -> list[str]:
    """Возвращает все числовые последовательности текста как список строк."""
    return _NUMBER_RE.findall(text or "")


def _count_negations(text: str) -> int:
    """Считает число слов-отрицаний в тексте."""
    return len(_NEGATION_RE.findall(text or ""))


def _proper_name_tokens(text: str) -> list[str]:
    """
    Возвращает слова с заглавной буквы, стоящие НЕ в начале предложения.

    Такие слова считаются кандидатами в имена собственные. Слова в начале
    текста или после знака конца предложения пропускаются, чтобы обычная
    заглавная буква начала фразы не считалась именем.
    """
    tokens: list[str] = []
    for match in _CAP_WORD_RE.finditer(text or ""):
        prefix = (text or "")[: match.start()].rstrip()
        if not prefix or prefix[-1] in _SENTENCE_END_CHARS:
            continue
        tokens.append(match.group(0))
    return tokens


def validate_normalization(original: str, normalized: str) -> Tuple[bool, str]:
    """
    Проверяет, что нормализованный текст безопасен (не потерял смысл).

    Проверки (при любом расхождении результат отбрасывается, no-op):
    1. Числа: мультимножество числовых последовательностей до и после совпадает.
    2. Отрицания: количество слов-отрицаний не изменилось (полярность та же).
    3. Имена: каждое имя собственное из оригинала присутствует в результате.

    Args:
        original: исходный content кандидата.
        normalized: content после нормализации моделью.

    Returns:
        (True, "") если проверки пройдены; иначе (False, причина отказа).
    """
    if not normalized or not normalized.strip():
        return False, "empty normalized content"

    if sorted(_extract_numbers(original)) != sorted(_extract_numbers(normalized)):
        return False, "numbers changed"

    if _count_negations(original) != _count_negations(normalized):
        return False, "negation polarity changed"

    missing_names = set(_proper_name_tokens(original)) - set(_proper_name_tokens(normalized))
    if missing_names:
        return False, f"proper names changed: {sorted(missing_names)}"

    return True, ""
