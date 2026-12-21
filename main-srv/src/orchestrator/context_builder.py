"""
main-srv/src/orchestrator/context_builder.py

Builds dialogue context for LLM requests under a token budget.

Responsibilities:
- Load dialogue messages that belong to the current dialogue only.
- Convert database actor types to LLM chat roles during context assembly.
- Group messages into user/assistant turns so history is never cut inside a pair.
- Pin the first user turn as a sticky head; pin the second user turn when the first one is short.
- Trim the oldest turns when the history does not fit the configured token budget.
- Keep the llama.cpp chat template valid with a service user placeholder when history starts with an assistant.

Architecture:
- The module works with PostgreSQL through psycopg 3 for history and settings loading.
- Token counting is model-aware via services.tokens_counter (HF tokenizer or tiktoken).
- response_composer.py passes the already rendered system prompt and current user message.
"""

__version__ = "0.1.0"
__description__ = "Token-budgeted dialogue context builder"

import logging
import psycopg
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from psycopg.rows import dict_row

from services.tokens_counter import count_tokens, get_tokenizer

# Логгер для модуля
logger = logging.getLogger(__name__)


# Порог короткой первой реплики пользователя в токенах.
# Если первая user-реплика короче, дополнительно пинуется второй user-turn,
# потому что в коротком приветствии обычно ещё нет постановки задачи.
STICKY_HEAD_SHORT_TOKENS: int = 80

# Запас токенов на служебную разметку chat-template вокруг каждого сообщения
# (роль, разделители, начало и конец сообщения).
MESSAGE_TOKEN_OVERHEAD: int = 8

# Служебная заглушка для шаблона llama.cpp: история не должна начинаться с assistant.
SERVICE_USER_PLACEHOLDER = "[служебная заглушка: диалог инициирован ассистентом]"

# Заглушка для пустого сообщения пользователя, чтобы chat-template не падал.
EMPTY_USER_PLACEHOLDER = "[служебная заглушка: пустое сообщение пользователя]"


@dataclass
class HistoryMessage:
    """Одно сообщение истории, подготовленное для LLM."""

    message_id: str
    role: str
    content: str
    tokens: int


@dataclass
class ContextResult:
    """Результат сборки истории диалога."""

    messages: List[Dict[str, str]]
    message_ids: List[str]
    sticky_head_message_ids: List[str]
    history_tokens: int
    history_budget: int
    trimmed_messages_count: int
    trimmed_tokens: int
    context_trimmed: bool


def count_message_tokens(content: str, model_name: Optional[str] = None) -> int:
    """
    Считает токены сообщения вместе с запасом на chat-template.

    Args:
        content: текст сообщения
        model_name: имя модели, чьим токенизатором считать (None = default)

    Returns:
        Количество токенов с учётом служебной разметки.
    """
    return count_tokens(content or "", model_name) + MESSAGE_TOKEN_OVERHEAD


def truncate_text_to_tokens(text: str, max_tokens: int, model_name: Optional[str] = None) -> str:
    """
    Обрезает текст по токенам с конца.

    Используется только как крайняя мера для текущего сообщения,
    когда system-промпт и текущее сообщение не помещаются в контекст.

    Args:
        text: исходный текст
        max_tokens: максимальный бюджет токенов вместе с chat-template overhead
        model_name: имя модели, чьим токенизатором считать (None = default)

    Returns:
        Обрезанный текст.
    """
    if not text or max_tokens <= 0:
        return ""

    content_budget = max(0, max_tokens - MESSAGE_TOKEN_OVERHEAD)
    if content_budget <= 0:
        return ""

    try:
        tokenizer = get_tokenizer(model_name)
        if tokenizer is None:
            return text[: max(1, content_budget * 4)]
        token_ids = tokenizer.encode(text)
        if len(token_ids) <= content_budget:
            return text
        return tokenizer.decode(token_ids[:content_budget])
    except Exception as exc:
        # Аварийный режим: не ломаем обработку из-за ошибки токенизатора.
        logger.warning("Failed to truncate text by tokens: %s", exc)
        return text[: max(1, content_budget * 4)]


def load_history_token_limit(db_config: dict) -> int:
    """
    Загружает history_token_limit из settings.dialogues.

    Значение 0 означает, что лимит не настроен и нужно использовать
    весь доступный остаток контекста модели.

    Args:
        db_config: параметры подключения к PostgreSQL

    Returns:
        Лимит токенов истории или 0, если параметр отсутствует.
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT value_int
                FROM settings.dialogues
                WHERE param_name = 'history_token_limit'
                """
            )
            row = cur.fetchone()

    if row and row["value_int"] is not None:
        limit = int(row["value_int"])
        logger.debug("history_token_limit loaded from settings.dialogues: %d", limit)
        return limit

    logger.info("history_token_limit is not configured; using the available context budget")
    return 0


def load_dialogue_history(
    db_config: dict,
    dialogue_id: str,
    current_message_id: str,
    current_timestamp,
) -> List[Dict[str, Any]]:
    """
    Загружает сообщения текущего диалога до текущего сообщения.

    Важно: история ограничена только текущим dialogue_id. В завершённые
    диалоги и в другие диалоги сессии модуль не заходит.

    Args:
        db_config: параметры подключения к PostgreSQL
        dialogue_id: UUID текущего диалога
        current_message_id: UUID текущего сообщения
        current_timestamp: временная метка текущего сообщения

    Returns:
        Список сообщений в хронологическом порядке.
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT id, actor_type, row_text
                FROM dialogues.row_messages
                WHERE dialogue_id = %s
                  AND id <> %s
                  AND timestamp <= %s
                ORDER BY timestamp ASC, id ASC
                """,
                (dialogue_id, current_message_id, current_timestamp),
            )
            rows = cur.fetchall()

    return [dict(row) for row in rows]


def _to_history_messages(rows: List[Dict[str, Any]], model_name: Optional[str] = None) -> List[HistoryMessage]:
    """
    Преобразует строки БД в сообщения истории для LLM.

    В БД агент хранится как actor_type='system'. Для LLM это роль assistant.
    Пустые сообщения пользователя и история, начинающаяся с assistant,
    заменяются служебными заглушками, чтобы не ломать chat-template llama.cpp.

    Args:
        rows: строки сообщений из dialogues.row_messages
        model_name: имя модели, чьим токенизатором считать (None = default)
    """
    messages: List[HistoryMessage] = []

    for row in rows:
        actor_type = str(row.get("actor_type", ""))
        role = "assistant" if actor_type == "system" else "user"
        content = (row.get("row_text") or "").strip()
        message_id = str(row.get("id") or "")

        if role == "user" and not content:
            content = EMPTY_USER_PLACEHOLDER
            logger.info(
                "Empty user message %s replaced with a service placeholder",
                message_id[:8],
            )

        messages.append(
            HistoryMessage(
                message_id=message_id,
                role=role,
                content=content,
                tokens=count_message_tokens(content, model_name),
            )
        )

    if messages and messages[0].role != "user":
        # TODO: Когда агент сможет сам инициировать диалог, здесь потребуется
        # осознанно формировать служебную user-реплику или адаптировать шаблон
        # llama.cpp, чтобы сохранить ожидаемый порядок ролей и не ломать chat template.
        logger.info(
            "Dialogue history starts with %s; inserting a service user placeholder "
            "for the llama.cpp chat template",
            messages[0].role,
        )
        placeholder = SERVICE_USER_PLACEHOLDER
        messages.insert(
            0,
            HistoryMessage(
                message_id="",
                role="user",
                content=placeholder,
                tokens=count_message_tokens(placeholder, model_name),
            ),
        )

    return messages


def _group_into_turns(messages: List[HistoryMessage]) -> List[List[HistoryMessage]]:
    """
    Группирует сообщения в turn.

    Turn начинается с сообщения пользователя и включает следующие за ним
    ответы ассистента до следующего сообщения пользователя.
    """
    turns: List[List[HistoryMessage]] = []
    current_turn: List[HistoryMessage] = []

    for message in messages:
        if message.role == "user" and current_turn:
            turns.append(current_turn)
            current_turn = [message]
        else:
            current_turn.append(message)

    if current_turn:
        turns.append(current_turn)

    return turns


def _turn_tokens(turn: List[HistoryMessage]) -> int:
    """Возвращает суммарное количество токенов в turn."""
    return sum(message.tokens for message in turn)


def _select_turns(
    turns: List[List[HistoryMessage]],
    history_budget: int,
) -> tuple[List[List[HistoryMessage]], int, List[List[HistoryMessage]]]:
    """
    Выбирает sticky head и непрерывный хвост истории.

    Args:
        turns: все turn диалога в хронологическом порядке
        history_budget: доступный бюджет токенов на историю

    Returns:
        Кортеж: выбранные turn, количество sticky-turn, исходный sticky head.
    """
    if not turns:
        return [], 0, []

    head_count = 1
    if len(turns) > 1 and turns[0][0].tokens < STICKY_HEAD_SHORT_TOKENS:
        head_count = 2

    head_turns = turns[:head_count]
    head_tokens = sum(_turn_tokens(turn) for turn in head_turns)
    remaining = max(0, history_budget - head_tokens)

    tail_turns: List[List[HistoryMessage]] = []
    for turn in reversed(turns[head_count:]):
        turn_tokens = _turn_tokens(turn)
        if turn_tokens <= remaining:
            tail_turns.insert(0, turn)
            remaining -= turn_tokens
        else:
            # Хвост должен быть непрерывным: не перескакиваем через большой turn.
            break

    return head_turns + tail_turns, head_count, head_turns


def _trim_turns_to_context(
    selected_turns: List[List[HistoryMessage]],
    head_count: int,
    system_tokens: int,
    current_message_tokens: int,
    available_for_context: int,
) -> List[List[HistoryMessage]]:
    """
    Аварийно удаляет целые turn, если контекст всё равно переполнен.

    Сначала удаляются самые старые turn из tail, затем второй sticky-turn,
    и только в крайнем случае первый sticky-turn.
    """
    if not selected_turns:
        return selected_turns

    total_tokens = (
        system_tokens
        + current_message_tokens
        + sum(_turn_tokens(turn) for turn in selected_turns)
    )

    while selected_turns and total_tokens > available_for_context:
        if len(selected_turns) > head_count:
            remove_index = head_count
        elif len(selected_turns) > 1:
            remove_index = 1
        else:
            remove_index = 0

        removed_turn = selected_turns.pop(remove_index)
        total_tokens -= _turn_tokens(removed_turn)

    return selected_turns


def build_history_context(
    history_rows: List[Dict[str, Any]],
    history_token_limit: int,
    available_for_context: int,
    system_tokens: int,
    current_message_tokens: int,
    model_name: Optional[str] = None,
) -> ContextResult:
    """
    Собирает историю диалога под бюджет токенов.

    Args:
        history_rows: сообщения из БД в хронологическом порядке
        history_token_limit: лимит истории из settings.dialogues (0 = без отдельного лимита)
        available_for_context: сколько токенов доступно под весь вход модели
        system_tokens: токены системного промпта
        current_message_tokens: токены текущего сообщения
        model_name: имя модели, чьим токенизатором считать (None = default)

    Returns:
        ContextResult с готовыми сообщениями истории и диагностикой обрезки.
    """
    messages = _to_history_messages(history_rows, model_name)
    turns = _group_into_turns(messages)

    # Сколько токенов остаётся на историю после system-промпта и текущего сообщения.
    available_history = max(0, available_for_context - system_tokens - current_message_tokens)
    if history_token_limit > 0:
        history_budget = min(history_token_limit, available_history)
    else:
        history_budget = available_history

    selected_turns, head_count, head_turns = _select_turns(turns, history_budget)
    selected_turns = _trim_turns_to_context(
        selected_turns=selected_turns,
        head_count=head_count,
        system_tokens=system_tokens,
        current_message_tokens=current_message_tokens,
        available_for_context=available_for_context,
    )

    flat_messages = [message for turn in selected_turns for message in turn]
    history_tokens = sum(message.tokens for message in flat_messages)

    all_tokens = sum(message.tokens for message in messages)
    trimmed_messages_count = len(messages) - len(flat_messages)
    trimmed_tokens = max(0, all_tokens - history_tokens)

    if trimmed_messages_count > 0:
        # Обрезка истории — штатная работа, поэтому уровень info.
        logger.info(
            "Context trimmed: removed %d history messages (%d tokens), "
            "history_limit=%d, available=%d",
            trimmed_messages_count,
            trimmed_tokens,
            history_token_limit,
            available_for_context,
        )

    head_message_ids = {
        message.message_id
        for turn in head_turns
        for message in turn
        if message.message_id
    }
    sticky_head_message_ids = [
        message.message_id
        for message in flat_messages
        if message.message_id in head_message_ids
    ]

    return ContextResult(
        messages=[{"role": message.role, "content": message.content} for message in flat_messages],
        message_ids=[message.message_id for message in flat_messages if message.message_id],
        sticky_head_message_ids=sticky_head_message_ids,
        history_tokens=history_tokens,
        history_budget=history_budget,
        trimmed_messages_count=trimmed_messages_count,
        trimmed_tokens=trimmed_tokens,
        context_trimmed=trimmed_messages_count > 0,
    )

