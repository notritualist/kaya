# Архитектура проекта Kaya — структура файлов

kaya/
├── .gitignore              # Правила исключения файлов из репозитория
├── .gitmodules             # Описание git-сабмодулей
├── LICENSE                 # Лицензия проекта (AGPL-3.0)
├── pyproject.toml          # Конфигурация проекта и зависимостей
├── docs/                   # Документация
│   ├── README.md               # Описание проекта (английский)
│   ├── README_ru.md            # Описание проекта (русский)
│   ├── DEPLOYMENT_0.1.0.md     # Руководство по локальному развёртыванию, релиз 0.1.0 (английский)
│   ├── DEPLOYMENT_0.1.0_ru.md  # Руководство по локальному развёртыванию, релиз 0.1.0 (русский)
│   ├── architect.md            # Дерево структуры проекта (английский)
│   ├── architect_ru.md         # Дерево структуры проекта (русский)
│   ├── DEVLOG.md               # Краткий журнал изменений для GitHub (английский)
│   └── DEVLOG_ru.md            # Краткий журнал изменений (русский)
├── scripts/                # Вспомогательные скрипты проекта
│   ├── gguf_tokenizer.py       # Извлечение tokenizer.json из GGUF и проверка через llama-tokenize
│   └── gguf_tokenizer.FAQ.md   # Краткая справка по скрипту (английский + русский)
├── emb-srv/                # Сервер эмбеддингов для семантической памяти (Qwen3-Embedding-4B)
│   ├── models/             # Веса моделей эмбеддингов (в git не хранятся, кроме .gitkeep)
│   │   ├── .gitkeep
│   │   └── Qwen3-Embedding-4B-Q8_0.gguf  # Модель эмбеддингов Q8_0 (не в git)
│   ├── scripts/            # Скрипты сервера emb-srv
│   │   └── gpu-thermal-guard.sh  # Термосторож GPU: остановка llama-server при >= 83°C
│   ├── systemd/            # systemd-юниты сервера emb-srv
│   │   ├── llama-server.service          # llama-server эмбеддингов (порт 8081, --embedding, pooling last, q8_0 KV)
│   │   ├── gpu-thermal-guard.service     # Автозапуск термосторожа
│   │   └── nvidia-persistent-mode.service # Persistence mode + power limit 100 Вт
│   ├── tests/              # Вспомогательные тестовые скрипты сервера
│   │   └── test_emb__llama-models.sh     # Скрипт ручного запуска llama-server эмбеддингов
│   └── llama.cpp/          # Git-сабмодуль llama.cpp (v1.2.0), сборка под arch 75 (GTX 1660+)
└── main-srv/               # Главный физический сервер агента
    ├── requirements.txt    # Зафиксированные runtime-зависимости (numpy, PyYAML, tokenizers, psycopg 3, httpx, tiktoken, prompt_toolkit, qdrant-client)
    ├── configs/            # Конфиги локальных БД (PostgreSQL + pgvector, Qdrant)
    │   ├── docker-compose.yaml   # Сервисы kaya_db_postgres (pgvector, 5432) и kaya_db_qdrant (6333/6334)
    │   ├── postgresql.conf       # Тюнинг PostgreSQL под SSD
    │   ├── pg_hba.conf           # Правила доступа (trust — локальная разработка)
    │   ├── postgres_config.yaml  # Настройки подключения агента к PostgreSQL
    │   ├── qdrant_config.yaml    # Настройки подключения к Qdrant и параметры коллекции kaya_db (2560d)
    │   ├── model_routing.yaml    # Правила роутинга LLM и настройки провайдеров
    │   ├── tokenizers.yaml       # Маппинг «модель → файл токенизатора» для подсчёта токенов
    │   └── emb-srv_config.yaml   # Адрес сервера эмбеддингов (host/port)
    ├── scripts/            # Скрипты сервера main-srv
    │   ├── start-db.sh     # Запуск PostgreSQL и Qdrant, ожидание готовности
    │   ├── create_qdrant_collection.py  # Ручной скрипт создания коллекции Qdrant (2560d)
    │   └── start_llama-server.sh  # Запуск локального llama.cpp сервера для Qwen3.5
    ├── models/             # Веса и токенизаторы моделей (в git не хранятся, кроме .gitkeep)
    │   ├── qwen3_5/        # Локальные GGUF Qwen3.5 + извлечённые tokenizer.json
    │   ├── qwen3_8/        # tokenizer.json для API-модели Qwen3.8 (bf16)
    │   └── qwen4/          # tiktoken ranks-файл для API-модели Qwen4
    ├── src/                # Исходный код агента (корень импортов)
    │   ├── main.py         # Точка входа: логи + проверка схемы Postgres + закрытие зависших сессий + инициализация состояния + оркестратор + консоль
    │   ├── version.py      # Версия агента из pyproject.toml
    │   ├── db_manager/     # Хранилище агента (PostgreSQL + Qdrant)
    │   │   ├── db_manager.py            # Конфиг/схема PostgreSQL, конфиг/коллекция Qdrant
    │   │   └── migrations/              # Миграции схемы
    │   │       ├── pg_migration_manager.py  # Применение pending SQL-миграций (ClientCursor)
    │   │       ├── V001_initial.sql         # Единая базовая миграция: вся схема, enum-ы, триггеры, сиды (состояния агента, метрики LLM, сессии, настройки, промпты, артефакты)
    │   │       └── V002_semantic_memory.sql # Семантическая память (фаза 1): схема semantic_memory, кандидаты sm_row, журнал извлечения, справочники, settings.semantic_memory, типы задач/шагов, промпты воркеров
    │   ├── model_service/  # Роутинг LLM + реализации провайдеров
    │   │   ├── model_service.py          # Роутер ModelService (singleton)
    │   │   └── providers/                # Конкретные LLM-провайдеры
    │   │       ├── base.py               # Абстрактный интерфейс LLMProvider
    │   │       ├── local_llama.py        # Локальный провайдер llama-server (HTTP)
    │   │       └── external_dashscope.py # Провайдер DashScope (OpenAI-совместимый, внешний API)
    │   ├── orchestrator/   # Оркестратор задач (фоновый цикл)
    │   │   ├── orchestrator.py          # Фоновый цикл: переходы состояния, выбор задач по режиму, диспетчеризация
    │   │   ├── orchestrator_entry.py    # Точка входа создания задач
    │   │   ├── context_builder.py       # Сборка контекста по token-бюджету
    │   │   └── response_composer.py     # Генерация финального ответа пользователю
    │   ├── services/       # Общие сервисы
    │   │   ├── service_metrics.py       # Статусы задач/шагов, метрики и артефакты LLM
    │   │   ├── tokens_counter.py        # Подсчёт токенов (HF tokenizer.json + tiktoken)
    │   │   ├── console_notices.py       # Уведомления в консоль владельца (owner): текст-заглушка и печать из фоновых потоков
    │   │   └── local_place.py           # Локальные дата/время хоста (Debian) для системного промпта
    │   ├── dialog_services/ # Жизненный цикл диалогов
    │   │   └── dialogue_manager.py      # Таймауты, ротация, темы диалогов, сигнал извлечения семантики при закрытии
    │   ├── interfaces/     # Пользовательские интерфейсы
    │   │   └── console_interface.py     # Консоль (prompt_toolkit, горячие клавиши, заглушка ожидания, patch_stdout для уведомлений owner)
    │   ├── session_services/ # Сессии и сообщения пользователя
    │   │   └── session_manager.py       # Привязка акторов, сессии, ожидание ответа агента
    │   ├── state_services/ # Глобальное состояние агента (off/sleep/active)
    │   │   └── agent_state.py           # Жизненный цикл состояния, порог сна, трассировка пользователя
    │   └── memory/         # Семантическая память агента
    │       └── semantic_memory/     # Семантическая память (кандидаты, извлечение, нормализация)
    │           ├── settings.py          # Константы и загрузчик настроек settings.semantic_memory
    │           ├── hashing.py           # Хеш content и гард нормализации (числа/имена/отрицания)
    │           ├── extraction.py        # Правила извлечения: чанки, заголовок контекста, цитата, анти-эхо, source-правила по классу знания, рендер типов справочника в промпт
    │           ├── normalization.py     # Версионность кандидата: no-op по хешу / новая версия
    │           ├── facade.py            # Доступ к БД: сырые кандидаты, классификация, задачи, промпты, справочники
    │           └── workers/             # Воркеры семантической памяти (режим сна)
    │               ├── common.py            # Общий вызов LLM + метрики/артефакты
    │               ├── extract_semantics.py # Воркер извлечения (semantic_extraction, сырые кандидаты без типа)
    │               ├── classify.py          # Воркер классификации по справочнику node_types (semantic_classify, без CoT)
    │               └── normalize.py         # Воркер нормализации (semantic_normalization)
    ├── tests/              # Модульные тесты (pytest, чистая логика без БД)
    │   ├── conftest.py
    │   ├── test_hashing.py
    │   ├── test_extraction.py
    │   ├── test_normalization.py
    │   └── test_console_notices.py
    └── llama.cpp/          # Git-сабмодуль llama.cpp (v1.2.0), локальный инференс LLM
