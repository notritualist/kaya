# Архитектура проекта Kaya — структура файлов

kaya/
├── .gitignore              # Правила исключения файлов из репозитория
├── .gitmodules             # Описание git-сабмодулей
├── LICENSE                 # Лицензия проекта (AGPL-3.0)
├── pyproject.toml          # Конфигурация проекта и зависимостей
├── docs/                   # Документация
│   ├── README.md           # Описание проекта (английский)
│   ├── README_ru.md        # Описание проекта (русский)
│   ├── architect.md        # Дерево структуры проекта (английский)
│   ├── architect_ru.md     # Дерево структуры проекта (русский)
│   ├── DEVLOG.md           # Краткий журнал изменений для GitHub (английский)
│   └── DEVLOG_ru.md        # Краткий журнал изменений (русский)
├── scripts/                # Вспомогательные скрипты проекта
│   ├── gguf_tokenizer.py       # Извлечение tokenizer.json из GGUF и проверка через llama-tokenize
│   └── gguf_tokenizer.FAQ.md   # Краткая справка по скрипту (английский + русский)
└── main-srv/               # Главный физический сервер агента
    ├── requirements.txt    # Зафиксированные runtime-зависимости (numpy, PyYAML, tokenizers, psycopg 3, httpx)
    ├── configs/            # Конфиги локального PostgreSQL 18 + pgvector
    │   ├── docker-compose.yaml   # Сервис kaya_db_postgres (pgvector, порт 5432, bind-том db/pg_data)
    │   ├── postgresql.conf       # Тюнинг PostgreSQL под SSD
    │   ├── pg_hba.conf           # Правила доступа (trust — локальная разработка)
    │   ├── postgres_config.yaml  # Настройки подключения агента к БД
    │   └── model_routing.yaml    # Правила роутинга LLM и настройки провайдеров
    ├── scripts/            # Скрипты сервера main-srv
    │   ├── start-db.sh     # Запуск PostgreSQL и ожидание готовности
    │   └── start_llama-server.sh  # Запуск локального llama.cpp сервера для Qwen3.5
    ├── src/                # Исходный код агента (корень импортов)
    │   ├── main.py         # Точка входа: настройка логов + проверка схемы Postgres
    │   ├── version.py      # Версия агента из pyproject.toml
    │   ├── db_manager/     # Хранилище агента (PostgreSQL, psycopg 3)
    │       ├── db_manager.py            # Загрузка конфига Postgres + проверка схемы
    │       └── migrations/              # Миграции схемы
    │           ├── pg_migration_manager.py  # Применение pending SQL-миграций (ClientCursor)
    │           └── V001_initial.sql         # Начальная схема, enum-ы, триггеры, сиды
    │   └── model_service/  # Роутинг LLM + реализации провайдеров
    │       ├── model_service.py          # Роутер ModelService (singleton)
    │       └── providers/                # Конкретные LLM-провайдеры
    │           ├── base.py               # Абстрактный интерфейс LLMProvider
    │           ├── local_llama.py        # Локальный провайдер llama-server (HTTP)
    │           └── external_dashscope.py # Провайдер DashScope (OpenAI-совместимый, заглушка)
    └── llama.cpp/          # Git-сабмодуль llama.cpp (v1.2.0), локальный инференс LLM
