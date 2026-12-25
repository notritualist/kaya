-- =============================================
-- Migration: V004_llm_metrics.sql
-- Version: V004
-- Description: Unify LLM metrics in metrics.llm_metrics: rename table, add ENUM source/finish_reason, provider, external_request_id, usage_extra, filter indexes; drop redundant llm_artifacts.reasoning_id
-- =============================================

-- 1. Переименовываем таблицу: теперь она хранит метрики запросов и к локальному
--    llama-server (local-api), и к внешним облачным LLM API (external-api).
--    Внешние ключи (metrics.llm_artifacts, orchestrator.orchestrator_steps)
--    ссылаются на таблицу по её внутреннему идентификатору (OID), поэтому
--    переименование таблицы их не ломает.
ALTER TABLE metrics.llm_internal RENAME TO llm_metrics;

-- 2. Переименовываем PK, индексы и внешние ключи под новое имя таблицы,
--    чтобы имена объектов в схеме были актуальными (без "internal").
--    Примечание: переименование индекса первичного ключа автоматически
--    переименовывает и сам PRIMARY KEY constraint.
ALTER INDEX metrics.llm_internal_pkey RENAME TO llm_metrics_pkey;
ALTER INDEX metrics.idx_llm_internal_orchestrator_step RENAME TO idx_llm_metrics_orchestrator_step;
ALTER INDEX metrics.idx_llm_internal_prompt_id RENAME TO idx_llm_metrics_prompt_id;
ALTER INDEX metrics.idx_llm_internal_model RENAME TO idx_llm_metrics_model;
ALTER INDEX metrics.idx_llm_internal_host RENAME TO idx_llm_metrics_host;
ALTER INDEX metrics.idx_llm_internal_predicted_per_second RENAME TO idx_llm_metrics_predicted_per_second;
ALTER INDEX metrics.idx_llm_internal_error_status RENAME TO idx_llm_metrics_error_status;
ALTER INDEX metrics.idx_llm_internal_agent_version RENAME TO idx_llm_metrics_agent_version;
ALTER INDEX metrics.idx_llm_internal_timestamp RENAME TO idx_llm_metrics_timestamp;

ALTER TABLE metrics.llm_metrics RENAME CONSTRAINT llm_internal_orchestrator_step_id_fkey TO llm_metrics_orchestrator_step_id_fkey;
ALTER TABLE metrics.llm_metrics RENAME CONSTRAINT llm_internal_prompt_id_fkey TO llm_metrics_prompt_id_fkey;

-- 3. Строгие перечисления (ENUM) для источника запроса и причины завершения.
--    Типы создаём в схеме public (как остальные ENUM проекта: prompt_type,
--    reasoning_content_type, task_status и т.д.).
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'llm_source') THEN
        CREATE TYPE public.llm_source AS ENUM ('local-api', 'external-api');
    END IF;
END $$;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'llm_finish_reason') THEN
        CREATE TYPE public.llm_finish_reason AS ENUM (
            'stop',
            'length',
            'tool_calls',
            'content_filter',
            'function_call',
            'insufficient_system_resource'
        );
    END IF;
END $$;

-- 4. Новые колонки для разделения локальных и внешних LLM-запросов:
--    source              — источник запроса (ENUM llm_source: local-api | external-api)
--    provider            — имя провайдера из model_routing.yaml
--    finish_reason       — причина завершения генерации (ENUM llm_finish_reason)
--    external_request_id — id запроса, который вернул LLM-сервер/API (поле id ответа)
--    usage_extra         — доп. поля ответа, не разложенные по колонкам (JSONB)
ALTER TABLE metrics.llm_metrics
    ADD COLUMN source public.llm_source NOT NULL DEFAULT 'local-api',
    ADD COLUMN provider TEXT,
    ADD COLUMN finish_reason public.llm_finish_reason,
    ADD COLUMN external_request_id TEXT,
    ADD COLUMN usage_extra JSONB;

-- 5. Актуальные комментарии к таблице и колонкам.
COMMENT ON TABLE metrics.llm_metrics IS 'Таблица метрик LLM-запросов (локальные и внешние API). Содержит технические параметры генерации, провайдера и расход токенов.';

COMMENT ON COLUMN metrics.llm_metrics.id IS 'Уникальный идентификатор операции LLM.';
COMMENT ON COLUMN metrics.llm_metrics.host IS 'Хост, с которого выполнен запрос (имя машины агента).';
COMMENT ON COLUMN metrics.llm_metrics.orchestrator_step_id IS 'Внешний ключ на шаг оркестратора. Ссылка на процесс, инициировавший LLM запрос.';
COMMENT ON COLUMN metrics.llm_metrics.orchestrator_step_name IS 'Описание типа шага оркестратора (из orchestrator.step_types.step_name).';
COMMENT ON COLUMN metrics.llm_metrics.prompt_id IS 'Внешний ключ на использованный промпт.';
COMMENT ON COLUMN metrics.llm_metrics.param IS 'Параметры генерации в формате JSON (temperature, top_p, top_k, max_tokens и др)';
COMMENT ON COLUMN metrics.llm_metrics.model IS 'Фактическое имя использованной модели (для local-api — имя файла gguf, для external-api — имя модели API).';
COMMENT ON COLUMN metrics.llm_metrics.cache_n IS 'Сколько токенов промпта взято из кэша: для local-api — KV-кэш llama-server, для external-api — cached_tokens из usage (если API его вернул).';
COMMENT ON COLUMN metrics.llm_metrics.prompt_tokens IS 'Количество токенов в промпте (входные данные)';
COMMENT ON COLUMN metrics.llm_metrics.completion_tokens IS 'Количество токенов, сгенерированных моделью в ответе';
COMMENT ON COLUMN metrics.llm_metrics.total_tokens IS 'Общее количество токенов, обработанных за этот запрос';
COMMENT ON COLUMN metrics.llm_metrics.host_nctx IS 'Размер контекста (n_ctx) модели: для local-api — из конфига провайдера, для external-api — из конфига модели, если известен.';
COMMENT ON COLUMN metrics.llm_metrics.prompt_ms IS 'Время в миллисекундах на обработку промпта (только local-api; для external-api — NULL)';
COMMENT ON COLUMN metrics.llm_metrics.prompt_per_token_ms IS 'Среднее время обработки одного токена промпта в миллисекундах (только local-api)';
COMMENT ON COLUMN metrics.llm_metrics.prompt_per_second IS 'Средняя скорость обработки токенов промпта в секунду (только local-api)';
COMMENT ON COLUMN metrics.llm_metrics.predicted_per_second IS 'Средняя скорость декодирования токенов ответа (т/с). Только local-api; для external-api — NULL (внешний API не отдаёт скорость декодирования).';
COMMENT ON COLUMN metrics.llm_metrics.resp_time IS 'Общее время генерации ответа в секундах';
COMMENT ON COLUMN metrics.llm_metrics.net_latency IS 'Задержка сети при выполнении запроса (секунды)';
COMMENT ON COLUMN metrics.llm_metrics.full_time IS 'Общее время выполнения запроса от клиента до сервера (секунды)';
COMMENT ON COLUMN metrics.llm_metrics.error_status IS 'Флаг наличия ошибок при генерации';
COMMENT ON COLUMN metrics.llm_metrics.error_message IS 'Текстовое описание ошибки генерации';
COMMENT ON COLUMN metrics.llm_metrics.error_time IS 'Метка времени фиксации ошибки';
COMMENT ON COLUMN metrics.llm_metrics.source IS 'Источник LLM-запроса (ENUM public.llm_source): local-api — локальный llama-server, external-api — внешний облачный LLM API.';
COMMENT ON COLUMN metrics.llm_metrics.provider IS 'Имя провайдера из model_routing.yaml (local_llama, dashscope, deepseek, grok и т.п.).';
COMMENT ON COLUMN metrics.llm_metrics.finish_reason IS 'Причина завершения генерации от API (ENUM public.llm_finish_reason).';
COMMENT ON COLUMN metrics.llm_metrics.external_request_id IS 'Идентификатор запроса, который вернул LLM-сервер/API (поле id в ответе). Заполняется для local-api и external-api.';
COMMENT ON COLUMN metrics.llm_metrics.usage_extra IS 'Дополнительные поля ответа, не разложенные по колонкам: timings (local-api), prompt_tokens_details/completion_tokens_details/system_fingerprint (external-api).';
COMMENT ON COLUMN metrics.llm_metrics.agent_version IS 'Версия агента глобально из pyproject.toml, на момент создания/обновления записи';
COMMENT ON COLUMN metrics.llm_metrics.timestamp IS 'Метка времени создания записи метрики';

-- 6. Индексы для фильтрации метрик по источнику, провайдеру, модели и расходу токенов
--    (например: "сколько токенов потрачено на внешнем API модели qwen3.8-27b").
CREATE INDEX IF NOT EXISTS idx_llm_metrics_source ON metrics.llm_metrics (source);
CREATE INDEX IF NOT EXISTS idx_llm_metrics_provider ON metrics.llm_metrics (provider);
CREATE INDEX IF NOT EXISTS idx_llm_metrics_total_tokens ON metrics.llm_metrics (total_tokens);
CREATE INDEX IF NOT EXISTS idx_llm_metrics_source_provider_model ON metrics.llm_metrics (source, provider, model);

-- 7. metrics.llm_artifacts: raw_response хранит полный сырой ответ сервера/API
--    (включая reasoning_content), поэтому отдельная колонка/FK reasoning_id
--    избыточна. Сама таблица orchestrator.reasonings продолжает использоваться.
ALTER TABLE metrics.llm_artifacts DROP COLUMN IF EXISTS reasoning_id;
DROP INDEX IF EXISTS metrics.idx_llm_artifacts_reasoning;

COMMENT ON TABLE metrics.llm_artifacts IS 'Полные текстовые артефакты LLM-запросов: массив messages, полный сырой ответ сервера/API и финальные параметры.';
COMMENT ON COLUMN metrics.llm_artifacts.raw_response IS 'Полный сырой ответ LLM-сервера/API в JSON (включая content, reasoning_content, usage, id, timings).';
