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
    ├── requirements.txt    # Pinned runtime deps (numpy, PyYAML, tokenizers, psycopg 3, httpx, tiktoken, prompt_toolkit)
    ├── configs/            # Local PostgreSQL 18 + pgvector configs
    │   ├── docker-compose.yaml   # kaya_db_postgres service (pgvector, port 5432, bind mount db/pg_data)
    │   ├── postgresql.conf       # PostgreSQL tuning for SSD
    │   ├── pg_hba.conf           # Access rules (trust — local development)
    │   ├── postgres_config.yaml  # Agent DB connection settings
    │   ├── model_routing.yaml    # LLM routing rules and provider settings
    │   └── tokenizers.yaml       # model → tokenizer file mapping for token counting
    ├── scripts/            # main-srv scripts
    │   ├── start-db.sh     # Start PostgreSQL and wait until ready
    │   └── start_llama-server.sh  # Launch local llama.cpp server for Qwen3.5
    ├── models/             # Model weights and tokenizers (not in git, except .gitkeep)
    │   ├── qwen3_5/        # Local Qwen3.5 GGUF models + extracted tokenizer.json
    │   ├── qwen3_8/        # tokenizer.json for the Qwen3.8 API model (bf16)
    │   └── qwen4/          # tiktoken ranks file for the Qwen4 API model
    ├── src/                # Agent source code (import root)
    │   ├── main.py         # Entry point: logging + Postgres schema check + dangling-session close + state init + orchestrator + console
    │   ├── version.py      # Agent version loaded from pyproject.toml
    │   ├── db_manager/     # Agent storage (PostgreSQL, psycopg 3)
    │   │   ├── db_manager.py            # Load Postgres config + ensure schema ready
    │   │   └── migrations/              # Schema migrations
    │   │       ├── pg_migration_manager.py  # Applies pending SQL migrations (ClientCursor)
    │   │       ├── V001_initial.sql         # Initial schema, enums, triggers, seeds
    │   │       ├── V004_llm_metrics.sql     # LLM metrics: llm_metrics (ENUM source/finish_reason), raw raw_response without reasoning_id
    │   │       └── V005_agent_state.sql     # Agent state off/sleep/active: state schema, lifecycle, task execution_mode, sleep threshold
    │   ├── model_service/  # LLM routing + provider implementations
    │   │   ├── model_service.py          # ModelService router (singleton)
    │   │   └── providers/                # Concrete LLM providers
    │   │       ├── base.py               # Abstract LLMProvider interface
    │   │       ├── local_llama.py        # Local llama-server provider (HTTP)
    │   │       └── external_dashscope.py # DashScope provider (OpenAI-compatible external API)
    │   ├── orchestrator/   # Background task orchestrator
    │   │   ├── orchestrator.py          # Background loop: state transitions, mode-based task fetch, dispatch
    │   │   ├── orchestrator_entry.py    # Task creation entry point
    │   │   ├── context_builder.py       # Token-budgeted context assembly
    │   │   └── response_composer.py     # Final user response generation
    │   ├── services/       # Shared services
    │   │   ├── service_metrics.py       # Task/step statuses, LLM metrics and artifacts
    │   │   ├── tokens_counter.py        # Token counting (HF tokenizer.json + tiktoken)
    │   │   └── local_place.py           # Local host date/time (Debian) for the system prompt
    │   ├── dialog_services/ # Dialogue lifecycle
    │   │   └── dialogue_manager.py      # Timeouts, rotation, dialogue topics
    │   ├── interfaces/     # User interaction interfaces
    │   │   └── console_interface.py     # Console (prompt_toolkit, hotkeys, background-task wait stub)
    │   ├── session_services/ # Sessions and user messages
    │   │   └── session_manager.py       # Actor binding, sessions, agent-response waiting
    │   └── state_services/ # Global agent state (off/sleep/active)
    │       └── agent_state.py           # State lifecycle, sleep threshold, user traceability
    └── llama.cpp/          # llama.cpp git submodule (v1.2.0), local LLM inference