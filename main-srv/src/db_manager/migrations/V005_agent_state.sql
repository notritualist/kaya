-- =============================================
-- Migration: V005_agent_state.sql
-- Version: V005
-- Description: Add agent state machine (off/sleep/active): state schema, lifecycle table with user traceability, task execution_mode and sleep inactivity setting.
-- =============================================

-- =============================================
-- 1. Схема для хранения данных состояний агента
-- =============================================
CREATE SCHEMA IF NOT EXISTS state;
COMMENT ON SCHEMA state IS 'Схема для хранения данных состояний агента (жизненный цикл off/sleep/active)';


-- =============================================
-- 2. ENUM-ы состояния агента (в схеме public — как остальные ENUM проекта)
-- =============================================
-- Макросостояния агента:
--   off   — агент выключен (процесс не запущен);
--   sleep — активных диалогов нет, система работает и выполняет фоновые задачи;
--   active — идёт диалог хотя бы с одним пользователем.
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'agent_state_type' AND typnamespace = 'public'::regnamespace) THEN
        CREATE TYPE public.agent_state_type AS ENUM (
            'off',
            'sleep',
            'active'
        );
    END IF;
END $$;

COMMENT ON TYPE public.agent_state_type IS 'Макросостояния агента: off – не запущен, sleep – сон (фоновые задачи), active – ведёт диалог';

-- Причины перехода между состояниями:
--   system_start       — агент запущен (старт процесса);
--   system_shutdown    — штатное выключение агента (переход в off);
--   system_restart     — восстановление после краша (закрытие повисшей записи);
--   user_message       — поступило сообщение пользователя (переход в active);
--   inactivity_timeout — нет активности диалогов дольше порога (переход в sleep);
--   manual             — ручной/принудительный перевод (на будущее).
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'lifecycle_change_reason' AND typnamespace = 'public'::regnamespace) THEN
        CREATE TYPE public.lifecycle_change_reason AS ENUM (
            'system_start',
            'system_shutdown',
            'system_restart',
            'user_message',
            'inactivity_timeout',
            'manual'
        );
    END IF;
END $$;

COMMENT ON TYPE public.lifecycle_change_reason IS 'Причина перехода состояния агента: system_start, system_shutdown, system_restart, user_message, inactivity_timeout, manual';

-- Режим выполнения типа задачи оркестратора:
--   sleep  — фоновая задача, выполняется только в состоянии sleep;
--   active — интерактивная задача (например ответ пользователю), выполняется только в состоянии active.
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'execution_mode' AND typnamespace = 'public'::regnamespace) THEN
        CREATE TYPE public.execution_mode AS ENUM (
            'sleep',
            'active'
        );
    END IF;
END $$;

COMMENT ON TYPE public.execution_mode IS 'Режим выполнения типа задачи оркестратора: sleep – только в сне, active – только в активном диалоге';


-- =============================================
-- 3. Таблица истории состояний агента (жизненный цикл)
-- =============================================
-- Текущее состояние агента = единственная запись с ended_at IS NULL
-- (это гарантирует частичный уникальный индекс lifecycle_active_global).
-- Если открытой записи нет — агент выключен (состояние off неявное).
CREATE TABLE IF NOT EXISTS state.agent_lifecycle (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    actor_id UUID REFERENCES users.actors(id) ON DELETE SET NULL,
    state_type public.agent_state_type NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at TIMESTAMPTZ,
    reason_change public.lifecycle_change_reason NOT NULL,
    agent_version TEXT NOT NULL DEFAULT 'unknown',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE state.agent_lifecycle IS 'История состояний агента off/sleep/active. Текущее состояние — запись с ended_at IS NULL.';
COMMENT ON COLUMN state.agent_lifecycle.id IS 'Уникальный идентификатор записи жизненного цикла (UUID)';
COMMENT ON COLUMN state.agent_lifecycle.actor_id IS 'Пользователь, чьё действие вызвало переход (заполняется для reason_change=user_message; NULL для системных переходов)';
COMMENT ON COLUMN state.agent_lifecycle.state_type IS 'Состояние агента: off – не запущен, sleep – фоновая работа, active – диалог';
COMMENT ON COLUMN state.agent_lifecycle.started_at IS 'Время начала состояния';
COMMENT ON COLUMN state.agent_lifecycle.ended_at IS 'Время окончания состояния (NULL – состояние является текущим)';
COMMENT ON COLUMN state.agent_lifecycle.reason_change IS 'Причина перехода в данное состояние (ENUM lifecycle_change_reason)';
COMMENT ON COLUMN state.agent_lifecycle.agent_version IS 'Версия агента глобально из pyproject.toml, на момент создания записи';
COMMENT ON COLUMN state.agent_lifecycle.created_at IS 'Дата и время создания записи';
COMMENT ON COLUMN state.agent_lifecycle.updated_at IS 'Дата и время последнего обновления записи (триггер)';

-- Гарантия единственной открытой записи lifecycle (единственного текущего состояния глобально).
CREATE UNIQUE INDEX IF NOT EXISTS lifecycle_active_global
    ON state.agent_lifecycle ((true))
    WHERE ended_at IS NULL;
COMMENT ON INDEX state.lifecycle_active_global IS 'Гарантирует единственную активную (текущую) запись lifecycle глобально (ended_at IS NULL)';

-- Индексы для выборок истории и трассировки:
CREATE INDEX IF NOT EXISTS idx_lifecycle_actor ON state.agent_lifecycle (actor_id);
CREATE INDEX IF NOT EXISTS idx_lifecycle_state_type ON state.agent_lifecycle (state_type);
CREATE INDEX IF NOT EXISTS idx_lifecycle_reason ON state.agent_lifecycle (reason_change);
CREATE INDEX IF NOT EXISTS idx_lifecycle_started ON state.agent_lifecycle (started_at DESC);
COMMENT ON INDEX state.idx_lifecycle_actor IS 'Поиск переходов, инициированных конкретным пользователем';
COMMENT ON INDEX state.idx_lifecycle_state_type IS 'Поиск/аналитика по типу состояния';
COMMENT ON INDEX state.idx_lifecycle_reason IS 'Поиск/аналитика по причине перехода';
COMMENT ON INDEX state.idx_lifecycle_started IS 'История состояний по времени начала (по убыванию)';

-- Триггер автообновления updated_at при изменении записи (например, при закрытии состояния).
DROP TRIGGER IF EXISTS trigger_agent_lifecycle_updated_at ON state.agent_lifecycle;
CREATE TRIGGER trigger_agent_lifecycle_updated_at
    BEFORE UPDATE ON state.agent_lifecycle
    FOR EACH ROW
    EXECUTE FUNCTION common.update_updated_at_column();


-- =============================================
-- 4. Режим выполнения у типов задач оркестратора
-- =============================================
ALTER TABLE orchestrator.task_types
    ADD COLUMN IF NOT EXISTS execution_mode public.execution_mode NOT NULL DEFAULT 'active';

COMMENT ON COLUMN orchestrator.task_types.execution_mode IS 'Режим выполнения типа задачи: sleep – только в состоянии сна (фон), active – только в активном диалоге (ответ пользователю)';

-- Стартовый маппинг уже существующих типов задач:
-- ответ пользователю — интерактивный (active), векторизации — фоновые (sleep).
UPDATE orchestrator.task_types
SET execution_mode = 'sleep'::public.execution_mode
WHERE type_name IN ('user_question_vectorize', 'user_answer_vectorize', 'prompts_vectorize');

UPDATE orchestrator.task_types
SET execution_mode = 'active'::public.execution_mode
WHERE type_name = 'user_answer_generation';


-- =============================================
-- 5. Константа времени неактивности для перехода в sleep
-- =============================================
-- Минуты неактивности всех диалогов, после которых агент переходит в sleep.
-- Читается модулем state_services.agent_state.get_sleep_after_minutes().
INSERT INTO settings.state (param_name, value_float, description) VALUES
('sleep_after_inactive_minutes', 15.0, 'Минуты неактивности всех диалогов, после которых агент переходит в sleep')
ON CONFLICT (param_name) DO NOTHING;
