# Project Structure

agent/
├── pyproject.toml               # Python project: dependencies, version
├── .gitignore                   # Ignored files
│
├── db-srv/                      # Database service
│    ├── configs/
│    │   ├── docker-compose.yaml  # Docker Compose for PostgreSQL and Qdrant
│    │   ├── postgresql.conf      # PostgreSQL configuration
│    │   ├── pg_hba.conf          # PostgreSQL authentication rules
│    │   └── qdrant_config.yaml   # Qdrant configuration
│    └── scripts/
│        ├── start-db.sh          # Script to start all databases
│        └── create_qdrant_collection.py # Script to create collection in agent's qdrant memory optimized for 2560d vectors
├── main-srv/                    # Main server
│    ├── .venv/                  # Python virtual environment
│    │
│    ├── configs/                # Agent configuration files
│    │   ├── postgres_config.yaml  # PostgreSQL connection settings
│    │   ├── qdrant_config.yaml    # Qdrant connection settings
│    │   └── model_routing.yaml    # Model-to-provider routing rules
│    │
│    ├── llama.cpp/               # llama.cpp submodule (fork)
│    │   ├── build/               # Built binaries (ignored by git)
│    │   └── ...                  # llama.cpp sources
│    │
│    ├── logs/                   # Agent operation logs
│    │   └── agent_full.log      # Full log (DEBUG+)
│    │
│    ├── models/                 # LLM models (ignored by git)
│    │   ├── qwen3_5/
│    │   │   └── Qwen3.5-9B-Q4_K_M.gguf # Local LLM model
│    │   │ 
│    │   └── qwen3_5-tokenizer   
│    │       └── tokenizer.json  # Tokenizer for qwen3_5 models
│    │
│    ├── requirements.txt        # .venv dependencies file (main-srv)
│    │
│    ├── scripts/
│    │   └── start_llama-server.sh # Script for launching a local llama-server (API)
│    │
│    └── src/                     # Python source code
│        ├── __init__.py
│        ├── main.py              # Entry point (agent launch)
│        ├── version.py           # Global version from pyproject.toml
│        │
│        ├── db_manager/          # Database management
│        │   ├── __init__.py
│        │   ├── db_manager.py    # Connection to PostgreSQL and Qdrant
│        │   └── migrations/
│        │       ├── __init__.py
│        │       ├── pg_migration_manager.py     # Database migration apply manager
│        │       └── V001_initial.sql            # Initial schema: tables, context settings, LLM artifacts with CoT reference, starting prompt
│        │
│        ├── dialog_services/     # Dialogue lifecycle services
│        │   └── dialogue_manager.py   # Active dialogue, rotation, timeouts, dangling cleanup
│        │
│        ├── interfaces/          # User interaction interfaces
│        │   └── console_interface.py  # Console dialogue: key bindings, session lifecycle
│        │
│        ├── model_service/       # LLM routing and providers
│        │   ├── model_service.py      # Provider router (singleton, YAML rules)
│        │   └── providers/
│        │       ├── base.py           # Abstract LLM provider contract
│        │       ├── local_llama.py    # Local llama-server provider
│        │       └── external_dashscope.py # DashScope provider stub
│        │
│        ├── orchestrator/        # Task orchestration
│        │   ├── orchestrator_entry.py  # Task creation entry point
│        │   ├── orchestrator.py        # Background task loop
│        │   ├── context_builder.py     # Token-budgeted dialogue context builder
│        │   └── response_composer.py   # Final response generation
│        │
│        ├── services/            # Shared services
│        │   ├── service_metrics.py     # Task/step statuses, LLM metrics and artifacts
│        │   └── tokens_counter.py      # Qwen3.5 token counting
│        │
│        └── session_services/    # Session management
│            └── session_manager.py     # Sessions, actor binding, user messages
│
└── docs/                         # Documentation
     ├── architect.md             # Architecture documentation (English)
     ├── architect_ru.md          # Architecture documentation (Russian)
     └── ...
