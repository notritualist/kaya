# Журнал разработки Kaya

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
