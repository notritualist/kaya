# Kaya 0.1.0 — Руководство по развёртыванию

> Релиз **0.1.0** · Локальное развёртывание · Русский
> English version: [DEPLOYMENT_0.1.0.md](DEPLOYMENT_0.1.0.md)

Это руководство описывает локальное развёртывание **Kaya 0.1.0** и запуск первого
диалога. Агенту нужны **PostgreSQL 18 + pgvector** и **LLM**. Для модели есть два
варианта:

- **Вариант A — локальная модель** `Qwen3.5-9B` на `llama.cpp` — нужна **видеокарта**
  (проверено на RTX 5060 Ti) и скомпилированный `llama.cpp`.
- **Вариант B — внешняя API-модель** (DashScope, OpenAI-compatible) — **видеокарта не
  нужна**: только API-ключ и одна настройка роутинга.

Можно начать с Варианта B и позже перейти на Вариант A (или наоборот).

## Требования

| Компонент | Требование |
|-----------|------------|
| ОС | Linux (проверено на Debian) |
| Python | 3.13+ |
| Docker | Docker + `docker compose` (PostgreSQL) |
| Видеокарта (только Вариант A) | NVIDIA GPU с CUDA и скомпилированный `llama.cpp` |
| Сеть (только Вариант B) | исходящий HTTPS к DashScope API |
| Память | `postgresql.conf` рассчитан на ~32 ГБ+; уменьшите `shared_buffers`/`effective_cache_size` для слабых машин |

## 1. Клонирование репозитория

```bash
git clone --recurse-submodules https://github.com/notritualist/kaya.git
cd kaya
# если клонировали без сабмодулей:
git submodule update --init --recursive
```

Сабмодуль `llama.cpp` закреплён на v1.2.0 в `main-srv/llama.cpp`.

## 2. Виртуальное окружение Python и зависимости

```bash
python3.13 -m venv main-srv/.venv
main-srv/.venv/bin/pip install -r main-srv/requirements.txt
```

Зафиксированные runtime-зависимости: `numpy`, `PyYAML`, `tokenizers`, `psycopg` +
`psycopg-c`, `httpx`, `tiktoken`, `prompt_toolkit`. Только для разработки: `pytest`.

## 3. Создание файла `.env` (корень проекта)

```dotenv
# обязательно — пароль PostgreSQL (используется docker-compose)
AGENT_DB_PASSWORD=change_me
# опционально — нужно только для Варианта B (API-модель)
DASHSCOPE_API_KEY=sk-...
```

`.env` не попадает в git и читается и слоем БД, и провайдером DashScope.

## 4. Запуск PostgreSQL 18 + pgvector

```bash
bash main-srv/scripts/start-db.sh
```

Скрипт использует абсолютные пути `/opt/kaya`. Если вы клонировали в другую папку,
либо поправьте пути в `main-srv/scripts/start-db.sh`, либо запустите:

```bash
mkdir -p main-srv/db/pg_data
docker compose -p kaya --env-file .env -f main-srv/configs/docker-compose.yaml up -d
```

Контейнер `kaya_db_postgres` создаёт роль `kaya` и БД `kaya_db_postgres`. Все
схемы/таблицы и расширение `vector` создаются автоматически базовой миграцией
`V001_initial.sql` при первом старте агента. Данные лежат в bind-томе
`main-srv/db/pg_data` (в `.gitignore`).

> ⚠️ `pg_hba.conf` использует `trust` только для локальной/LAN разработки — не для продакшена.

## 5. Выбор LLM

### Вариант A — локальная Qwen3.5-9B (GPU)

1. Соберите `llama.cpp` с CUDA:

```bash
cd main-srv/llama.cpp
cmake -B build -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=120a
cmake --build build --config Release -j
cd ../..
```
*(Укажите `CMAKE_CUDA_ARCHITECTURES` под вашу видеокарту; `120a` — это RTX 50-й серии / Blackwell.)*

2. Скачайте GGUF-модель в `main-srv/models/qwen3_5/`:
   `Qwen3.5-9B-UD-Q4_K_XL.gguf` (~6 ГБ).

3. Извлеките `tokenizer.json` для точного подсчёта токенов:

```bash
main-srv/.venv/bin/python scripts/gguf_tokenizer.py \
  main-srv/models/qwen3_5/Qwen3.5-9B-UD-Q4_K_XL.gguf
```

4. Запустите `llama-server` (порт 8081, контекст 262144):

```bash
bash main-srv/scripts/start_llama-server.sh
```

5. Проверьте адрес в `main-srv/configs/model_routing.yaml`:

```yaml
providers:
  local_llama:
    base_url: "http://192.168.100.1:8081/v1/chat/completions"
```

Укажите `base_url` на ваш llama-server (например `http://127.0.0.1:8081/v1/chat/completions` для той же машины).

6. Убедитесь, что модель диалога — локальный GGUF (по умолчанию так в сиде). Если нужно:

```sql
UPDATE orchestrator.prompts
SET params = jsonb_set(params, '{model_name}', '"Qwen3.5-9B-UD-Q4_K_XL.gguf"')
WHERE name = 'agent_core_identity';
```

### Вариант B — внешняя API-модель (без GPU)

1. Пропишите `DASHSCOPE_API_KEY` в `.env` (шаг 3).

2. Переключите модель диалога на API-модель по её **точному** имени роутинга
   (`qwen3.8-27b` или `qwen4-35b-a3b`):

```sql
UPDATE orchestrator.prompts
SET params = jsonb_set(params, '{model_name}', '"qwen3.8-27b"')
WHERE name = 'agent_core_identity';
```

Роутинг строгий и точный — новые модели добавляются только в
`main-srv/configs/model_routing.yaml` (точные имена, без масок). API-ключ в конфиге не хранится.

3. (Рекомендуется) положите токенизатор API-модели для точного подсчёта токенов:
   `main-srv/models/qwen3_8/Qwen3.8_27b_tokenizer.json` (HF `tokenizer.json`).
   Если файла нет — подсчёт токенов откатывается на грубую оценку (1 токен ≈ 4 символа).

## 6. Запуск агента

```bash
cd main-srv/src
../.venv/bin/python main.py
```

Запускайте из `main-srv/src`, чтобы разрешились плоские импорты модулей (`version`,
`db_manager`, `orchestrator`, ...). При старте агент применяет/проверяет схему БД,
закрывает повисшие сессии/задачи/состояние после краха, выставляет состояние `sleep`,
поднимает фоновый оркестратор и открывает консоль.

### Горячие клавиши консоли

| Клавиша | Действие |
|---------|----------|
| `Enter` | отправить сообщение |
| `Alt+Enter` | новая строка |
| `Ctrl+N` | начать новый тематический диалог (новая тема) |
| `Ctrl+D` / `exit` / `выход` | выход |

## Что даёт версия 0.1.0

- Консольный цикл «вопрос → ответ» с историей сессий/диалогов в PostgreSQL.
- Фоновый оркестратор задач с восстановлением после краха и автоматом состояний `off / sleep / active`.
- Роутинг LLM: локальный `llama-server` (`local-api`) и внешний DashScope (`external-api`).
- Model-aware подсчёт токенов и сборка контекста по token-бюджету.
- Единые метрики LLM (`metrics.llm_metrics`) и полные артефакты (`metrics.llm_artifacts`).
- Плейсхолдеры системного промпта: `{{current_datetime}}`, `{{knowledge_self}}`, `{{knowledge_user}}`, `{{knowledge_topic}}`.

## Логи и куда смотреть

| Что | Где |
|-----|-----|
| Полный лог (DEBUG+) | `main-srv/logs/agent_full.log` |
| Метрики LLM | `metrics.llm_metrics` (фильтр по `source`, `provider`, `model`) |
| Артефакты LLM (сырой ответ) | `metrics.llm_artifacts` |
| Задачи / шаги | `orchestrator.orchestrator_tasks` / `orchestrator_steps` |
| История состояний агента | `state.agent_lifecycle` |
| Конфиг БД | `main-srv/configs/postgres_config.yaml` |
| Роутинг LLM | `main-srv/configs/model_routing.yaml` |
| Маппинг токенизаторов | `main-srv/configs/tokenizers.yaml` |

## Диагностика проблем

- `No provider found for model '...'` — `model_name` не совпадает ни с одним точным
  правилом в `model_routing.yaml` (важен регистр: `qwen3.8-27b`, а не `Qwen3.8-27b`).
- Консоль пишет `Agent is thinking...`, затем ошибка — смотрите `main-srv/logs/agent_full.log`;
  для Варианта A проверьте, что `llama-server` поднят (`curl http://<host>:8081/v1/models`).
- Ошибки подключения к БД — убедитесь, что контейнер здоров (`docker ps` → `kaya_db_postgres`)
  и в `.env` задан `AGENT_DB_PASSWORD`.
