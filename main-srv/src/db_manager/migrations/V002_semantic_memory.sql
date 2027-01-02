-- =============================================
-- Migration: V002_semantic_memory.sql
-- Version: V002
-- Description: Semantic memory phase 1 (extraction + classification + normalization): schema semantic_memory, candidate table sm_row, extraction log, dictionaries (node_types, domains, entities), settings.semantic_memory, task/step types and worker prompts.
-- =============================================
--
-- При пересоздании БД в DBeaver вручную удалите схему semantic_memory и ENUM-ы public.memory_*.
-- Порядок создания не менять: сначала ENUM-ы, затем таблицы, затем сиды и триггеры.

-- =============================================
-- 1. Схема семантической памяти
-- =============================================
CREATE SCHEMA IF NOT EXISTS semantic_memory;

COMMENT ON SCHEMA semantic_memory IS 'Схема семантической памяти агента: кандидаты (sm_row), журнал извлечения, справочники (domains, entities)';

-- =============================================
-- 2. ENUM-ы (закрытые списки)
-- =============================================
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'memory_knowledge_class' AND typnamespace = 'public'::regnamespace) THEN
        CREATE TYPE public.memory_knowledge_class AS ENUM ('user', 'agent', 'world');
    END IF;
END $$;
COMMENT ON TYPE public.memory_knowledge_class IS 'Класс знания семантической памяти: user — о пользователе, agent — об агенте, world — о мире';

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'memory_source_type' AND typnamespace = 'public'::regnamespace) THEN
        CREATE TYPE public.memory_source_type AS ENUM ('external', 'internal');
    END IF;
END $$;
COMMENT ON TYPE public.memory_source_type IS 'Тип источника кандидата: external — диалог/документ, internal — рефлексия агента';

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'memory_validity' AND typnamespace = 'public'::regnamespace) THEN
        CREATE TYPE public.memory_validity AS ENUM ('fact', 'hypothesis');
    END IF;
END $$;
COMMENT ON TYPE public.memory_validity IS 'Подтверждённость кандидата: fact — факт, hypothesis — гипотеза';

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'memory_subject_kind' AND typnamespace = 'public'::regnamespace) THEN
        CREATE TYPE public.memory_subject_kind AS ENUM ('user', 'agent', 'third_party', 'none');
    END IF;
END $$;
COMMENT ON TYPE public.memory_subject_kind IS 'Тип субъекта утверждения: user — пользователь, agent — агент и его система, third_party — третье лицо, none — объект/мир без лица';

-- =============================================
-- 3. Справочник типов узлов (node_types)
-- =============================================
-- Типы узлов/кандидатов — справочник (таблица), а не ENUM.
-- name — английский идентификатор (UNIQUE), description — описание на русском.
-- knowledge_class — класс знания типа (user/agent/world), по нему работают
-- правила источника и владельца в коде.
-- Поле sm_row.type_hint ссылается на node_types.name по внешнему ключу.
-- Всё, что есть в справочнике, участвует в классификации (отдельного флага нет).
CREATE TABLE IF NOT EXISTS semantic_memory.node_types (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    description TEXT,
    knowledge_class public.memory_knowledge_class NOT NULL,
    agent_version TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE semantic_memory.node_types IS 'Справочник типов узлов/кандидатов семантической памяти';
COMMENT ON COLUMN semantic_memory.node_types.id IS 'Уникальный идентификатор типа (UUID)';
COMMENT ON COLUMN semantic_memory.node_types.name IS 'Имя типа (английское, оно же идентификатор): fact, goal, task, idea, value, constraint, resource, world_fact, agent_fact';
COMMENT ON COLUMN semantic_memory.node_types.description IS 'Описание типа (русское)';
COMMENT ON COLUMN semantic_memory.node_types.knowledge_class IS 'Класс знания типа (user/agent/world): по нему работают правила источника и владельца';
COMMENT ON COLUMN semantic_memory.node_types.agent_version IS 'Версия агента глобально из pyproject.toml на момент создания записи';
COMMENT ON COLUMN semantic_memory.node_types.created_at IS 'Дата и время создания записи';

INSERT INTO semantic_memory.node_types (name, description, knowledge_class, agent_version) VALUES
    ('fact',       'Устойчивое утверждение: что есть, что было, что верно (пример: «работает программистом», «встреча в среду»)', 'user',  '0.2.0'),
    ('goal',       'Желаемое состояние или направление: чего хотят достичь (пример: «выучить Python», «навести порядок в делах»)', 'user',  '0.2.0'),
    ('task',       'Конкретное действие, шаг или поручение (пример: «сформулировать цели на год», «назвать агента»)',               'user',  '0.2.0'),
    ('idea',       'Замысел или предложение без обязательства (пример: «можно попробовать вести дневник»)',                        'user',  '0.2.0'),
    ('value',      'Приоритет или мотив: что важно, что ценят (пример: «важнее порядок в делах»)',                                  'user',  '0.2.0'),
    ('constraint', 'Ограничение: что нельзя, недоступно или невозможно (пример: «нет времени по вечерам»)',                        'user',  '0.2.0'),
    ('resource',   'Навык, инструмент, время или союзник, который помогает в делах (пример: «знает SQL»)',                          'user',  '0.2.0'),
    ('world_fact', 'Знание о мире: факты, явления, материалы (пример: «Москва — столица России»)',                                  'world', '0.2.0'),
    ('agent_fact', 'Всё об агенте и его системе: имя, персона, правила, ограничения, оценки поведения, возможности и компоненты (пример: «ассистент уклоняется от развития», «семантическая память ассистента»)', 'agent', '0.2.0')
ON CONFLICT (name) DO NOTHING;

-- =============================================
-- 4. Справочник доменов
-- =============================================
-- name — английский идентификатор (UNIQUE), description — описание на русском.
CREATE TABLE IF NOT EXISTS semantic_memory.domains (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    description TEXT,
    agent_version TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE semantic_memory.domains IS 'Плоский справочник тематических доменов семантической памяти';
COMMENT ON COLUMN semantic_memory.domains.id IS 'Уникальный идентификатор домена (UUID)';
COMMENT ON COLUMN semantic_memory.domains.name IS 'Имя домена (английское, оно же идентификатор): general, goals';
COMMENT ON COLUMN semantic_memory.domains.description IS 'Описание домена (русское)';
COMMENT ON COLUMN semantic_memory.domains.agent_version IS 'Версия агента глобально из pyproject.toml на момент создания записи';
COMMENT ON COLUMN semantic_memory.domains.created_at IS 'Дата и время создания записи';

INSERT INTO semantic_memory.domains (name, description, agent_version) VALUES
    ('general', 'Общий домен по умолчанию', '0.2.0'),
    ('goals', 'Домен целей, задач и мотивации пользователя', '0.2.0')
ON CONFLICT (name) DO NOTHING;

-- =============================================
-- 5. Справочник сущностей
-- =============================================
CREATE TABLE IF NOT EXISTS semantic_memory.entities (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('user', 'ai_agent', 'third_party', 'system')),
    actor_id UUID REFERENCES users.actors(id) ON DELETE SET NULL,
    agent_version TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE semantic_memory.entities IS 'Плоский справочник сущностей семантической памяти (пользователи, третьи лица, ИИ-агенты, включая Kaya)';
COMMENT ON COLUMN semantic_memory.entities.id IS 'Уникальный идентификатор сущности (UUID)';
COMMENT ON COLUMN semantic_memory.entities.name IS 'Каноническое имя сущности';
COMMENT ON COLUMN semantic_memory.entities.kind IS 'Вид сущности: user, ai_agent, third_party, system';
COMMENT ON COLUMN semantic_memory.entities.actor_id IS 'Ссылка на актора users.actors (если сущность соответствует актору диалога)';
COMMENT ON COLUMN semantic_memory.entities.agent_version IS 'Версия агента глобально из pyproject.toml на момент создания записи';
COMMENT ON COLUMN semantic_memory.entities.created_at IS 'Дата и время создания записи';

CREATE INDEX IF NOT EXISTS idx_entities_kind ON semantic_memory.entities (kind);
CREATE INDEX IF NOT EXISTS idx_entities_actor_id ON semantic_memory.entities (actor_id);

-- Начальные сущности: сама Kaya (системный актор) и владелец (owner).
DO $$
DECLARE
    v_system_actor_id UUID;
    v_owner_actor_id UUID;
BEGIN
    SELECT id INTO v_system_actor_id FROM users.actors WHERE type = 'system' LIMIT 1;
    SELECT id INTO v_owner_actor_id FROM users.actors WHERE type = 'owner' LIMIT 1;

    IF v_system_actor_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM semantic_memory.entities WHERE actor_id = v_system_actor_id
    ) THEN
        INSERT INTO semantic_memory.entities (name, kind, actor_id, agent_version)
        VALUES ('Kaya', 'ai_agent', v_system_actor_id, '0.2.0');
    END IF;

    IF v_owner_actor_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM semantic_memory.entities WHERE actor_id = v_owner_actor_id
    ) THEN
        INSERT INTO semantic_memory.entities (name, kind, actor_id, agent_version)
        VALUES ('Owner', 'user', v_owner_actor_id, '0.2.0');
    END IF;
END $$;

-- =============================================
-- 6. Кандидаты семантической памяти (sm_row)
-- =============================================
CREATE TABLE IF NOT EXISTS semantic_memory.sm_row (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    source_type public.memory_source_type NOT NULL DEFAULT 'external',
    knowledge_class public.memory_knowledge_class,
    dialog_id UUID REFERENCES dialogues.dialogues(id) ON DELETE CASCADE,
    messages_ids UUID[] NOT NULL DEFAULT '{}',
    user_id UUID REFERENCES users.actors(id) ON DELETE SET NULL,
    pass INTEGER NOT NULL DEFAULT 1,
    is_current BOOLEAN NOT NULL DEFAULT true,
    replaces_row_id UUID REFERENCES semantic_memory.sm_row(id) ON DELETE SET NULL,
    taken_to_node BOOLEAN NOT NULL DEFAULT false,
    node_id UUID,
    content TEXT NOT NULL,
    is_actual BOOLEAN NOT NULL DEFAULT false,
    content_hash TEXT NOT NULL,
    quote TEXT NOT NULL,
    type_hint TEXT REFERENCES semantic_memory.node_types(name),
    validity public.memory_validity NOT NULL DEFAULT 'fact',
    confidence NUMERIC(4,3) NOT NULL DEFAULT 0.500,
    subject_kind public.memory_subject_kind NOT NULL DEFAULT 'none',
    is_direct BOOLEAN,
    source_actor_type TEXT,
    subject_entity_id UUID REFERENCES semantic_memory.entities(id) ON DELETE SET NULL,
    domain_id UUID REFERENCES semantic_memory.domains(id) ON DELETE SET NULL,
    classified_at TIMESTAMPTZ,
    normalized_at TIMESTAMPTZ,
    match_kind TEXT,
    match_node_ids UUID[],
    dedup_checked_at TIMESTAMPTZ,
    embedded_at TIMESTAMPTZ,
    vector_point_id TEXT,
    chunk_ord INTEGER,
    agent_version TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ
);

COMMENT ON TABLE semantic_memory.sm_row IS 'Кандидаты семантической памяти (промежуточные утверждения до выноса в узлы)';
COMMENT ON COLUMN semantic_memory.sm_row.id IS 'Уникальный идентификатор кандидата (UUID)';
COMMENT ON COLUMN semantic_memory.sm_row.source_type IS 'Тип источника: external — диалог/документ, internal — рефлексия';
COMMENT ON COLUMN semantic_memory.sm_row.knowledge_class IS 'Класс знания: user, agent, world';
COMMENT ON COLUMN semantic_memory.sm_row.dialog_id IS 'Диалог-источник кандидата';
COMMENT ON COLUMN semantic_memory.sm_row.messages_ids IS 'UUID сообщений-источников, из которых извлечён кандидат';
COMMENT ON COLUMN semantic_memory.sm_row.user_id IS 'Автор информации (актор сообщения-источника: пользователь или агент), ставится кодом';
COMMENT ON COLUMN semantic_memory.sm_row.pass IS 'Номер версии строки (растёт при реальном изменении content)';
COMMENT ON COLUMN semantic_memory.sm_row.is_current IS 'Признак актуальной версии строки (true — текущая)';
COMMENT ON COLUMN semantic_memory.sm_row.replaces_row_id IS 'UUID строки, которую заменила эта версия';
COMMENT ON COLUMN semantic_memory.sm_row.taken_to_node IS 'Признак выноса кандидата в узел';
COMMENT ON COLUMN semantic_memory.sm_row.node_id IS 'UUID узла, в который вынесен кандидат (заполняется воркером выноса)';
COMMENT ON COLUMN semantic_memory.sm_row.content IS 'Суть утверждения (самодостаточная, ограничена по токенам)';
COMMENT ON COLUMN semantic_memory.sm_row.is_actual IS 'Подтверждение пользователя: true — кандидат проверен; только подтверждённые идут в векторизацию, дедуп и узлы';
COMMENT ON COLUMN semantic_memory.sm_row.content_hash IS 'Хеш content — первый уровень дедупа';
COMMENT ON COLUMN semantic_memory.sm_row.quote IS 'Дословная цитата-источник (проверена кодом как подстрока)';
COMMENT ON COLUMN semantic_memory.sm_row.type_hint IS 'Подсказка типа узла (внешний ключ на справочник semantic_memory.node_types.name)';
COMMENT ON COLUMN semantic_memory.sm_row.validity IS 'Подтверждённость: fact или hypothesis (ставится правилом по источнику)';
COMMENT ON COLUMN semantic_memory.sm_row.confidence IS 'Достоверность (ставится кодом по правилам источника)';
COMMENT ON COLUMN semantic_memory.sm_row.subject_kind IS 'Тип субъекта утверждения (user/agent/third_party/none): модель выбирает из закрытого списка, код проверяет';
COMMENT ON COLUMN semantic_memory.sm_row.is_direct IS 'Прямое утверждение говорящего (true) или вывод по косвенным признакам (false)';
COMMENT ON COLUMN semantic_memory.sm_row.source_actor_type IS 'Тип актора сообщения-источника (owner/user/system/...); system — реплика агента';
COMMENT ON COLUMN semantic_memory.sm_row.classified_at IS 'Время классификации типа узла (NULL — ещё не классифицирован)';
COMMENT ON COLUMN semantic_memory.sm_row.subject_entity_id IS 'Сущность-субъект из справочника entities: Owner для user, Kaya для agent (third_party/none — NULL до разрешения сущности)';
COMMENT ON COLUMN semantic_memory.sm_row.domain_id IS 'Домен (заполняется воркером разрешения домена)';
COMMENT ON COLUMN semantic_memory.sm_row.normalized_at IS 'Время прохождения нормализации (NULL — ещё не нормализован)';
COMMENT ON COLUMN semantic_memory.sm_row.match_kind IS 'Вердикт дедупа (заполняется воркером дедупа)';
COMMENT ON COLUMN semantic_memory.sm_row.match_node_ids IS 'UUID узлов-кандидатов на склейку (дедуп)';
COMMENT ON COLUMN semantic_memory.sm_row.dedup_checked_at IS 'Время прохождения дедупа';
COMMENT ON COLUMN semantic_memory.sm_row.embedded_at IS 'Время построения вектора content';
COMMENT ON COLUMN semantic_memory.sm_row.vector_point_id IS 'ID точки в векторной БД (Qdrant)';
COMMENT ON COLUMN semantic_memory.sm_row.chunk_ord IS 'Порядковый номер чанка извлечения';
COMMENT ON COLUMN semantic_memory.sm_row.agent_version IS 'Версия агента глобально из pyproject.toml на момент создания записи';
COMMENT ON COLUMN semantic_memory.sm_row.created_at IS 'Дата и время создания кандидата';
COMMENT ON COLUMN semantic_memory.sm_row.updated_at IS 'Дата и время последнего обновления (триггер)';

CREATE INDEX IF NOT EXISTS idx_sm_row_pending ON semantic_memory.sm_row (is_current, taken_to_node);
CREATE INDEX IF NOT EXISTS idx_sm_row_content_hash ON semantic_memory.sm_row (content_hash);
CREATE INDEX IF NOT EXISTS idx_sm_row_dialog ON semantic_memory.sm_row (dialog_id);
CREATE INDEX IF NOT EXISTS idx_sm_row_user ON semantic_memory.sm_row (user_id);
CREATE INDEX IF NOT EXISTS idx_sm_row_knowledge_class ON semantic_memory.sm_row (knowledge_class);
CREATE INDEX IF NOT EXISTS idx_sm_row_type_hint ON semantic_memory.sm_row (type_hint);
CREATE INDEX IF NOT EXISTS idx_sm_row_normalized ON semantic_memory.sm_row (is_current, normalized_at);
CREATE INDEX IF NOT EXISTS idx_sm_row_unclassified ON semantic_memory.sm_row (dialog_id) WHERE classified_at IS NULL AND is_current = true;

DROP TRIGGER IF EXISTS trg_sm_row_update_updated_at ON semantic_memory.sm_row;
CREATE TRIGGER trg_sm_row_update_updated_at
    BEFORE UPDATE ON semantic_memory.sm_row
    FOR EACH ROW
    EXECUTE FUNCTION common.update_updated_at_column();

-- =============================================
-- 7. Журнал извлечения (защита от повторного извлечения)
-- =============================================
CREATE TABLE IF NOT EXISTS semantic_memory.sm_extraction_log (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    message_id UUID NOT NULL UNIQUE REFERENCES dialogues.row_messages(id) ON DELETE CASCADE,
    dialogue_id UUID REFERENCES dialogues.dialogues(id) ON DELETE CASCADE,
    attempts INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'refused')),
    refuse_reason TEXT,
    last_error TEXT,
    agent_version TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ
);

COMMENT ON TABLE semantic_memory.sm_extraction_log IS 'Журнал извлечения семантической памяти. Уникальность message_id защищает от повторного извлечения';
COMMENT ON COLUMN semantic_memory.sm_extraction_log.message_id IS 'UUID сообщения dialogues.row_messages (уникальный: одно сообщение извлекается один раз)';
COMMENT ON COLUMN semantic_memory.sm_extraction_log.dialogue_id IS 'Диалог, к которому относится сообщение';
COMMENT ON COLUMN semantic_memory.sm_extraction_log.attempts IS 'Число попыток извлечения сообщения';
COMMENT ON COLUMN semantic_memory.sm_extraction_log.status IS 'Статус: pending — в работе, done — извлечено, refused — отказ (дальше не извлекается)';
COMMENT ON COLUMN semantic_memory.sm_extraction_log.refuse_reason IS 'Причина отказа от извлечения (при status=refused)';
COMMENT ON COLUMN semantic_memory.sm_extraction_log.last_error IS 'Текст последней ошибки обработки сообщения';
COMMENT ON COLUMN semantic_memory.sm_extraction_log.agent_version IS 'Версия агента глобально из pyproject.toml на момент записи';
COMMENT ON COLUMN semantic_memory.sm_extraction_log.created_at IS 'Дата и время создания записи';
COMMENT ON COLUMN semantic_memory.sm_extraction_log.updated_at IS 'Дата и время последнего обновления (триггер)';

CREATE INDEX IF NOT EXISTS idx_sm_extraction_log_dialog ON semantic_memory.sm_extraction_log (dialogue_id);
CREATE INDEX IF NOT EXISTS idx_sm_extraction_log_status ON semantic_memory.sm_extraction_log (status);

DROP TRIGGER IF EXISTS trg_sm_extraction_log_update_updated_at ON semantic_memory.sm_extraction_log;
CREATE TRIGGER trg_sm_extraction_log_update_updated_at
    BEFORE UPDATE ON semantic_memory.sm_extraction_log
    FOR EACH ROW
    EXECUTE FUNCTION common.update_updated_at_column();

-- =============================================
-- 8. Настройки семантической памяти (settings.semantic_memory)
-- =============================================
CREATE TABLE IF NOT EXISTS settings.semantic_memory (
    id UUID NOT NULL DEFAULT gen_random_uuid() PRIMARY KEY,
    param_name TEXT NOT NULL UNIQUE,
    value_float FLOAT,
    value_int INTEGER,
    value_text TEXT,
    value_boolean BOOLEAN,
    description TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE settings.semantic_memory IS 'Настройки семантической памяти (потолки токенов за одну крутку воркеров)';
COMMENT ON COLUMN settings.semantic_memory.id IS 'Уникальный идентификатор настройки (UUID)';
COMMENT ON COLUMN settings.semantic_memory.param_name IS 'Имя параметра (уникальное, например: max_extraction_tokens)';
COMMENT ON COLUMN settings.semantic_memory.value_float IS 'Значение параметра в формате FLOAT (если применимо)';
COMMENT ON COLUMN settings.semantic_memory.value_int IS 'Значение параметра в формате INTEGER (если применимо)';
COMMENT ON COLUMN settings.semantic_memory.value_text IS 'Значение параметра в формате TEXT (если применимо)';
COMMENT ON COLUMN settings.semantic_memory.value_boolean IS 'Значение параметра в формате BOOLEAN (если применимо)';
COMMENT ON COLUMN settings.semantic_memory.description IS 'Человекочитаемое однозначное описание параметра';
COMMENT ON COLUMN settings.semantic_memory.updated_at IS 'Дата и время последнего обновления настройки';

CREATE INDEX IF NOT EXISTS idx_settings_semantic_memory_param_name ON settings.semantic_memory (param_name);
CREATE INDEX IF NOT EXISTS idx_settings_semantic_memory_updated_at ON settings.semantic_memory (updated_at);

INSERT INTO settings.semantic_memory (param_name, value_int, description) VALUES
('max_extraction_tokens', 1200,
 'Предельная суммарная длина извлекаемых сообщений за одну крутку воркера извлечения, в токенах. Воркер сам делит сообщения на части в пределах этого потолка.')
ON CONFLICT (param_name) DO NOTHING;

INSERT INTO settings.semantic_memory (param_name, value_int, description) VALUES
('max_normalization_tokens', 4096,
 'Предельная суммарная длина содержимого кандидатов, нормализуемых за одну крутку воркера нормализации, в токенах. Воркер сам делит кандидатов на части в пределах этого потолка.')
ON CONFLICT (param_name) DO NOTHING;

INSERT INTO settings.semantic_memory (param_name, value_int, description) VALUES
('max_content_tokens', 500,
 'Предельная длина поля content одного кандидата, в токенах.')
ON CONFLICT (param_name) DO NOTHING;

DROP TRIGGER IF EXISTS trg_settings_semantic_memory_update ON settings.semantic_memory;
CREATE TRIGGER trg_settings_semantic_memory_update
    BEFORE UPDATE ON settings.semantic_memory
    FOR EACH ROW
    EXECUTE FUNCTION common.update_updated_at_column();

-- =============================================
-- 9. Типы задач и шагов оркестратора (только режим сна)
-- =============================================
INSERT INTO orchestrator.task_types (type_name, description, execution_mode)
VALUES
    ('semantic_extraction', 'Извлечение кандидатов семантической памяти из сообщений диалога', 'sleep'::public.execution_mode),
    ('semantic_classify', 'Классификация кандидатов семантической памяти по 9 типам', 'sleep'::public.execution_mode),
    ('semantic_normalization', 'Нормализация кандидатов семантической памяти', 'sleep'::public.execution_mode)
ON CONFLICT (type_name) DO NOTHING;

INSERT INTO orchestrator.step_types (step_name, description, agent_version)
VALUES
    ('semantic_extraction', 'Извлечение кандидатов семантической памяти', '0.2.0'),
    ('semantic_classify', 'Классификация кандидатов семантической памяти по 9 типам', '0.2.0'),
    ('semantic_normalization', 'Нормализация кандидатов семантической памяти', '0.2.0')
ON CONFLICT (step_name) DO NOTHING;

-- =============================================
-- 10. Промпты воркеров семантической памяти
-- =============================================
-- Промпт извлечения (semantic_memory_extract). Полные параметры генерации, даже если нулевые.
DO $$
DECLARE
    v_destination_id UUID;
    v_creator_id UUID;
BEGIN
    SELECT id INTO v_destination_id FROM orchestrator.prompt_destinations WHERE name = 'internal_logic';
    SELECT id INTO v_creator_id FROM users.actors WHERE type = 'owner' LIMIT 1;

    IF v_destination_id IS NULL THEN
        RAISE EXCEPTION 'Назначение "internal_logic" не найдено в таблице prompt_destinations';
    END IF;
    IF v_creator_id IS NULL THEN
        RAISE EXCEPTION 'Создатель с типом "owner" не найден в таблице actors';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM orchestrator.prompts WHERE name = 'semantic_memory_extract' AND version = '0.1.0'
    ) THEN
        INSERT INTO orchestrator.prompts (
            version, name, description, type, destination_id, text, params,
            prompt_effectiveness, status, created_by, change_reason, agent_version, created_at
        ) VALUES (
            '0.1.0',
            'semantic_memory_extract',
            'Воркер извлечения семантической памяти: плоские кандидаты из фрагмента диалога',
            'internal'::public.prompt_type,
            v_destination_id,
            $prompt$Ты — модуль извлечения семантической памяти. На вход подаётся фрагмент диалога с заголовком контекста. Извлеки самостоятельные утверждения как плоский список пунктов.

Формат ответа (строго): JSON без пояснений и без markdown-разметки:
{"items": [{"content": "...", "quote": "...", "subject": "user|agent|third_party|none", "is_direct": true}]}
Если извлекать нечего — верни {"items": []}.

Правила:
1. Извлекай только то, что прямо подтверждено текстом. Ничего не выдумывай и не добавляй своих энциклопедических знаний — content только из текста/цитаты.
2. Один пункт — одно самостоятельное утверждение.
3. quote — дословная подстрока из текста сообщений (символ в символ, без перестановок). Если не можешь найти точную цитату — не создавай пункт.
4. content — краткая самодостаточная суть утверждения (не длиннее 40 слов), на языке диалога, без ссылок на «он сказал». Пиши естественно, без канцелярита («Требуется…», «Осуществляется…») и без слов «Пользователь», «Ассистент»: субъект передаётся отдельным полем subject. Анафоры («это», «он», «она») раскрывай по тексту диалога.
5. subject — строго одно из значений: user (говорящий пользователь: «я», «меня», «мне», «мой»); agent (ассистент и его система: «ты», «тебя», «твой», его поведение, память, возможности, оценки его работы); third_party (другой человек или организация); none (объект, явление или мир без лица).
6. is_direct — true для прямого утверждения говорящего о себе или о мире, false для вывода по косвенным признакам.
7. Анти-эхо: НЕ извлекай самоописание ассистента (его правила, персона, инструкции). Высказывания пользователя об агенте извлекай (subject=agent).
8. Не извлекай приветствия, светскую беседу, вопросы без утверждения и мета-комментарии.$prompt$,
            $params${
                "model_name": "Qwen3.5-9B-UD-Q4_K_XL.gguf",
                "temperature": 0.6,
                "top_p": 0.9,
                "top_k": 20,
                "min_p": 0,
                "max_tokens": 16094,
                "presence_penalty": 0.5,
                "repetition_penalty": 1.0,
                "frequency_penalty": 0.1,
                "stop": ["<|im_end|>"],
                "chat_template_kwargs": {"enable_thinking": true}
            }$params$::jsonb,
            '{}'::jsonb,
            'testing'::public.prompt_status,
            v_creator_id,
            'Первый вариант промпта извлечения семантической памяти (фаза 1)',
            '0.2.0',
            now()
        );
    END IF;
END $$;

-- Промпт нормализации (semantic_memory_normalize). Полные параметры генерации, даже если нулевые.
DO $$
DECLARE
    v_destination_id UUID;
    v_creator_id UUID;
BEGIN
    SELECT id INTO v_destination_id FROM orchestrator.prompt_destinations WHERE name = 'internal_logic';
    SELECT id INTO v_creator_id FROM users.actors WHERE type = 'owner' LIMIT 1;

    IF v_destination_id IS NULL THEN
        RAISE EXCEPTION 'Назначение "internal_logic" не найдено в таблице prompt_destinations';
    END IF;
    IF v_creator_id IS NULL THEN
        RAISE EXCEPTION 'Создатель с типом "owner" не найден в таблице actors';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM orchestrator.prompts WHERE name = 'semantic_memory_normalize' AND version = '0.1.0'
    ) THEN
        INSERT INTO orchestrator.prompts (
            version, name, description, type, destination_id, text, params,
            prompt_effectiveness, status, created_by, change_reason, agent_version, created_at
        ) VALUES (
            '0.1.0',
            'semantic_memory_normalize',
            'Воркер нормализации семантической памяти: правка орфографии и пунктуации content без смены смысла',
            'internal'::public.prompt_type,
            v_destination_id,
            $prompt$Ты — модуль нормализации семантической памяти. На вход подаётся JSON со списком кандидатов. Ты исправляешь орфографию, пунктуацию и регистр в поле content, не меняя смысл.

Правила:
1. Сохраняй смысл, числа, даты, имена собственные и полярность отрицаний (не, ни, нет, нельзя) без изменений.
2. Не добавляй и не удаляй факты.
3. Поле quote неприкосновенно: оно не входит в твой вход и не меняется.
4. Если content уже корректен — верни его без изменений.
5. Правило рода: если у элемента указан gender (male или female), согласуй глаголы прошедшего времени в content с родом субъекта. Если gender пуст или unknown — не меняй форму рода.
6. Верни ТОЛЬКО JSON без пояснений и без markdown-разметки в формате:
{"items": [{"id": "<id>", "content": "<нормализованный content>"}]}
Сохрани все переданные id без изменений и в том же порядке.$prompt$,
            $params${
                "model_name": "Qwen3.5-9B-UD-Q4_K_XL.gguf",
                "temperature": 0.6,
                "top_p": 0.8,
                "top_k": 20,
                "min_p": 0,
                "max_tokens": 12000,
                "presence_penalty": 1.5,
                "repetition_penalty": 1.0,
                "frequency_penalty": 0.0,
                "stop": ["<|im_end|>"],
                "chat_template_kwargs": {"enable_thinking": false}
            }$params$::jsonb,
            '{}'::jsonb,
            'testing'::public.prompt_status,
            v_creator_id,
            'Первый вариант промпта нормализации семантической памяти (фаза 1)',
            '0.2.0',
            now()
        );
    END IF;
END $$;


-- Промпт классификации (semantic_memory_classify). Без CoT (enable_thinking false).
-- Список типов подставляется кодом из справочника node_types через
-- плейсхолдеры {{type_list}} (имена через запятую) и {{types}} (строки «- name — description»).
DO $$
DECLARE
    v_destination_id UUID;
    v_creator_id UUID;
BEGIN
    SELECT id INTO v_destination_id FROM orchestrator.prompt_destinations WHERE name = 'internal_logic';
    SELECT id INTO v_creator_id FROM users.actors WHERE type = 'owner' LIMIT 1;

    IF v_destination_id IS NULL THEN
        RAISE EXCEPTION 'Назначение "internal_logic" не найдено в таблице prompt_destinations';
    END IF;
    IF v_creator_id IS NULL THEN
        RAISE EXCEPTION 'Создатель с типом "owner" не найден в таблице actors';
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM orchestrator.prompts WHERE name = 'semantic_memory_classify' AND version = '0.1.0'
    ) THEN
        INSERT INTO orchestrator.prompts (
            version, name, description, type, destination_id, text, params,
            prompt_effectiveness, status, created_by, change_reason, agent_version, created_at
        ) VALUES (
            '0.1.0',
            'semantic_memory_classify',
            'Воркер классификации семантической памяти: тип узла из справочника (без CoT)',
            'internal'::public.prompt_type,
            v_destination_id,
            $prompt$Ты — классификатор знаний семантической памяти. На вход подаётся JSON со списком пунктов: id, content и subject (тип субъекта). Для каждого пункта определи ровно один тип из списка.

Формат ответа (строго): JSON без пояснений и без markdown-разметки:
{"items": [{"id": "...", "type": "..."}]}
type — строго одно из: {{type_list}}.

Типы:
{{types}}

Правила:
- Один тип на пункт, строго из списка.
- Всё о пользователе (subject=user): его факты, цели, задачи, идеи, ценности, ограничения, ресурсы.
- Всё об агенте и его системе (обращения «ты/тебя/твой», оценки его поведения, его память, возможности, компоненты) — agent_fact, не task и не constraint.
- Не путай: конкретный шаг/действие — task; желаемое состояние/направление — goal; важность/приоритет/мотив — value.
- Сохрани все переданные id без изменений и в том же порядке.

Примеры:
«Сформулировать цели на год.» → task
«Хочет навести порядок в делах.» → goal
«Порядок в делах важнее скорости.» → value
«Ассистента предложено назвать Сашей.» → agent_fact$prompt$,
            $params${
                "model_name": "Qwen3.5-9B-UD-Q4_K_XL.gguf",
                "temperature": 0.6,
                "top_p": 0.8,
                "top_k": 20,
                "min_p": 0,
                "max_tokens": 4096,
                "presence_penalty": 1.5,
                "repetition_penalty": 1.0,
                "frequency_penalty": 0.0,
                "stop": ["<|im_end|>"],
                "chat_template_kwargs": {"enable_thinking": false},
                "enable_thinking": false,
                "seed": 0
            }$params$::jsonb,
            '{}'::jsonb,
            'testing'::public.prompt_status,
            v_creator_id,
            'Классификатор 9 типов семантической памяти (фаза 1)',
            '0.2.0',
            now()
        );
    END IF;
END $$;
