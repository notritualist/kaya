"""
main-srv/src/memory/semantic_memory/extraction.py

Pure logic of the semantic memory extraction worker.

Responsibilities:
- Parse the model JSON answer into flat items.
- Validate the quote as a verbatim substring of a source message.
- Apply source/validity/confidence rules and the anti-echo guard.
- Enforce the content length limit.
- Build the context header and the dialogue chunk text.
- Select messages that fit the per-run token ceiling.

The module is pure (no database access) and unit-testable directly.
"""

__version__ = "0.1.0"
__description__ = "Extraction rules and helpers for semantic memory candidates"

import re
import json
from typing import Any, Callable, Dict, List, Optional, Tuple

from memory.semantic_memory.hashing import content_hash

# =============================================================================
# Константы
# =============================================================================

# Классы знания (значения ENUM public.memory_knowledge_class). Класс каждого
# типа берётся из справочника semantic_memory.node_types.knowledge_class,
# поэтому новых типов в справочнике код не отвергает.
KNOWLEDGE_CLASS_USER = "user"
KNOWLEDGE_CLASS_AGENT = "agent"
KNOWLEDGE_CLASS_WORLD = "world"

# Типы субъекта утверждения (значения ENUM public.memory_subject_kind).
# Модель возвращает тип из закрытого списка, а не свободный текст; код валидирует.
SUBJECT_KIND_USER = "user"
SUBJECT_KIND_AGENT = "agent"
SUBJECT_KIND_THIRD_PARTY = "third_party"
SUBJECT_KIND_NONE = "none"
SUBJECT_KINDS = (
    SUBJECT_KIND_USER,
    SUBJECT_KIND_AGENT,
    SUBJECT_KIND_THIRD_PARTY,
    SUBJECT_KIND_NONE,
)

# Класс знания, предписанный типу субъекта (ставится кодом, не моделью):
# о пользователе — user, об агенте и его системе — agent, остальное — world.
SUBJECT_KIND_TO_KNOWLEDGE_CLASS = {
    SUBJECT_KIND_USER: KNOWLEDGE_CLASS_USER,
    SUBJECT_KIND_AGENT: KNOWLEDGE_CLASS_AGENT,
    SUBJECT_KIND_THIRD_PARTY: KNOWLEDGE_CLASS_WORLD,
    SUBJECT_KIND_NONE: KNOWLEDGE_CLASS_WORLD,
}

# Уровни достоверности (numeric confidence).
CONFIDENCE_HIGH = 0.9
CONFIDENCE_MEDIUM = 0.6
CONFIDENCE_LOW = 0.3

# Сколько известных субъектов включается в заголовок контекста чанка.
# Не пользовательская настройка — модульная константа.
CONTEXT_SUBJECTS_LIMIT = 10

# Максимум попыток извлечения одного сообщения перед отказом (status=refused).
MAX_EXTRACTION_ATTEMPTS = 3

# actor_type сообщения ассистента в dialogues.row_messages.
ASSISTANT_ACTOR_TYPE = "system"

# Служебная регулярка: схлопывание пробелов для сравнения цитаты.
_WS_RE = re.compile(r"\s+")


def _normalize_ws(text: str) -> str:
    """Схлопывает пробельные символы в один пробел и обрезает края."""
    return _WS_RE.sub(" ", (text or "").strip())


def parse_model_items(response_text: str) -> List[Dict[str, Any]]:
    """
    Разбирает JSON-ответ модели в список плоских пунктов.

    Поддерживает снятие markdown-ограждения ```json ... ``` и извлечение
    первой фигуры {...} из ответа. Возвращает только словари. При любой
    ошибке разбора возвращает пустой список (пункты не создаются).
    """
    if not response_text:
        return []

    text = response_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()

    data: Any
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return []
        try:
            data = json.loads(text[start : end + 1])
        except (ValueError, TypeError):
            return []

    if isinstance(data, dict):
        items = data.get("items")
        if isinstance(items, list):
            return [it for it in items if isinstance(it, dict)]
        return []
    if isinstance(data, list):
        return [it for it in data if isinstance(it, dict)]
    return []


def find_source_message(quote: str, messages: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Находит сообщение, в тексте которого цитата встречается дословно.

    Сравнение идёт по тексту без учёта лишних пробелов/переносов. Если цитата
    нашлась в нескольких сообщениях, предпочтение отдаётся сообщению
    пользователя (не system), чтобы анти-эхо не путал эхо ассистента с репликой.
    """
    nq = _normalize_ws(quote)
    if not nq:
        return None
    matches = [m for m in messages if nq in _normalize_ws(m.get("row_text") or "")]
    if not matches:
        return None
    for m in matches:
        if str(m.get("actor_type") or "") != ASSISTANT_ACTOR_TYPE:
            return m
    return matches[0]


def validate_quote(quote: str, messages: List[Dict[str, Any]]) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Проверяет цитату как подстроку какого-либо сообщения чанка."""
    source = find_source_message(quote, messages)
    return source, source is not None

def apply_source_rules(
    knowledge_class: str,
    is_direct: bool,
    source_actor_type: str,
) -> Optional[Tuple[str, str, float]]:
    """
    Ставит validity и confidence правилом по источнику и классу знания (Часть 6.2).

    Класс знания типа берётся из справочника semantic_memory.node_types
    (колонка knowledge_class), поэтому правила оперируют только классом
    (user/agent/world) и не содержат хардкода имён типов: новый тип в
    справочнике с указанным классом обрабатывается как положено.

    Args:
        knowledge_class: класс знания типа ('user' / 'agent' / 'world').
        is_direct: признак прямого утверждения.
        source_actor_type: actor_type сообщения-источника из БД.

    Returns:
        (knowledge_class, validity, confidence) или None — пункт отбрасывается
        (анти-эхо самоописания ассистента или недопустимое сочетание).
    """
    is_assistant = (source_actor_type == ASSISTANT_ACTOR_TYPE)

    if is_assistant:
        # Анти-эхо: самоописание ассистента не извлекается как факт об агенте.
        if knowledge_class == KNOWLEDGE_CLASS_AGENT:
            return None
        # Ассистент утверждает факт о мире — гипотеза с низкой достоверностью.
        if knowledge_class == KNOWLEDGE_CLASS_WORLD:
            return (KNOWLEDGE_CLASS_WORLD, "hypothesis", CONFIDENCE_LOW)
        # Высказывания ассистента о пользователе не извлекаем (нет правила 6.2).
        return None

    # Источник — пользователь.
    if knowledge_class == KNOWLEDGE_CLASS_AGENT:
        # Соглашение пользователя об агенте (имя, правило, ограничение).
        return (KNOWLEDGE_CLASS_AGENT, "fact", CONFIDENCE_HIGH)
    if knowledge_class == KNOWLEDGE_CLASS_WORLD:
        # Пользователь утверждает факт о мире — «со слов пользователя».
        return (KNOWLEDGE_CLASS_WORLD, "fact", CONFIDENCE_MEDIUM)
    if knowledge_class == KNOWLEDGE_CLASS_USER:
        if is_direct:
            return (KNOWLEDGE_CLASS_USER, "fact", CONFIDENCE_HIGH)
        return (KNOWLEDGE_CLASS_USER, "hypothesis", CONFIDENCE_MEDIUM)
    return None


def render_type_placeholders(text: str, node_types: List[Dict[str, Any]]) -> str:
    """
    Подставляет в текст промпта список типов из динамического справочника.

    Плейсхолдеры:
        {{type_list}} — имена типов через запятую (name);
        {{types}}     — строки «- name — description» (по строке на тип).

    Args:
        text: текст промпта с плейсхолдерами.
        node_types: строки справочника node_types (name, description, ...).

    Returns:
        Текст промпта с подставленными типами.
    """
    names: List[str] = []
    lines: List[str] = []
    for node_type in node_types:
        name = str(node_type.get("name") or "").strip()
        if not name:
            continue
        names.append(name)
        description = str(node_type.get("description") or "").strip()
        lines.append(f"- {name} — {description}" if description else f"- {name}")
    rendered = text.replace("{{type_list}}", ", ".join(names))
    rendered = rendered.replace("{{types}}", "\n".join(lines))
    return rendered


def truncate_to_tokens(text: str, max_tokens: int, model_name: Optional[str] = None) -> str:
    """
    Обрезает текст по токенам до потолка max_tokens.

    Токенизатор берётся через services.tokens_counter. При ошибке или
    отсутствии токенизатора используется грубая оценка 1 токен ≈ 4 символа.
    """
    if not text or max_tokens <= 0:
        return ""
    try:
        from services.tokens_counter import get_tokenizer

        tokenizer = get_tokenizer(model_name)
        if tokenizer is None:
            return text[: max(1, max_tokens * 4)]
        ids = tokenizer.encode(text)
        if len(ids) <= max_tokens:
            return text
        return tokenizer.decode(ids[:max_tokens])
    except Exception:
        return text[: max(1, max_tokens * 4)]


def normalize_subject_kind(value: Any) -> str:
    """
    Приводит значение поля subject к типу субъекта из закрытого списка.

    Модель обязана вернуть одно из значений SUBJECT_KINDS; любое другое
    значение (или пустое) трактуется как 'none' — пункт не теряется.
    """
    kind = str(value or "").strip().lower()
    return kind if kind in SUBJECT_KINDS else SUBJECT_KIND_NONE


def derive_raw_candidate(
    item: Dict[str, Any],
    messages: List[Dict[str, Any]],
    max_content_tokens: int,
    model_name: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], str]:
    """
    Превращает пункт модели в «сырого» кандидата (без типа/класса) или отбрасывает.

    На этапе извлечения тип узла не определяется — это делает отдельный воркер
    классификации. Здесь проверяются: непустые content/quote, цитата как
    подстрока источника, лимит длины content, хеш, тип субъекта из закрытого
    списка. Возвращается сырой кандидат с происхождением: автор (user_id —
    id актора сообщения-источника), actor_type источника и признак is_direct.

    Returns:
        (candidate_dict, "") при успехе или (None, причина_отказа).
    """
    content = str(item.get("content") or "").strip()
    quote = str(item.get("quote") or "").strip()
    if not content:
        return None, "empty content"
    if not quote:
        return None, "empty quote"

    source_message, quote_ok = validate_quote(quote, messages)
    if not quote_ok or source_message is None:
        return None, "quote not found in messages"

    subject_kind = normalize_subject_kind(item.get("subject"))

    content = truncate_to_tokens(content, max_content_tokens, model_name).strip()
    if not content:
        return None, "empty content after truncation"

    is_direct = bool(item.get("is_direct", True))

    candidate = {
        "source_type": "external",
        "content": content,
        "content_hash": content_hash(content),
        "quote": quote,
        "subject_kind": subject_kind,
        "is_direct": is_direct,
        "messages_ids": [str(source_message.get("id"))],
        # Происхождение: actor_type сообщения-источника (system — реплика агента).
        "source_actor_type": str(source_message.get("actor_type") or ""),
        # Автор информации: id актора сообщения-источника (пользователь или агент).
        "user_id": source_message.get("actor_id"),
    }
    return candidate, ""


def filter_agent_delta(
    candidates: List[Dict[str, Any]],
    existing_hashes: set,
) -> Tuple[List[Dict[str, Any]], int]:
    """
    Оставляет всех пользовательских кандидатов и только «дельту» агентских.

    Агентский кандидат (source_actor_type == 'system') отбрасывается, если его
    content_hash уже есть в памяти (existing_hashes) или уже встречался в этой
    же пачке. Так от агента сохраняется только новое знание — без эха уже
    известного и без размножения дублей.

    Args:
        candidates: список кандидатов из derive_candidate.
        existing_hashes: множество уже существующих в памяти content_hash.

    Returns:
        (отфильтрованный_список, число_отброшенных_агентских_дублей).
    """
    kept: List[Dict[str, Any]] = []
    dropped = 0
    seen_agent_hashes: set = set()
    for cand in candidates:
        is_agent = (str(cand.get("source_actor_type") or "") == ASSISTANT_ACTOR_TYPE)
        if not is_agent:
            kept.append(cand)
            continue
        handle = cand.get("content_hash") or ""
        if handle in existing_hashes or handle in seen_agent_hashes:
            dropped += 1
            continue
        seen_agent_hashes.add(handle)
        kept.append(cand)
    return kept, dropped


def select_messages_within_budget(
    messages: List[Dict[str, Any]],
    token_budget: int,
    count_fn: Callable[[str], int],
) -> List[Dict[str, Any]]:
    """
    Отбирает сообщения, суммарная длина которых не превышает token_budget.

    Сообщения идут в исходном порядке; границы — только между сообщениями.
    Если даже первое сообщение длиннее бюджета, оно всё равно берётся (одно),
    а остальные в эту крутку не попадают.
    """
    selected: List[Dict[str, Any]] = []
    used = 0
    for message in messages:
        tokens = int(count_fn(message.get("row_text") or ""))
        if selected and used + tokens > token_budget:
            break
        selected.append(message)
        used += tokens
        if used >= token_budget:
            break
    return selected


def build_chunk_header(dialogue_topic: Optional[str], subject_names: Optional[List[str]]) -> str:
    """
    Собирает заголовок контекста перед чанком.

    Включает тему диалога и уже известные субъекты (для кореференции через
    границу чанка). Если данных нет — возвращает пустую строку.
    """
    lines: List[str] = []
    topic = (dialogue_topic or "").strip()
    if topic:
        lines.append(f"Тема диалога: {topic}")
    if subject_names:
        limited = subject_names[:CONTEXT_SUBJECTS_LIMIT]
        lines.append("Известные субъекты: " + ", ".join(str(s) for s in limited))
    if not lines:
        return ""
    return "<Контекст>\n" + "\n".join(lines) + "\n</Контекст>"


def build_chunk_text(header: str, messages: List[Dict[str, Any]]) -> str:
    """
    Собирает текст пользовательского сообщения модели: заголовок + диалог.

    Каждое сообщение размечается ролью (Пользователь/Ассистент) и своим
    текстом. Цитата в ответе модели должна быть подстрокой именно текста
    сообщения (без разметки роли).
    """
    parts: List[str] = []
    if header:
        parts.append(header)
    parts.append("<Диалог>")
    for message in messages:
        role = "Ассистент" if str(message.get("actor_type") or "") == ASSISTANT_ACTOR_TYPE else "Пользователь"
        text = (message.get("row_text") or "").strip()
        parts.append(f"[{role}] {text}")
    parts.append("</Диалог>")
    return "\n".join(parts)


