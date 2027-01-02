"""
main-srv/src/dialog_services/dialogue_manager.py

Dialogue lifecycle management working directly with the database.

Responsibilities:
- Ensure an active dialogue for a session (create one when missing).
- Rotate (close) the active dialogue on user request.
- Close dialogues by the inactivity timeout from settings.dialogues.
- Close dangling dialogues on system startup.
- Update dialogue last_activity_at when a message is stored.
- Autofill dialogue_topic from the first user message without an LLM call.
- Signal semantic memory extraction (enqueue semantic_extraction) when a
  dialogue is closed (timeout, rotation, session end or startup cleanup).

All functions work directly with PostgreSQL via psycopg 3 and keep no state
in memory, which makes them safe for concurrent users.
"""

__version__ = "0.1.0"
__description__ = "Module for dialog management with DB-configurable timeout"

import logging
import re
import psycopg
from psycopg.rows import dict_row
from datetime import datetime, timezone


# Логгер для модуля
logger = logging.getLogger(__name__)


# Максимальная длина автоматически сформированной темы диалога.
# Тема заполняется из первой реплики пользователя без вызова LLM.
DIALOGUE_TOPIC_MAX_CHARS: int = 120

# Приветствия и вводные формулы, которые не несут смысла для темы диалога.
_GREETING_RE = re.compile(
    r"^(привет|здравствуй(те)?|добрый (день|вечер)|доброе утро|хай|hello|hi)"
    r"[!,.\s-]*",
    re.IGNORECASE,
)
_LEADING_FILLER_RE = re.compile(
    r"^(слушай|смотри|подскажи|расскажи|скажи|помоги|можешь|пожалуйста|"
    r"я хочу|мне нужно|нужно)"
    r"[!,.\s-]*",
    re.IGNORECASE,
)


def _get_dialogue_timeout_minutes(cur) -> float:
    """
    Загружает таймаут неактивности диалога из settings.dialogues.
    
    Args:
        cur: psycopg cursor
    
    Returns:
        float: таймаут в минутах (по умолчанию 30.0)
    """
    cur.execute("""
        SELECT value_float FROM settings.dialogues
        WHERE param_name = 'inactivity_timeout_minutes'
    """)
    row = cur.fetchone()
    if not row or row['value_float'] is None:
        logger.warning("Missing 'inactivity_timeout_minutes' in settings, using default 30.0")
        return 30.0
    return float(row['value_float'])


def build_dialogue_topic(text: str, max_chars: int = DIALOGUE_TOPIC_MAX_CHARS) -> str:
    """
    Формирует короткую тему диалога из первой реплики пользователя.

    Модель не используется: берётся первое содержательное предложение,
    из которого убраны приветствия и вводные слова. Если текст длиннее
    max_chars, он обрезается по границе слова.

    Args:
        text: первая реплика пользователя
        max_chars: максимальная длина темы

    Returns:
        Тема диалога или пустая строка, если текста нет.
    """
    normalized = re.sub(r"\s+", " ", text or "").strip()
    if not normalized:
        return ""

    # Разбиваем текст на предложения, чтобы пропустить сухое приветствие.
    sentences = re.split(r"(?<=[.!?…])\s+", normalized)

    topic = ""
    for sentence in sentences:
        candidate = sentence.strip()
        candidate = _GREETING_RE.sub("", candidate).strip()
        # Убираем несколько вводных слов подряд: «Расскажи, пожалуйста, ...».
        for _ in range(3):
            cleaned = _LEADING_FILLER_RE.sub("", candidate).strip()
            if cleaned == candidate:
                break
            candidate = cleaned
        if len(candidate) >= 3:
            topic = candidate
            break

    if not topic:
        topic = normalized

    # Делаем первую букву заглавной, чтобы тема выглядела как заголовок.
    topic = topic[:1].upper() + topic[1:]

    if len(topic) <= max_chars:
        return topic

    # Обрезаем по последнему пробелу, чтобы не рвать слово.
    cut_at = topic.rfind(" ", 0, max_chars)
    if cut_at <= 0:
        cut_at = max_chars
    return topic[:cut_at].rstrip(" ,.;:-") + "…"


def update_dialogue_topic_if_empty(db_config: dict, dialogue_id: str, text: str) -> bool:
    """
    Заполняет тему диалога, если она ещё не задана.

    Существующая тема не перезаписывается: позже её сможет уточнить
    модуль памяти или векторизации.

    Args:
        db_config: параметры подключения к PostgreSQL
        dialogue_id: UUID диалога
        text: первая реплика пользователя

    Returns:
        bool: True, если тема была установлена.
    """
    topic = build_dialogue_topic(text)
    if not topic:
        return False

    conn = psycopg.connect(**db_config)
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE dialogues.dialogues
                SET dialogue_topic = %s
                WHERE id = %s
                  AND (dialogue_topic IS NULL OR btrim(dialogue_topic) = '')
                """,
                (topic, dialogue_id),
            )
            updated = cur.rowcount > 0
        conn.commit()
        if updated:
            logger.info("Dialogue topic set for %s: %s", dialogue_id[:8], topic)
        return updated
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _signal_extraction(dialogue_id: str) -> None:
    """
    Сигнализирует воркеру семантической памяти о закрытии диалога.

    Ставит фоновую задачу semantic_extraction (режим сна). Ошибка постановки
    не должна ломать закрытие диалога — она только логируется. Импорт фасада
    ленивый, чтобы избежать циклических зависимостей на уровне модуля.
    """
    try:
        from memory.semantic_memory.facade import enqueue_extraction
        enqueue_extraction(dialogue_id)
    except Exception as exc:
        logger.warning("Failed to signal semantic extraction for %s: %s", dialogue_id, exc)


def check_dialogue_timeouts(db_config: dict) -> int:
    """
    Закрывает все диалоги, у которых last_activity_at старше таймаута inactivity_timeout_minutes.
    Вызывается оркестратором на каждом пульсе.

    Args:
        db_config: параметры подключения к PostgreSQL

    Returns:
        int: количество закрытых диалогов
    """
    conn = psycopg.connect(**db_config)
    cur = conn.cursor(row_factory=dict_row)

    try:
        timeout_minutes = _get_dialogue_timeout_minutes(cur)
        
        # 1. Находим диалоги, которые уйдут в таймаут
        cur.execute("""
            SELECT id, actor_id FROM dialogues.dialogues
            WHERE status = 'active'
              AND last_activity_at < NOW() - (%s * INTERVAL '1 minute')
        """, (timeout_minutes,))
        
        doomed_dialogues = cur.fetchall()
        if not doomed_dialogues:
            return 0
            
        # 2. Закрываем диалоги одним UPDATE
        dialogue_ids = [str(d['id']) for d in doomed_dialogues]
        cur.execute("""
            UPDATE dialogues.dialogues
            SET 
                status = 'completed',
                reason = 'inactivity_timeout'::dialog_close_reason,
                end_at = NOW()
            WHERE id = ANY(%s::uuid[])
        """, (dialogue_ids,))
        
        count = cur.rowcount
        conn.commit()

        # Сигнализируем извлечение семантики по каждому закрытому диалогу.
        for dialogue_id in dialogue_ids:
            _signal_extraction(dialogue_id)

        if count > 0:
            logger.debug(f"Closed {count} dialogue(s) due to inactivity timeout ({timeout_minutes} min)")

        return count

    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_active_dialogue(
    db_config: dict,
    session_id: str,
    actor_id: str,
    agent_version: str
) -> str: 
    """
    Возвращает ID активного диалога физической сессии или создаёт новый.
    ВАЖНО: Не проверяет таймаут! Таймауты обрабатываются оркестратором.
    Если оркестратор закрыл диалог, здесь просто создастся новый.

    Логика:
    1. Ищет активный диалог по session_id и actor_id.
    2. Если найден → обновляет last_activity_at и возвращает его ID.
    3. Если не найден → создаёт новый диалог для этой сессии.

    Args:
        db_config: параметры подключения к PostgreSQL
        session_id: UUID физической сессии (users.sessions.id)
        actor_id: UUID актора (users.actors.id)
        agent_version: версия агента для записи в новую строку диалога

    Returns:
        str: UUID активного диалога
    """
    conn = psycopg.connect(**db_config)
    cur = conn.cursor(row_factory=dict_row)

    try:
        cur.execute("""
            SELECT id, last_activity_at 
            FROM dialogues.dialogues 
            WHERE actor_id = %s AND session_id = %s AND status = 'active'
            ORDER BY start_at DESC LIMIT 1
        """, (actor_id, session_id))
        
        active_dialogue = cur.fetchone()
        now = datetime.now(timezone.utc)
                
        if active_dialogue:
            # Диалог активен (оркестратор гарантировал, что он не просрочен)
            dialogue_id = str(active_dialogue['id'])
            cur.execute(
                "UPDATE dialogues.dialogues SET last_activity_at = %s WHERE id = %s",
                (now, dialogue_id)
            )
        else:
            # Активного диалога нет → создаём новый
            logger.debug("No active dialogue found. Creating new one.")
            dialogue_id = _create_dialogue(cur, session_id, actor_id, agent_version)
               
        conn.commit()
        return dialogue_id

    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def close_active_dialogue(db_config: dict, session_id: str, actor_id: str, reason: str):
    """
    Закрывает текущий активный диалог сессии с указанной причиной.

    Args:
        db_config: параметры подключения к PostgreSQL
        session_id: UUID физической сессии
        actor_id: UUID актора (владельца диалога)
        reason: причина закрытия из ENUM dialog_close_reason
    """
    conn = psycopg.connect(**db_config)
    cur = conn.cursor(row_factory=dict_row)
    try:
        cur.execute("""
            SELECT id FROM dialogues.dialogues
            WHERE actor_id = %s AND session_id = %s AND status = 'active'
            ORDER BY start_at DESC LIMIT 1
        """, (actor_id, session_id))
        row = cur.fetchone()
        
        if row:
            dialogue_id = str(row['id'])
            
            _close_dialogue(cur, dialogue_id, reason)
            logger.info(f"Active dialogue {dialogue_id[:8]} closed with reason: {reason}")
            conn.commit()
            # Сигнализируем извлечение семантики по закрытому диалогу.
            _signal_extraction(dialogue_id)
        else:
            logger.debug("No active dialogue to close for this session/actor.")
            
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def close_dangling_dialogues(db_config: dict) -> int:
    """
    Завершает все зависшие активные диалоги при перезапуске системы.
    """
    logger.info("Checking for dangling dialogues...")
    conn = psycopg.connect(**db_config)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE dialogues.dialogues
                SET status = 'completed', reason = 'system_restart'::dialog_close_reason, end_at = NOW()
                WHERE status = 'active'
                AND session_id IN (SELECT id FROM users.sessions WHERE status = 'active')
                RETURNING id
            """)
            closed_ids = [str(row[0]) for row in cur.fetchall()]
            count = len(closed_ids)
            conn.commit()
            # Сигнализируем извлечение семантики по зависшим диалогам.
            for dialogue_id in closed_ids:
                _signal_extraction(dialogue_id)
            if count > 0:
                logger.warning(f"Closed {count} dangling dialogue(s) on startup.")
            return count
    except Exception as e:
        logger.error(f"Error closing dangling dialogues: {e}", exc_info=True)
        conn.rollback()
        return 0
    finally:
        conn.close()


def _create_dialogue(cur, session_id: str, actor_id: str, agent_version: str) -> str:
    """
    Создаёт новый диалог для физической сессии.

    Args:
        cur: psycopg cursor в открытой транзакции
        session_id: UUID физической сессии (users.sessions.id)
        actor_id: UUID актора (users.actors.id)
        agent_version: версия агента для записи в строку диалога

    Returns:
        str: UUID созданного диалога
    """
    cur.execute("""
        INSERT INTO dialogues.dialogues (session_id, actor_id, agent_version)
        VALUES (%s, %s, %s)
        RETURNING id
    """, (session_id, actor_id, agent_version))
    row = cur.fetchone()
    if row is None:
        raise RuntimeError("INSERT into dialogues.dialogues returned no id")
    new_id = str(row["id"])
    logger.debug(f"New dialogue created: {new_id[:8]}")
    return new_id


def _close_dialogue(cur, dialogue_id: str, reason: str):
    """
    Закрывает диалог с указанной причиной.

    Args:
        cur: psycopg cursor в открытой транзакции
        dialogue_id: UUID диалога (dialogues.dialogues.id)
        reason: причина закрытия из ENUM dialog_close_reason
    """
    cur.execute("""
        UPDATE dialogues.dialogues
        SET status = 'completed', reason = %s::dialog_close_reason, end_at = NOW()
        WHERE id = %s
    """, (reason, dialogue_id))
