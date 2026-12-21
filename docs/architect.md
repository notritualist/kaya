# Kaya Architecture — File Tree

kaya/
├── .gitignore              # Files excluded from the repository
├── .gitmodules             # Git submodule definitions
├── LICENSE                 # Project license (AGPL-3.0)
├── pyproject.toml          # Project and dependency configuration
├── docs/                   # Documentation
│   ├── README.md           # Project overview (English)
│   ├── README_ru.md        # Project overview (Russian)
│   ├── architect.md        # Project file tree (English)
│   ├── architect_ru.md     # Project file tree (Russian)
│   ├── DEVLOG.md           # Short changelog for GitHub (English)
│   └── DEVLOG_ru.md        # Short changelog (Russian)
├── scripts/                # Project helper scripts
│   ├── gguf_tokenizer.py       # Extract tokenizer.json from GGUF and verify via llama-tokenize
│   └── gguf_tokenizer.FAQ.md   # Short FAQ for the script (English + Russian)
└── main-srv/               # Main physical server of the agent
    ├── requirements.txt    # Pinned runtime deps (numpy, PyYAML, tokenizers, psycopg 3, httpx)
    ├── configs/            # Local PostgreSQL 18 + pgvector configs
    │   ├── docker-compose.yaml   # kaya_db_postgres service (pgvector, port 5432, bind mount db/pg_data)
    │   ├── postgresql.conf       # PostgreSQL tuning for SSD
    │   ├── pg_hba.conf           # Access rules (trust — local development)
    │   ├── postgres_config.yaml  # Agent DB connection settings
    │   └── model_routing.yaml    # LLM routing rules and provider settings
    ├── scripts/            # main-srv scripts
    │   ├── start-db.sh     # Start PostgreSQL and wait until ready
    │   └── start_llama-server.sh  # Launch local llama.cpp server for Qwen3.5
    ├── src/                # Agent source code (import root)
    │   ├── main.py         # Entry point: logging setup + Postgres schema check
    │   ├── version.py      # Agent version loaded from pyproject.toml
    │   ├── db_manager/     # Agent storage (PostgreSQL, psycopg 3)
    │       ├── db_manager.py            # Load Postgres config + ensure schema ready
    │       └── migrations/              # Schema migrations
    │           ├── pg_migration_manager.py  # Applies pending SQL migrations (ClientCursor)
    │           └── V001_initial.sql         # Initial schema, enums, triggers, seeds
    │   └── model_service/  # LLM routing + provider implementations
    │       ├── model_service.py          # ModelService router (singleton)
    │       └── providers/                # Concrete LLM providers
    │           ├── base.py               # Abstract LLMProvider interface
    │           ├── local_llama.py        # Local llama-server provider (HTTP)
    │           └── external_dashscope.py # DashScope provider (OpenAI-compatible, stub)
    └── llama.cpp/          # llama.cpp git submodule (v1.2.0), local LLM inference