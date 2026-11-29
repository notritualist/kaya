"""
main-srv/src/dialog_services/dialogue_manager.py

Dialogue lifecycle management working directly with the database.

Responsibilities:
- Ensure an active dialogue for a session (create one when missing).
- Rotate (close) the active dialogue on user request.
- Close dialogues by the inactivity timeout from settings.dialogues.
- Close dangling dialogues on system startup.
- Update dialogue last_activity_at when a message is stored.

All functions work directly with PostgreSQL via psycopg2 and keep no state
in memory, which makes them safe for concurrent users.
"""

__version__ = "1.0.0"
__description__ = "Module for dialog management with DB-configurable timeout"

import logging
import psycopg2
from psycopg2.extras import RealDictCursor
from datetime import datetime, timezone


# Логгер для модуля
logger = logging.getLogger(__name__)


def _get_dialogue_timeout_minutes(cur) -> float:
    """
    Загружает таймаут неактивности диалога из settings.dialogues.
    
    Args:
        cur: psycopg2 cursor
    
    Returns:
        float: таймаут в минутах (по умолчанию 15.0)
    """
    cur.execute("""
        SELECT value_float FROM settings.dialogues
        WHERE param_name = 'inactivity_timeout_minutes'
    """)
    row = cur.fetchone()
    if not row or row['value_float'] is None:
        logger.warning("Missing 'inactivity_timeout_minutes' in settings, using default 15.0")
        return 15.0
    return float(row['value_float'])


def check_dialogue_timeouts(db_config: dict) -> int:
    """
    Закрывает все диалоги, у которых last_activity_at старше таймаута inactivity_timeout_minutes.
    Вызывается оркестратором на каждом пульсе.

    Args:
        db_config: параметры подключения к PostgreSQL

    Returns:
        int: количество закрытых диалогов
    """
    conn = psycopg2.connect(**db_config)
    cur = conn.cursor(cursor_factory=RealDictCursor)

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
    conn = psycopg2.connect(**db_config)
    cur = conn.cursor(cursor_factory=RealDictCursor)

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
    conn = psycopg2.connect(**db_config)
    cur = conn.cursor(cursor_factory=RealDictCursor)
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
    conn = psycopg2.connect(**db_config)
    try:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE dialogues.dialogues
                SET status = 'completed', reason = 'system_restart'::dialog_close_reason, end_at = NOW()
                WHERE status = 'active'
                AND session_id IN (SELECT id FROM users.sessions WHERE status = 'active')
            """)
            count = cur.rowcount
            conn.commit()
            if count > 0:
                logger.warning(f"Closed {count} dangling dialogues on startup.")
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
        cur: psycopg2 cursor в открытой транзакции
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
    new_id = str(cur.fetchone()['id'])
    logger.debug(f"New dialogue created: {new_id[:8]}")
    return new_id


def _close_dialogue(cur, dialogue_id: str, reason: str):
    """
    Закрывает диалог с указанной причиной.

    Args:
        cur: psycopg2 cursor в открытой транзакции
        dialogue_id: UUID диалога (dialogues.dialogues.id)
        reason: причина закрытия из ENUM dialog_close_reason
    """
    cur.execute("""
        UPDATE dialogues.dialogues
        SET status = 'completed', reason = %s::dialog_close_reason, end_at = NOW()
        WHERE id = %s
    """, (reason, dialogue_id))