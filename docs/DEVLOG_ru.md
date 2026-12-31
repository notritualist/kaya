# Журнал разработки Kaya

## 31/12/2026
- Системный промпт `agent_core_identity` (основная миграция `V001_initial.sql`, новую не создавали): хвостовой блок `<Текущие_дата_и_время>` переименован в `<Моё_текущее_время>` и дополнен одной строкой-пояснением «Это моё собственное текущее время — время моей системы, а не пользователя», чтобы Кая отличала своё время от времени пользователя. Код рендера не менялся (`{{current_datetime}}` как и раньше подставляет локальные дату/время хоста через `services/local_place.py`). Тот же текст идемпотентным `UPDATE` приведён в текущей БД (md5 текста совпадает с seed).
- Qdrant (векторная БД) приведён в единый вид: Docker-сервис `kaya_db_qdrant` на образе `qdrant/qdrant:v1.21.0` с bind-томами `main-srv/db/qdrant_data` и `main-srv/db/qdrant_snapshots`; в `start-db.sh` исправлены комментарий и таймаут ожидания `/healthz`, имена контейнеров и опечатка каталога; `configs/qdrant_config.yaml` сведён к клиентскому конфигу (`host 127.0.0.1`, `port 6333`, коллекция `kaya_db` 2560d, `wal_segments_ahead: 0`).
- В `db_manager.py` добавлены `load_qdrant_config()` и `ensure_qdrant_collection()` (INT8-квантование, `on_disk_payload`); `create_qdrant_collection.py` оставлен ручным скриптом; в зависимости добавлен `qdrant-client==1.21.0`; smoke-тест: коллекция создаётся и идемпотентна.

- Собран физический сервер эмбеддингов `emb-srv` (ASUS PRIME Z370-P, i5-8400, 16 ГБ ОЗУ в слотах DIMM_A2/B2, SSD 250 ГБ, GTX 1660+ 6 ГБ, корпус 4U; драйвер NVIDIA 580.196.11, CUDA 13.0, toolkit 13.5.1) и запущен `llama-server` с локальной `Qwen3-Embedding-4B-Q8_0` на `llama.cpp` 1.2.0 (arch 75) — сервер для семантической памяти.
- Добавлены systemd-юниты `emb-srv/systemd/`: `llama-server.service` (эмбеддинги: `--embedding --pooling last --ctx-size 4096 --cache-type-k/v q8_0 --host 0.0.0.0 --port 8081`, `Restart=no`), `nvidia-persistent-mode.service` (persistence mode + power limit 100 Вт) и `gpu-thermal-guard.service`; скрипт-термосторож `emb-srv/scripts/gpu-thermal-guard.sh` (останавливает сервер при `>= 83°C`); конфиг `main-srv/configs/emb-srv_config.yaml` (`192.168.100.3:8081`).
- Добавлен git-сабмодуль `emb-srv/llama.cpp` (llama.cpp v1.2.0, коммит 7b923e6) — компилируется на emb-srv отдельно под arch 75; systemd-юнит `llama-server.service` и тест-скрипт переведены на бинарник внутри сабмодуля.
- Версия проекта поднята `0.1.0 → 0.2.0` (переход на этап семантической памяти).

## 27/12/2026
- Подготовлен релиз **0.1.0**: `docs/README.md` и `docs/README_ru.md` дополнены текущим функционалом 0.1.0 (консольный цикл, хранилище PostgreSQL + единая базовая миграция, фоновый оркестратор с восстановлением после краха, автомат состояний `off/sleep/active`, строгий роутинг локальных и внешних LLM, token-бюджет контекста, сессии/диалоги, единые метрики/артефакты LLM, плейсхолдеры промпта) с сохранением исходной сути проекта; следующий этап дорожной карты (Фаза 1) теперь — семантическая память агента.
- Добавлены привязанные к релизу гайды локального развёртывания: `docs/DEPLOYMENT_0.1.0.md` (английский) и `docs/DEPLOYMENT_0.1.0_ru.md` (русский) — как развернуть Kaya 0.1.0 локально с локальной `Qwen3.5-9B` на `llama.cpp` (GPU) или с API-моделью DashScope (без GPU).
- Ограничение `httpx` в `pyproject.toml` приведено к `>=0.29.0` в соответствии с зафиксированной `0.29.0` в `main-srv/requirements.txt`.
- В шапку консоли при старте (`_print_welcome` в `interfaces/console_interface.py`) добавлена подсказка про `Ctrl+N` — начало нового тематического диалога (new dialogue / new topic).
- Все миграции PostgreSQL объединены в одну базовую `V001_initial.sql` (V002–V005 влиты внутрь, отдельные файлы удалены): схема теперь создаётся за один проход — схема `state`; ENUM `llm_source`/`llm_finish_reason`/`agent_state_type`/`lifecycle_change_reason`/`execution_mode`; таблица `metrics.llm_metrics` (с `source`/`provider`/`finish_reason`/`external_request_id`/`usage_extra` и индексами фильтрации); `users.sessions` с `sleep_duration` и без триггера `updated_at`; `orchestrator.task_types.execution_mode`; `state.agent_lifecycle`; сиды (`response_wait_timeout_seconds = 1200`, `sleep_after_inactive_minutes = 15`). Из `metrics.llm_artifacts` убрана колонка `reasoning_id`. Проверено на отдельной свежей тестовой БД (порт 5433): единственная V001 применяется без ошибок, в `architect.schema_version` ровно одна запись `applied`, повторный запуск сообщает, что схема актуальна; рабочая БД не затронута.
- Введён глобальный механизм состояний агента `off/sleep/active` (миграция `V005_agent_state.sql`, применена): схема `state`; ENUM `public.agent_state_type`, `public.lifecycle_change_reason`, `public.execution_mode`; таблица `state.agent_lifecycle` с частичным уникальным индексом единственной открытой записи (`lifecycle_active_global`) и nullable `actor_id` для трассировки пользователя; поле `orchestrator.task_types.execution_mode` (два значения `sleep`/`active`, стартовый маппинг: ответ пользователю — `active`, векторизации — `sleep`); константа `settings.state.sleep_after_inactive_minutes = 10`.
- Новый пакет `main-srv/src/state_services/agent_state.py`: чтение и смена состояния (`get_current_state`, `enter_state`), `close_dangling_state()` (закрытие повисшей записи после краша + начальный `sleep`), `shutdown()` (`off`), `get_sleep_after_minutes()`, `has_recent_activity()`, `has_pending_active_task()`, `get_actor_of_pending_active_task()`, `has_running_task()`.
- Оркестратор: одиночный слот `_composer_busy` → `_task_busy`; на пульсе при свободном слоте `sleep/off → active` при наличии pending-задачи режима `active` (с трассировкой `actor_id`) и `active → sleep` при отсутствии активности диалогов; выбор задач по `execution_mode`, совпадающему с текущим состоянием; текущая задача всегда доделывается перед сменой состояния.
- `main.py`: `close_dangling_state()` на старте и `shutdown('system_shutdown')` в `finally`. `console_interface.py`: при выполняющейся фоновой задаче — английская заглушка `⏳ Please wait a moment, I need to finish my tasks...`.
- Проверено smoke-пайплайном на живой БД (временные данные удалены): миграция, переходы, трассировка актора, имитация краша, выбор задач по режиму, `shutdown → off`.

## 25/12/2026
- В системный промпт добавлена подстановка текущей локальной даты/времени хоста (Debian) через плейсхолдер `{{current_datetime}}`. Новый модуль `main-srv/src/services/local_place.py` (`get_local_datetime_string()`) возвращает локальные дату и время (например, `2026-12-25 19:42:03`); позже туда планируется добавить локацию. Подстановку выполняет `_render_system_prompt()` в `response_composer`: если плейсхолдера в тексте промпта нет (процедурные промпты), текст не меняется. Блок `<Текущие_дата_и_время>` добавлен в конец системного промпта `agent_core_identity` (и в seed миграции `V001_initial.sql`, и в текущую БД) — в самый конец, чтобы статический префикс промпта оставался в KV-кэше llama.cpp.
- Исправлено несоответствие имени внешней модели: в `orchestrator.prompts.params` (`agent_core_identity`) было `model_name='Qwen3.8-27b'`, а в `model_routing.yaml` — точное имя `qwen3.8-27b`. При строгом роутинге это давало `No provider found for model 'Qwen3.8-27b'`, а `get_model_info()` возвращал пусто (`n_ctx=32768` → `available=0`, обрезка сообщения). Значение `model_name` в БД приведено к `qwen3.8-27b`.
- `DashScopeProvider` теперь принимает `enable_thinking` и в llama-стиле (`chat_template_kwargs.enable_thinking`); `enable_thinking` добавлен в whitelist `safe_params` в `response_composer`.
- Единые метрики LLM для локальных и внешних API — одна миграция `V004_llm_metrics.sql` (применена, `architect.schema_version` → `V004`): `metrics.llm_internal` → `metrics.llm_metrics`, переименованы PK/индексы/FK, обновлены комментарии; добавлены строгие ENUM `public.llm_source` (`local-api`/`external-api`) и `public.llm_finish_reason`, колонки `source`, `provider`, `finish_reason`, `external_request_id`, `usage_extra` (JSONB), индексы фильтрации (`source`, `provider`, `total_tokens`, составной `source+provider+model`); из `metrics.llm_artifacts` удалена избыточная колонка/индекс `reasoning_id`.
- Роутинг `model_routing.yaml` переведён на точные имена моделей (без масок `*` и fallback): неизвестная модель → ошибка «No provider found for model»; каждому провайдеру добавлен `source` (`local-api`/`external-api`); `ModelService.generate()` возвращает `provider_name` и `source`.
- Провайдеры возвращают полный сырой ответ сервера/API (`raw_response`, JSON) — он пишется в `metrics.llm_artifacts.raw_response` вместо отфильтрованного `content` (включает `content`, `reasoning_content`, `usage`, `id`, `timings`).
- Тайминги честные: для `external-api` `predicted_per_second`/`prompt_ms`/`prompt_per_token_ms`/`prompt_per_second`/`net_latency` = `NULL`, `resp_time`/`full_time` — фактическое время запроса; для `local-api` — из `timings` llama-server. `external_request_id` и `usage_extra` заполняются и от локального сервера (`id`, полный `timings`). `finish_reason` провайдеры нормализуют под ENUM.
- `DashScopeProvider` (внешний OpenAI-compatible API) реализован по-настоящему: HTTP-вызов с retry/backoff, разбор `usage`/`reasoning_content`/`finish_reason`/`id`, `prompt_tokens_details`/`completion_tokens_details`/`system_fingerprint` → `usage_extra`, клиентский замер `full_time`.
- Smoke-тесты: локальная `Qwen3.5-9B-UD-Q4_K_XL.gguf` → `source='local-api'`, `provider='local_llama'`; внешняя `qwen3.8-27b` (DashScope) → `source='external-api'`, `provider='dashscope'`; фильтрация по `source/provider/model/total_tokens` проверена.

## 23/12/2026
- Исправлен расчёт `users.sessions.sleep_duration`: простой считается от реального окончания предыдущей сессии, а не от момента перезапуска агента. `SessionManager.close_dangling_sessions()` теперь пишет в `closed_at` зависшей сессии время её последней реальной активности (максимум из `created_at`, последнего `dialogues.row_messages.timestamp` и `dialogues.dialogues.last_activity_at`), а не `NOW()`.
- `SessionManager.create_session()` берёт предыдущую завершённую сессию актора по `created_at`, для `system_restart`-сессий определяет реальное окончание по последней активности и считает `sleep_duration` в Python.
- `users.sessions.sleep_duration` переведён в формат «минуты.секунды» (mm.ss): целая часть — минуты, две цифры после точки — секунды (3.16 = 3 мин 16 с, 1445.34 = 1445 мин 34 с). Микросекунды у меток времени отбрасываются (`date_trunc('second', ...)`), поэтому значение точно совпадает с разницей видимых в БД времён; при отсутствии предыдущей сессии — `NULL`, отрицательная разница обрезается до 0.
- Снят триггер `trg_sessions_update_updated_at` с `users.sessions`: функция `common.update_updated_at_column()` писала `updated_at = now()` при любом `UPDATE` (закрытие сессии, миграции), из-за чего `updated_at` перестал быть меткой времени последнего сообщения и совпадал с `closed_at`. Теперь `updated_at` обновляется только явно через `SessionManager.update_activity()`.
- Одна миграция `V003_sleep_duration_fix.sql`: снятие триггера, бэкфилл `closed_at` для исторических `system_restart`-сессий (по последней активности), восстановление `updated_at` по последнему сообщению, пересчёт `sleep_duration` в формате mm.ss, обновление комментария колонки. Применена, `architect.schema_version` → `V003`.

## 21/12/2026
- Интегрирован фоновый оркестратор задач из форка (`main-srv/src/orchestrator/`, `main-srv/src/services/`, `main-srv/src/dialog_services/`): все модули переведены с psycopg2 на psycopg 3, версии выровнены до `0.1.0`; `main.py` запускает оркестратор как daemon-поток.
- Добавлен model-aware подсчёт токенов (`services/tokens_counter.py` + `configs/tokenizers.yaml`): HF `tokenizer.json` для локальных GGUF/Qwen3.8 и tiktoken ranks-файл для Qwen4 (пакет `tiktoken` добавлен в зависимости).
- Сборка контекста осталась по token-бюджету (не по числу сообщений); `DEFAULT_MAX_TOKENS` выровнен до `131072` (половина контекста 262144), запас `0.9`.
- Добавлен слой работы с LLM в `main-srv/src/model_service/`: роутер `model_service.py` (singleton) и провайдеры `providers/` (`base.py`, `local_llama.py`, `external_dashscope.py`).
- Добавлен конфиг роутинга моделей `main-srv/configs/model_routing.yaml` и скрипт запуска локального llama-server `main-srv/scripts/start_llama-server.sh` (хост `0.0.0.0`, контекст 262144).
- Сигнатуры `generate()` приведены к единому виду: все sampling-параметры имеют значения по умолчанию (`max_tokens=131072`), поэтому лишние/недостающие параметры в промпте не роняют запуск; payload собирается через whitelist поддерживаемых полей.
- API-ключ DashScope читается из окружения → корневого `.env` (по образцу `db_manager`), без хранения в конфиге.
- Исправлены опечатка `enabled: ture` и паттерны роутинга `qwen3.8*`/`qwen4*` в `model_routing.yaml`.
- Версии модулей `model_service` приведены к `0.1.0`; дефолты контекста — `n_ctx=262144`, `max_tokens=131072`.
- Добавлена зависимость `httpx` в `pyproject.toml` и `main-srv/requirements.txt` (`httpx==0.29.0`).
- Интегрирован полный цикл «вопрос → ответ»: `interfaces/console_interface.py` (prompt_toolkit, горячие клавиши Enter/Alt+Enter/Ctrl+N/Ctrl+D/Ctrl+C) и `session_services/session_manager.py` (привязка акторов, сессии, диалоги, ожидание ответа агента в БД); `main.py` теперь запускает консоль вместо `while True: sleep` и закрывает зависшие сессии при старте.
- `session_manager.py` переведён с psycopg2 на psycopg 3 (`dict_row`, `Jsonb` для `metadata`); версии новых модулей/пакетов приведены к `0.1.0`.
- Добавлена зависимость `prompt_toolkit` в `pyproject.toml` и `main-srv/requirements.txt` (`prompt_toolkit==3.0.53`).
- Исправлены ошибки psycopg 3 при полном цикле «вопрос → ответ»: UUID-значения из БД (`task_id`, `parent_task_id`, `dialogue_id`, `user_actor_id`, `prompt_id`) приводятся к строке (`str`), иначе падало на `id[:8]` и на сериализации `Jsonb`.
- В `session_manager._query` добавлен `cast(LiteralString, sql)` — снята ошибка типизации psycopg 3 (Pylance).
- `metrics.llm_internal.model` теперь пишется по фактической модели от llama-server (basename поля `model` ответа), а не по логическому имени из промпта; промпт `agent_core_identity` в БД приведён к `Qwen3.5-9B-UD-Q4_K_XL.gguf`.
- Убран хардкод таймаута ожидания ответа (320 с) в консольном интерфейсе: `console_interface` вызывает `wait_for_agent_response` без явного лимита, а `SessionManager` берёт его из новой настройки `settings.dialogues.response_wait_timeout_seconds` (миграция `V002_response_wait_timeout.sql`, по умолчанию 1200 с, fallback 900 с). Значение согласовано с `local_llama.timeout = 900` в `model_routing.yaml`.
- `wait_for_agent_response` теперь завершает ожидание по статусу задачи: если задача генерации стала `failed` (например, HTTP-таймаут llama-server), консоль сразу получает `RuntimeError`, а не ждёт полный таймаут.
- В `local_llama` добавлен проброс `reasoning_budget_tokens` / `reasoning_budget_message` (whitelist extra-параметров) — можно ограничивать «зацикливание» reasoning модели Qwen3.5 через параметры промпта.
- `reasoning_budget_tokens` / `reasoning_budget_message` добавлены в whitelist `safe_params` в `response_composer`; в промпте `agent_core_identity` (БД) задан `reasoning_budget_tokens = 25000`.

## 20/12/2026
- Создан `pyproject.toml` (Python >=3.13, лицензия AGPL-3.0, dev-зависимость — `pytest`).
- Создано дерево архитектуры проекта: `docs/architect.md`, `docs/architect_ru.md`.
- Создан журнал разработки: `docs/DEVLOG.md`, `docs/DEVLOG_ru.md`.
- Исправлена лишняя markdown-обёртка в `docs/README.md` и `docs/README_ru.md`.
- В `.gitignore` добавлено правило `db/`, добавлен маркер `main-srv/models/.gitkeep`.
- Добавлен скрипт `scripts/gguf_tokenizer.py` (извлечение `tokenizer.json` из GGUF с проверкой через `llama-tokenize`) и справка `scripts/gguf_tokenizer.FAQ.md`.
- Runtime-зависимости (numpy, PyYAML, tokenizers) добавлены в общий корневой `pyproject.toml` и зафиксированы в `main-srv/requirements.txt` (dev — pytest).
- В дерево архитектуры добавлен раздел `scripts/`.
- Поднят локальный PostgreSQL 18.7 + pgvector 0.8.7 в Docker (образ `pgvector/pgvector:0.8.7-pg18-trixie`).
- Добавлены конфиги БД: `main-srv/configs/{docker-compose.yaml, postgresql.conf, pg_hba.conf, postgres_config.yaml}`.
- Добавлен скрипт запуска БД: `main-srv/scripts/start-db.sh`.
- Данные БД — bind-том `main-srv/db/pg_data` (в `.gitignore`); конфиги монтируются read-only через `-c config_file`/`-c hba_file`.
- В дерево архитектуры добавлены разделы `main-srv/configs/` и `main-srv/scripts/`.
- Добавлен слой хранения агента в `main-srv/src/`: `main.py` (точка входа), `version.py` (версия из `pyproject.toml`), `db_manager/` (`db_manager.py`, `migrations/pg_migration_manager.py`, `migrations/V001_initial.sql`).
- Драйвер БД переведён с psycopg2 на **psycopg 3** (`psycopg` + `psycopg-c` 3.3.10); многооператорные SQL-миграции выполняются через `psycopg.ClientCursor`.
- `load_postgres_config()` подставляет пароль (ключ `password_env`) из окружения или корневого `.env` до подключения.
- Сид-значения `agent_version` в `V001_initial.sql` приведены к канонической версии `pyproject.toml` (0.1.0).
- psycopg добавлен в `pyproject.toml` и `main-srv/requirements.txt`.
- Все проектные версии приведены к `0.1.0` (`__version__` модулей, версия стартового промпта в `V001_initial.sql`, `scripts/gguf_tokenizer.py`).
- `AGENT_DB_PASSWORD` резолвится надёжно: переменная окружения → корневой `.env` → подключение без пароля (запуск не падает).

## 19/12/2026
- Добавлены README на русском и английском языках.
- Добавлена лицензия проекта (AGPL-3.0).
- Добавлены правила проекта для Cline (`.clinerules`).
- В Docker обновлён Qdrant с v1.20.2 до v1.20.4.

## 18/12/2026
- Инициализирован репозиторий Kaya.
- Добавлен сабмодуль `llama.cpp`, закреплён на v1.2.0 (7b923e6).
- Создан прообраз `main-srv` с виртуальным окружением Python 3.13.18.
- Скомпилирована `llama.cpp` под RTX 5060 Ti (compute 120a) для Qwen3.5-9b.
- Обновлён pyenv до 2.9.1.
