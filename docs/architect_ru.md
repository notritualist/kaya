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
    ├── requirements.txt    # Зафиксированные runtime-зависимости (numpy, PyYAML, tokenizers)
    ├── configs/            # Конфиги локального PostgreSQL 18 + pgvector
    │   ├── docker-compose.yaml   # Сервис kaya_db_postgres (pgvector, порт 5432, bind-том db/pg_data)
    │   ├── postgresql.conf       # Тюнинг PostgreSQL под SSD
    │   ├── pg_hba.conf           # Правила доступа (trust — локальная разработка)
    │   └── postgres_config.yaml  # Настройки подключения агента к БД
    ├── scripts/            # Скрипты сервера main-srv
    │   └── start-db.sh     # Запуск PostgreSQL и ожидание готовности
    └── llama.cpp/          # Git-сабмодуль llama.cpp (v1.2.0), локальный инференс LLM
