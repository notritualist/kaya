"""
main-srv/src/memory/semantic_memory/facade.py

Database facade of the semantic memory (candidates, extraction log, dictionaries).

Responsibilities:
- Enqueue orchestrator tasks for extraction and normalization.
- Load worker prompts from orchestrator.prompts.
- Read dictionaries (entities) and dialogue data.
- Manage the extraction log (pending/done/refused with attempt counting).
- Insert candidates into semantic_memory.sm_row.
- Apply normalization results (no-op or new row version).

All SQL uses the schema name semantic_memory.
"""

__version__ = "0.1.0"
__description__ = "Database facade for semantic memory candidates and tasks"

import logging
from typing import Any, Dict, List, Optional, Tuple

import psycopg
from psycopg.rows import dict_row

from orchestrator.orchestrator_entry import create_orchestrator_task
from version import __version__ as agent_version

# Логгер для модуля
logger = logging.getLogger(__name__)

# =============================================================================
# Константы
# =============================================================================

# Имена типов задач/шагов в оркестраторе (сиды миграции V002).
TASK_EXTRACTION = "semantic_extraction"
TASK_CLASSIFY = "semantic_classify"
TASK_NORMALIZATION = "semantic_normalization"

# Приоритеты фоновых задач памяти (ниже интерактивного ответа 0.85).
PRIORITY_EXTRACTION = 0.4
PRIORITY_CLASSIFY = 0.35
PRIORITY_NORMALIZATION = 0.3


def load_prompt(db_config: dict, name: str) -> Optional[Dict[str, Any]]:
    """
    Загружает актуальный промпт воркера из orchestrator.prompts.

    Берёт последнюю по дате создания запись со статусом testing/active.

    Returns:
        dict {"id", "text", "params"} или None, если промпт не найден.
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT id, text, params
                FROM orchestrator.prompts
                WHERE name = %s
                  AND status IN ('testing'::prompt_status, 'active'::prompt_status)
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (name,),
            )
            row = cur.fetchone()
    if not row:
        return None
    return {
        "id": str(row["id"]),
        "text": row["text"] or "",
        "params": row["params"] or {},
    }


def enqueue_extraction(dialogue_id: str, priority: float = PRIORITY_EXTRACTION) -> Optional[str]:
    """
    Ставит задачу извлечения семантики для диалога.

    Ошибка постановки (например, миграция не применена) не должна ломать
    закрытие диалога — она логируется и возвращается None.
    """
    try:
        return create_orchestrator_task(
            task_type_name=TASK_EXTRACTION,
            input_data={"dialogue_id": str(dialogue_id)},
            priority=priority,
        )
    except Exception as exc:
        logger.warning("Failed to enqueue semantic_extraction for %s: %s", dialogue_id, exc)
        return None


def enqueue_classification(candidate_ids: List[str], priority: float = PRIORITY_CLASSIFY) -> Optional[str]:
    """Ставит задачу классификации (типы из справочника node_types) для набора сырых кандидатов."""
    if not candidate_ids:
        return None
    try:
        return create_orchestrator_task(
            task_type_name=TASK_CLASSIFY,
            input_data={"candidate_ids": [str(cid) for cid in candidate_ids]},
            priority=priority,
        )
    except Exception as exc:
        logger.warning("Failed to enqueue semantic_classify: %s", exc)
        return None


def enqueue_normalization(candidate_ids: List[str], priority: float = PRIORITY_NORMALIZATION) -> Optional[str]:
    """
    Ставит задачу нормализации для набора кандидатов.

    Разбивка на батчи и вызовы модели — забота воркера нормализации;
    здесь просто передаётся список UUID кандидатов.
    """
    if not candidate_ids:
        return None
    try:
        return create_orchestrator_task(
            task_type_name=TASK_NORMALIZATION,
            input_data={"candidate_ids": [str(cid) for cid in candidate_ids]},
            priority=priority,
        )
    except Exception as exc:
        logger.warning("Failed to enqueue semantic_normalization: %s", exc)
        return None

def get_known_subject_names(db_config: dict, limit: int) -> List[str]:
    """Возвращает имена известных сущностей-субъектов для заголовка контекста."""
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT name FROM semantic_memory.entities
                ORDER BY created_at ASC
                LIMIT %s
                """,
                (limit,),
            )
            return [row[0] for row in cur.fetchall()]


def load_dialogue_info(db_config: dict, dialogue_id: str) -> Optional[Dict[str, Any]]:
    """Загружает тему и владельца (actor_id) диалога."""
    with psycopg.connect(**db_config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT id, dialogue_topic, actor_id
                FROM dialogues.dialogues
                WHERE id = %s
                """,
                (dialogue_id,),
            )
            row = cur.fetchone()
    if not row:
        return None
    return {
        "id": str(row["id"]),
        "dialogue_topic": row["dialogue_topic"],
        "actor_id": str(row["actor_id"]) if row["actor_id"] else None,
    }


def load_eligible_messages(db_config: dict, dialogue_id: str) -> List[Dict[str, Any]]:
    """
    Возвращает сообщения диалога, ещё не извлечённые и не отклонённые.

    Сообщения с записью журнала в статусе done/refused пропускаются; записи
    pending (неудачная попытка) снова попадают в выборку для повтора.
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT m.id, m.actor_id, m.actor_type, m.row_text, m.timestamp
                FROM dialogues.row_messages m
                WHERE m.dialogue_id = %s
                  AND NOT EXISTS (
                      SELECT 1 FROM semantic_memory.sm_extraction_log l
                      WHERE l.message_id = m.id
                        AND l.status IN ('done', 'refused')
                  )
                ORDER BY m.timestamp ASC, m.id ASC
                """,
                (dialogue_id,),
            )
            rows = cur.fetchall()
    return [dict(row) for row in rows]


def mark_extraction_pending(db_config: dict, dialogue_id: str, message_ids: List[str]) -> None:
    """
    Отмечает сообщения как взятые в работу (status=pending) и растит attempts.

    ON CONFLICT (message_id) инкрементирует счётчик попыток для повторов.
    """
    if not message_ids:
        return
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            for message_id in message_ids:
                cur.execute(
                    """
                    INSERT INTO semantic_memory.sm_extraction_log
                        (message_id, dialogue_id, attempts, status, agent_version)
                    VALUES (%s, %s, 1, 'pending', %s)
                    ON CONFLICT (message_id) DO UPDATE SET
                        attempts = semantic_memory.sm_extraction_log.attempts + 1,
                        status = 'pending',
                        dialogue_id = EXCLUDED.dialogue_id
                    """,
                    (message_id, dialogue_id, agent_version),
                )
            conn.commit()


def mark_extraction_done(db_config: dict, message_ids: List[str]) -> None:
    """Помечает сообщения как успешно извлечённые (status=done)."""
    if not message_ids:
        return
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE semantic_memory.sm_extraction_log
                SET status = 'done'
                WHERE message_id = ANY(%s::uuid[])
                """,
                (message_ids,),
            )
            conn.commit()

def mark_extraction_failed(
    db_config: dict,
    message_ids: List[str],
    error_text: str,
    attempts_threshold: int,
) -> None:
    """
    Фиксирует неудачную попытку извлечения и при превышении порога отказывает.

    status остаётся pending (сообщение будет повторено), пока attempts меньше
    порога; при attempts >= attempts_threshold строка переводится в refused.
    """
    if not message_ids:
        return
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE semantic_memory.sm_extraction_log
                SET last_error = %s,
                    refuse_reason = CASE
                        WHEN attempts >= %s AND status <> 'refused'
                            THEN 'max attempts reached'
                        ELSE refuse_reason
                    END,
                    status = CASE
                        WHEN attempts >= %s THEN 'refused'
                        ELSE status
                    END
                WHERE message_id = ANY(%s::uuid[])
                """,
                (error_text, attempts_threshold, attempts_threshold, message_ids),
            )
            conn.commit()


def get_existing_content_hashes(db_config: dict, hashes: List[str]) -> set:
    """
    Возвращает те из переданных content_hash, что уже есть среди актуальных
    кандидатов (is_current = true). Используется для дельта-дедупа агентских
    кандидатов: не сохраняем то, что уже известно.
    """
    if not hashes:
        return set()
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT content_hash
                FROM semantic_memory.sm_row
                WHERE content_hash = ANY(%s::text[])
                  AND is_current = true
                """,
                (list(hashes),),
            )
            return {row[0] for row in cur.fetchall()}


def get_node_types(db_config: dict) -> List[Dict[str, Any]]:
    """
    Читает динамический справочник типов узлов semantic_memory.node_types.

    Возвращает ВСЕ строки справочника (name, description, knowledge_class):
    всё, что есть в справочнике, участвует в классификации и правилах.
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT name, description, knowledge_class
                FROM semantic_memory.node_types
                ORDER BY created_at ASC
                """
            )
            return [dict(row) for row in cur.fetchall()]


def count_dialogue_candidates(db_config: dict, dialogue_id: str) -> int:
    """
    Возвращает число актуальных версий кандидатов, извлечённых из диалога.

    Нужно для уведомления владельца консоли: сколько кандидатов собрано по
    диалогу и ждут подтверждения актуальности (sm_row.is_actual).
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*) FROM semantic_memory.sm_row
                WHERE dialog_id = %s
                  AND is_current = true
                """,
                (dialogue_id,),
            )
            row = cur.fetchone()
            return int(row[0]) if row else 0


def _load_subject_entity_ids(
    db_config: dict,
    dialogue_id: str,
) -> Tuple[Optional[str], Optional[str]]:
    """
    Возвращает id сущностей (entities) владельца диалога и агента.

    Субъект типа 'user' — сущность владельца диалога (Owner), 'agent' —
    сущность агента (Kaya); связь сущности с актором идёт через actor_id.
    """
    owner_entity_id: Optional[str] = None
    agent_entity_id: Optional[str] = None
    with psycopg.connect(**db_config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                "SELECT actor_id FROM dialogues.dialogues WHERE id = %s",
                (dialogue_id,),
            )
            dialog_row = cur.fetchone()
            owner_actor_id = (
                str(dialog_row["actor_id"])
                if dialog_row and dialog_row.get("actor_id")
                else None
            )
            cur.execute("SELECT id FROM users.actors WHERE type = 'system' LIMIT 1")
            actor_row = cur.fetchone()
            agent_actor_id = str(actor_row["id"]) if actor_row else None

            if owner_actor_id:
                cur.execute(
                    "SELECT id FROM semantic_memory.entities WHERE actor_id = %s LIMIT 1",
                    (owner_actor_id,),
                )
                row = cur.fetchone()
                owner_entity_id = str(row["id"]) if row else None
            if agent_actor_id:
                cur.execute(
                    "SELECT id FROM semantic_memory.entities WHERE actor_id = %s LIMIT 1",
                    (agent_actor_id,),
                )
                row = cur.fetchone()
                agent_entity_id = str(row["id"]) if row else None
    return owner_entity_id, agent_entity_id


def insert_raw_candidates(
    db_config: dict,
    candidates: List[Dict[str, Any]],
    dialogue_id: str,
    chunk_ord: int,
) -> List[str]:
    """
    Вставляет «сырых» кандидатов (без типа/класса) в semantic_memory.sm_row.

    Кодом сразу проставляются:
    - user_id — id автора сообщения-источника (актор пользователя или агента);
    - subject_kind — тип субъекта из закрытого списка (user/agent/third_party/none);
    - subject_entity_id — сущность справочника entities для user (Owner) и
      agent (Kaya); для third_party/none остаётся NULL до разрешения сущности.
    type_hint/knowledge_class заполняет воркер классификации.

    Args:
        candidates: список сырых кандидатов из extraction.derive_raw_candidate.
        dialogue_id: диалог-источник.
        chunk_ord: порядковый номер чанка извлечения.

    Returns:
        Список UUID вставленных кандидатов.
    """
    if not candidates:
        return []
    owner_entity_id, agent_entity_id = _load_subject_entity_ids(db_config, dialogue_id)
    ids: List[str] = []
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            for cand in candidates:
                subject_kind = str(cand.get("subject_kind") or "none")
                if subject_kind == "user":
                    subject_entity_id = owner_entity_id
                elif subject_kind == "agent":
                    subject_entity_id = agent_entity_id
                else:
                    subject_entity_id = None
                cur.execute(
                    """
                    INSERT INTO semantic_memory.sm_row (
                        source_type, dialog_id, messages_ids, user_id,
                        content, content_hash, quote, subject_kind, subject_entity_id,
                        is_direct, source_actor_type, chunk_ord, agent_version
                    ) VALUES (
                        %s::public.memory_source_type, %s, %s::uuid[],
                        %s, %s, %s, %s,
                        %s::public.memory_subject_kind, %s,
                        %s, %s, %s, %s
                    ) RETURNING id
                    """,
                    (
                        cand["source_type"],
                        dialogue_id,
                        cand.get("messages_ids") or [],
                        cand.get("user_id"),
                        cand["content"],
                        cand["content_hash"],
                        cand["quote"],
                        subject_kind,
                        subject_entity_id,
                        cand.get("is_direct"),
                        cand.get("source_actor_type"),
                        chunk_ord,
                        agent_version,
                    ),
                )
                row = cur.fetchone()
                if row is not None:
                    ids.append(str(row[0]))
            conn.commit()
    logger.debug("Inserted %d raw semantic memory candidate(s)", len(ids))
    return ids


def load_candidates_for_classification(db_config: dict, candidate_ids: List[str]) -> List[Dict[str, Any]]:
    """Загружает ещё не классифицированные текущие кандидаты по UUID."""
    if not candidate_ids:
        return []
    with psycopg.connect(**db_config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT id, content, subject_kind, is_direct, source_actor_type, dialog_id
                FROM semantic_memory.sm_row
                WHERE id = ANY(%s::uuid[])
                  AND is_current = true
                  AND classified_at IS NULL
                ORDER BY created_at ASC
                """,
                (candidate_ids,),
            )
            rows = cur.fetchall()
    return [dict(row) for row in rows]


def update_candidate_classification(
    db_config: dict,
    candidate_id: str,
    type_hint: str,
    knowledge_class: str,
    validity: str,
    confidence: float,
) -> None:
    """
    Проставляет тип/класс/валидность/достоверность и classified_at.

    user_id (автор) и subject_* уже заполнены кодом при вставке кандидата и
    классификатором не меняются.
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE semantic_memory.sm_row
                SET type_hint = %s,
                    knowledge_class = %s::public.memory_knowledge_class,
                    validity = %s::public.memory_validity,
                    confidence = %s,
                    classified_at = NOW()
                WHERE id = %s
                """,
                (type_hint, knowledge_class, validity, confidence, candidate_id),
            )
            conn.commit()


def delete_candidate(db_config: dict, candidate_id: str) -> None:
    """Удаляет сырого кандидата (отбракован source-правилами на классификации)."""
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM semantic_memory.sm_row WHERE id = %s", (candidate_id,))
            conn.commit()


def load_candidates_for_normalization(db_config: dict, candidate_ids: List[str]) -> List[Dict[str, Any]]:
    """
    Загружает ещё не нормализованные текущие версии кандидатов по их UUID.

    Возвращает id, content, content_hash и пол (gender) субъекта утверждения
    для правила рода при нормализации: субъект берётся из subject_entity_id
    (user → владелец диалога, agent → агент, иначе пол неизвестен).
    """
    if not candidate_ids:
        return []
    with psycopg.connect(**db_config) as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(
                """
                SELECT r.id, r.content, r.content_hash, r.user_id, a.gender
                FROM semantic_memory.sm_row r
                LEFT JOIN semantic_memory.entities e ON e.id = r.subject_entity_id
                LEFT JOIN users.actors a ON a.id = e.actor_id
                WHERE r.id = ANY(%s::uuid[])
                  AND r.is_current = true
                  AND r.classified_at IS NOT NULL
                  AND r.normalized_at IS NULL
                ORDER BY r.created_at ASC
                """,
                (candidate_ids,),
            )
            rows = cur.fetchall()
    return [dict(row) for row in rows]

def apply_normalization_noop(db_config: dict, candidate_id: str) -> None:
    """No-op нормализации: проставить normalized_at, версию не создавать."""
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE semantic_memory.sm_row
                SET normalized_at = NOW()
                WHERE id = %s
                """,
                (candidate_id,),
            )
            conn.commit()


def apply_normalization_new_version(
    db_config: dict,
    old_id: str,
    new_content: str,
    new_hash: str,
) -> Optional[str]:
    """
    Создаёт новую версию кандидата при реальном изменении content.

    В одной транзакции:
    1. INSERT новой строки (копия полей старой) с pass+1, is_current=true,
       replaces_row_id=old_id, новыми content/content_hash, normalized_at=NOW().
    2. UPDATE старой строки: is_current=false.

    Returns:
        UUID новой строки или None при отсутствии исходной.
    """
    with psycopg.connect(**db_config) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO semantic_memory.sm_row (
                    source_type, knowledge_class, dialog_id, messages_ids, user_id,
                    pass, is_current, replaces_row_id, taken_to_node,
                    content, content_hash, quote, type_hint, validity, confidence,
                    subject_kind, subject_entity_id, domain_id,
                    is_direct, source_actor_type, classified_at,
                    normalized_at, chunk_ord, agent_version
                )
                SELECT
                    source_type, knowledge_class, dialog_id, messages_ids, user_id,
                    pass + 1, true, id, false,
                    %s, %s, quote, type_hint, validity, confidence,
                    subject_kind, subject_entity_id, domain_id,
                    is_direct, source_actor_type, classified_at,
                    NOW(), chunk_ord, %s
                FROM semantic_memory.sm_row
                WHERE id = %s
                RETURNING id
                """,
                (new_content, new_hash, agent_version, old_id),
            )
            new_row = cur.fetchone()
            if new_row is None:
                conn.rollback()
                return None
            new_id = str(new_row[0])

            cur.execute(
                """
                UPDATE semantic_memory.sm_row
                SET is_current = false
                WHERE id = %s
                """,
                (old_id,),
            )
            conn.commit()
    return new_id



