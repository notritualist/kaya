# Kaya Architecture — File Tree

kaya/
├── .gitignore              # Files excluded from the repository
├── .gitmodules             # Git submodule definitions
├── LICENSE                 # Project license (AGPL-3.0)
├── pyproject.toml          # Project and dependency configuration
├── docs/                   # Documentation
│   ├── README.md               # Project overview (English)
│   ├── README_ru.md            # Project overview (Russian)
│   ├── DEPLOYMENT_0.1.0.md     # Local deployment guide, release 0.1.0 (English)
│   ├── DEPLOYMENT_0.1.0_ru.md  # Local deployment guide, release 0.1.0 (Russian)
│   ├── architect.md            # Project file tree (English)
│   ├── architect_ru.md         # Project file tree (Russian)
│   ├── DEVLOG.md               # Short changelog for GitHub (English)
│   └── DEVLOG_ru.md            # Short changelog (Russian)
├── scripts/                # Project helper scripts
│   ├── gguf_tokenizer.py       # Extract tokenizer.json from GGUF and verify via llama-tokenize
│   └── gguf_tokenizer.FAQ.md   # Short FAQ for the script (English + Russian)
├── emb-srv/                # Embedding server for semantic memory (Qwen3-Embedding-4B)
│   ├── models/             # Embedding model weights (not in git, except .gitkeep)
│   │   ├── .gitkeep
│   │   └── Qwen3-Embedding-4B-Q8_0.gguf  # Qwen3-Embedding-4B Q8_0 model (not in git)
│   ├── scripts/            # emb-srv scripts
│   │   └── gpu-thermal-guard.sh  # GPU thermal guard: stops llama-server at >= 83°C
│   ├── systemd/            # emb-srv systemd units
│   │   ├── llama-server.service          # Embedding llama-server (port 8081, --embedding, pooling last, q8_0 KV)
│   │   ├── gpu-thermal-guard.service     # Thermal guard autostart
│   │   └── nvidia-persistent-mode.service # Persistence mode + 100 W power limit
│   ├── tests/              # Helper test scripts for the server
│   │   └── test_emb__llama-models.sh     # Manual launcher for the embedding llama-server
│   └── llama.cpp/          # llama.cpp git submodule (v1.2.0), build for arch 75 (GTX 1660+)
└── main-srv/               # Main physical server of the agent
    ├── requirements.txt    # Pinned runtime deps (numpy, PyYAML, tokenizers, psycopg 3, httpx, tiktoken, prompt_toolkit, qdrant-client)
    ├── configs/            # Local database configs (PostgreSQL + pgvector, Qdrant)
    │   ├── docker-compose.yaml   # kaya_db_postgres (pgvector, 5432) and kaya_db_qdrant (6333/6334) services
    │   ├── postgresql.conf       # PostgreSQL tuning for SSD
    │   ├── pg_hba.conf           # Access rules (trust — local development)
    │   ├── postgres_config.yaml  # Agent PostgreSQL connection settings
    │   ├── qdrant_config.yaml    # Qdrant connection settings and kaya_db collection params (2560d)
    │   ├── model_routing.yaml    # LLM routing rules and provider settings
    │   ├── tokenizers.yaml       # model → tokenizer file mapping for token counting
    │   └── emb-srv_config.yaml   # Embedding server address (host/port)
    ├── scripts/            # main-srv scripts
    │   ├── start-db.sh     # Start PostgreSQL and Qdrant, wait until ready
    │   ├── create_qdrant_collection.py  # Manual script to create the Qdrant collection (2560d)
    │   └── start_llama-server.sh  # Launch local llama.cpp server for Qwen3.5
    ├── models/             # Model weights and tokenizers (not in git, except .gitkeep)
    │   ├── qwen3_5/        # Local Qwen3.5 GGUF models + extracted tokenizer.json
    │   ├── qwen3_8/        # tokenizer.json for the Qwen3.8 API model (bf16)
    │   └── qwen4/          # tiktoken ranks file for the Qwen4 API model
    ├── src/                # Agent source code (import root)
    │   ├── main.py         # Entry point: logging + Postgres schema check + dangling-session close + state init + orchestrator + console
    │   ├── version.py      # Agent version loaded from pyproject.toml
    │   ├── db_manager/     # Agent storage (PostgreSQL + Qdrant)
    │   │   ├── db_manager.py            # PostgreSQL config/schema + Qdrant config/collection
    │   │   └── migrations/              # Schema migrations
    │   │       ├── pg_migration_manager.py  # Applies pending SQL migrations (ClientCursor)
    │   │       ├── V001_initial.sql         # Single base migration: full schema, enums, triggers, seeds (state machine, LLM metrics, sessions, settings, prompts, artifacts)
    │   │       └── V002_semantic_memory.sql # Semantic memory (phase 1): schema semantic_memory, candidates sm_row, extraction log, dictionaries, settings.semantic_memory, task/step types, worker prompts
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
    │   │   ├── console_notices.py       # Owner console notices: notice text builder and printing from background threads
    │   │   └── local_place.py           # Local host date/time (Debian) for the system prompt
    │   ├── dialog_services/ # Dialogue lifecycle
    │   │   └── dialogue_manager.py      # Timeouts, rotation, dialogue topics, semantic extraction signal on close
    │   ├── interfaces/     # User interaction interfaces
    │   │   └── console_interface.py     # Console (prompt_toolkit, hotkeys, wait stub, patch_stdout for owner notices)
    │   ├── session_services/ # Sessions and user messages
    │   │   └── session_manager.py       # Actor binding, sessions, agent-response waiting
    │   ├── state_services/ # Global agent state (off/sleep/active)
    │   │   └── agent_state.py           # State lifecycle, sleep threshold, user traceability
    │   └── memory/         # Agent semantic memory
    │       └── semantic_memory/     # Semantic memory (candidates, extraction, normalization)
    │           ├── settings.py          # settings.semantic_memory constants and loader
    │           ├── hashing.py           # Content hash and normalization guard (numbers/names/negations)
    │           ├── extraction.py        # Extraction rules: chunking, context header, quote, anti-echo, source rules by knowledge class, dictionary type rendering into the prompt
    │           ├── normalization.py     # Candidate versioning: no-op by hash / new version
    │           ├── facade.py            # DB access: raw candidates, classification, tasks, prompts, dictionaries
    │           └── workers/             # Semantic memory workers (sleep mode)
    │               ├── common.py            # Shared LLM call + metrics/artifacts
    │               ├── extract_semantics.py # Extraction worker (semantic_extraction, raw candidates without type)
    │               ├── classify.py          # Classification worker driven by the node_types dictionary (semantic_classify, no CoT)
    │               └── normalize.py         # Normalization worker (semantic_normalization)
    ├── tests/              # Unit tests (pytest, pure logic without DB)
    │   ├── conftest.py
    │   ├── test_hashing.py
    │   ├── test_extraction.py
    │   ├── test_normalization.py
    │   └── test_console_notices.py
    └── llama.cpp/          # llama.cpp git submodule (v1.2.0), local LLM inference