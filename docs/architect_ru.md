# Структура проекта

agent/
├── pyproject.toml               # Python проект: зависимости, версия
├── .gitignore                   # Игнорируемые файлы
│
├── db-srv/                      # Сервис базы данных
│    ├── configs/
│    │   ├── docker-compose.yaml  # Docker Compose для PostgreSQL и Qdrant
│    │   ├── postgresql.conf      # Конфигурация PostgreSQL
│    │   ├── pg_hba.conf          # Правила аутентентификации PostgreSQL
│    │   └── qdrant_config.yaml   # Конфигурация Qdrant
│    └── scripts/
│        ├── start-db.sh          # Скрипт запуска всех БД
│        └── create_qdrant_collection.py # Скрипт создания коллекции в qdrant памяти агента с оптимизацией под 2560d векторы
├── main-srv/                    # Основной сервер
│    ├── .venv/                  # Виртуальное окружение Python
│    │
│    ├── configs/                # Конфигурации агента
│    │   ├── postgres_config.yaml  # Настройки подключения к PostgreSQL
│    │   ├── qdrant_config.yaml    # Настройки подключения к Qdrant
│    │   └── model_routing.yaml    # Правила роутинга моделей по провайдерам
│    │
│    ├── llama.cpp/               # Субмодуль llama.cpp (форк)
│    │   ├── build/               # Собранные бинарники (игнорируется git)
│    │   └── ...                  # Исходники llama.cpp
│    │
│    ├── logs/                    # Логи работы агента
│    │   └── agent_full.log      # Полный лог (DEBUG+)
│    │
│    ├── models/                  # LLM модели (игнорируется git)
│    │   ├── qwen3_5/
│    │   │   └── Qwen3.5-9B-Q4_K_M.gguf # Локальная LLM модель
│    │   │ 
│    │   └── qwen3_5-tokenizer   
│    │       └── tokenizer.json  # Токенизатор моделей qwen3_5
│    │
│    ├── requirements.txt        # Файл зависимостей .venv (main-srv)
│    │
│    ├── scripts/
│    │   └── start_llama-server.sh # Скрипт запуска локального llama-server (API)
│    │
│    └── src/                     # Исходный код Python
│        ├── __init__.py
│        ├── main.py              # Точка входа (запуск агента)
│        ├── version.py           # Глобальная версия из pyproject.toml
│        │
│        ├── db_manager/          # Управление БД
│        │   ├── __init__.py
│        │   ├── db_manager.py    # Подключение к PostgreSQL и Qdrant
│        │   └── migrations/
│        │       ├── __init__.py
│        │       ├── pg_migration_manager.py     # Менеджер применения миграций БД
│        │       └── V001_initial.sql            # Начальная схема: таблицы, настройки контекста, артефакты LLM с CoT-ссылкой, стартовый промпт
│        │
│        ├── dialog_services/     # Сервисы жизненного цикла диалогов
│        │   └── dialogue_manager.py   # Активный диалог, ротация, таймауты, зависшие диалоги
│        │
│        ├── interfaces/          # Интерфейсы взаимодействия с пользователем
│        │   └── console_interface.py  # Консольный диалог: горячие клавиши, жизненный цикл сессии
│        │
│        ├── model_service/       # Роутинг LLM и провайдеры
│        │   ├── model_service.py      # Роутер провайдеров (singleton, правила YAML)
│        │   └── providers/
│        │       ├── base.py           # Абстрактный контракт LLM-провайдера
│        │       ├── local_llama.py    # Провайдер локального llama-server
│        │       └── external_dashscope.py # Заглушка провайдера DashScope
│        │
│        ├── orchestrator/        # Оркестрация задач
│        │   ├── orchestrator_entry.py  # Точка создания задач
│        │   ├── orchestrator.py        # Фоновый цикл обработки задач
│        │   ├── context_builder.py     # Сборка истории диалога по token-бюджету
│        │   └── response_composer.py   # Генерация финального ответа
│        │
│        ├── services/            # Общие сервисы
│        │   ├── service_metrics.py     # Статусы задач/шагов, метрики и артефакты LLM
│        │   └── tokens_counter.py      # Подсчёт токенов Qwen3.5
│        │
│        └── session_services/    # Управление сессиями
│            └── session_manager.py     # Сессии, привязка актора, сообщения пользователя
│
└── docs/                         # Документация
     ├── architect.md             # Архитектура проекта (English)
     ├── architect_ru.md          # Архитектура проекта (Russian)
     └── ...
