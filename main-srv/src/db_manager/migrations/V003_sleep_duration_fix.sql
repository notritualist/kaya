-- =============================================
-- Migration: V003_sleep_duration_fix.sql
-- Version: V003
-- Description: Fix sleep_duration (mm.ss), closed_at and updated_at of sessions, drop the updated_at trigger
-- =============================================

-- 1. Снимаем триггер автоматического updated_at с users.sessions.
--    Функция common.update_updated_at_column() писала updated_at = now() при ЛЮБОМ
--    UPDATE (закрытие сессии, миграции и т.п.), из-за чего updated_at переставал быть
--    «меткой времени последнего сообщения» и совпадал с closed_at.
--    Теперь updated_at обновляется только явно: SessionManager.update_activity()
--    при каждом новом сообщении пользователя.
DROP TRIGGER IF EXISTS trg_sessions_update_updated_at ON users.sessions;

-- 2. Уточняем closed_at для сессий, закрытых при перезапуске агента (reason='system_restart').
--    Раньше closed_at выставлялся как NOW() в момент старта агента, из-за чего
--    простой (sleep_duration) следующей сессии считался от момента перезапуска,
--    а не от реального окончания предыдущей сессии.
--    Реальное окончание сессии — её последняя активность: максимум из времени
--    создания сессии, времени последнего сообщения и времени последней
--    активности её диалогов.
WITH session_activity AS (
    SELECT
        s.id,
        GREATEST(
            s.created_at,
            COALESCE((
                SELECT MAX(m.timestamp)
                FROM dialogues.row_messages m
                JOIN dialogues.dialogues d ON d.id = m.dialogue_id
                WHERE d.session_id = s.id
            ), s.created_at),
            COALESCE((
                SELECT MAX(d2.last_activity_at)
                FROM dialogues.dialogues d2
                WHERE d2.session_id = s.id
            ), s.created_at)
        ) AS real_end
    FROM users.sessions s
    WHERE s.reason = 'system_restart'::session_close_reason
)
UPDATE users.sessions s
SET closed_at = a.real_end
FROM session_activity a
WHERE s.id = a.id
  AND s.closed_at IS DISTINCT FROM a.real_end;

-- 3. Восстанавливаем updated_at: это метка времени последнего сообщения сессии
--    (если сообщений не было — время создания сессии).
UPDATE users.sessions s
SET updated_at = a.last_message_at
FROM (
    SELECT
        s2.id,
        COALESCE((
            SELECT MAX(m.timestamp)
            FROM dialogues.row_messages m
            JOIN dialogues.dialogues d ON d.id = m.dialogue_id
            WHERE d.session_id = s2.id
        ), s2.created_at) AS last_message_at
    FROM users.sessions s2
) a
WHERE s.id = a.id
  AND s.updated_at IS DISTINCT FROM a.last_message_at;

-- 4. Пересчитываем sleep_duration в формате «минуты.секунды» (mm.ss):
--    целая часть — минуты, две цифры после точки — секунды (3.16 = 3 мин 16 с).
--    Простой = начало текущей сессии минус окончание предыдущей сессии того же актора.
--    Микросекунды у меток отбрасываем (date_trunc), чтобы значение точно совпадало
--    с разницей видимых в БД времён.
WITH session_ends AS (
    SELECT
        s.id,
        s.actor_id,
        s.created_at,
        COALESCE(s.closed_at, s.created_at) AS session_end
    FROM users.sessions s
),
calc AS (
    SELECT
        e.id,
        date_trunc('second', e.created_at) AS created_at,
        date_trunc('second', LAG(e.session_end) OVER (
            PARTITION BY e.actor_id ORDER BY e.created_at, e.id
        )) AS prev_end
    FROM session_ends e
),
secs AS (
    SELECT
        c.id,
        GREATEST(EXTRACT(EPOCH FROM (c.created_at - c.prev_end)), 0)::bigint AS total_seconds
    FROM calc c
    WHERE c.prev_end IS NOT NULL
),
converted AS (
    SELECT
        sc.id,
        (FLOOR(sc.total_seconds / 60.0) + (sc.total_seconds % 60) / 100.0)::double precision AS mm_ss
    FROM secs sc
)
UPDATE users.sessions s
SET sleep_duration = c.mm_ss
FROM converted c
WHERE s.id = c.id
  AND s.sleep_duration IS DISTINCT FROM c.mm_ss;

-- 5. Комментарий к колонке в новых единицах измерения.
COMMENT ON COLUMN users.sessions.sleep_duration IS 'Длительность простоя актора между предыдущей и текущей сессией в формате «минуты.секунды» (mm.ss): целая часть — минуты, две цифры после точки — секунды (например, 3.16 = 3 мин 16 с, 1445.34 = 1445 мин 34 с). NULL, если предыдущей сессии не было.';

