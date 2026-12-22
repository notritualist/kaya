-- =============================================
-- Migration: V002_response_wait_timeout.sql
-- Version: V002
-- Description: Add response_wait_timeout_seconds setting for the console interface
-- =============================================

-- Максимальное время ожидания ответа агента в интерфейсе (секунды).
-- Должно быть больше таймаута локальных LLM-провайдеров
-- (configs/model_routing.yaml, providers.local_llama.timeout = 900),
-- иначе интерфейс перестаёт ждать ответ раньше, чем модель его вернёт.
INSERT INTO settings.dialogues (param_name, value_float, description) VALUES
('response_wait_timeout_seconds', 1200.0, 'Максимальное время ожидания ответа агента в интерфейсе (секунды)')
ON CONFLICT (param_name) DO NOTHING;