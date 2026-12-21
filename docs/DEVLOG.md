# Kaya Development Log

## 21/12/2026
- Integrated the background task orchestrator from the fork (`main-srv/src/orchestrator/`, `main-srv/src/services/`, `main-srv/src/dialog_services/`), migrated all of them from psycopg2 to psycopg 3 and normalized module versions to `0.1.0`; `main.py` now starts the orchestrator as a daemon thread.
- Added model-aware token counting (`services/tokens_counter.py` + `configs/tokenizers.yaml`): per-model HF `tokenizer.json` for local GGUF/Qwen3.8 and a tiktoken ranks file for Qwen4 (via the `tiktoken` package, added to dependencies).
- Context assembly stays token-budgeted (not message-count limited); `DEFAULT_MAX_TOKENS` aligned to `131072` (half of the 262144 context), safety margin `0.9`.
- Added the LLM layer under `main-srv/src/model_service/`: `model_service.py` router (singleton) and `providers/` (`base.py`, `local_llama.py`, `external_dashscope.py`).
- Added the model routing config `main-srv/configs/model_routing.yaml` and the local llama-server launcher `main-srv/scripts/start_llama-server.sh` (host `0.0.0.0`, context 262144).
- Unified `generate()` signatures: every sampling parameter now has a default (`max_tokens=131072`), so extra/missing prompt parameters no longer crash startup; the payload is built from a whitelist of supported fields.
- The DashScope API key is resolved from the environment → root `.env` (mirroring `db_manager`), never stored in the config.
- Fixed the `enabled: ture` typo and the `qwen3.8*`/`qwen4*` routing patterns in `model_routing.yaml`.
- Normalized `model_service` module versions to `0.1.0`; context defaults are `n_ctx=262144`, `max_tokens=131072`.
- Added the `httpx` dependency to `pyproject.toml` and `main-srv/requirements.txt` (`httpx==0.29.0`).

## 20/12/2026
- Added `pyproject.toml` (Python >=3.13, AGPL-3.0 license, dev dependency: `pytest`).
- Added project architecture trees: `docs/architect.md`, `docs/architect_ru.md`.
- Added development logs: `docs/DEVLOG.md`, `docs/DEVLOG_ru.md`.
- Fixed extra Markdown code fences in `docs/README.md` and `docs/README_ru.md`.
- Added `db/` ignore rule to `.gitignore` and `main-srv/models/.gitkeep` marker file.
- Added `scripts/gguf_tokenizer.py` (extract `tokenizer.json` from a GGUF model with a `llama-tokenize` round-trip check) and `scripts/gguf_tokenizer.FAQ.md`.
- Added runtime dependencies (numpy, PyYAML, tokenizers) to the shared root `pyproject.toml` and pinned them in `main-srv/requirements.txt` (dev: pytest).
- Added the `scripts/` section to the architecture trees.
- Added a local PostgreSQL 18.7 + pgvector 0.8.7 Docker setup (image `pgvector/pgvector:0.8.7-pg18-trixie`).
- Added DB configs: `main-srv/configs/{docker-compose.yaml, postgresql.conf, pg_hba.conf, postgres_config.yaml}`.
- Added the DB start script: `main-srv/scripts/start-db.sh`.
- DB data is a bind mount to `main-srv/db/pg_data` (git-ignored); configs are mounted read-only via `-c config_file`/`-c hba_file`.
- Added `main-srv/configs/` and `main-srv/scripts/` to the architecture trees.
- Added the agent storage layer under `main-srv/src/`: `main.py` (entry point), `version.py` (version from `pyproject.toml`), and `db_manager/` (`db_manager.py`, `migrations/pg_migration_manager.py`, `migrations/V001_initial.sql`).
- Migrated the DB layer from psycopg2 to **psycopg 3** (`psycopg` + `psycopg-c` 3.3.10); multi-statement SQL migrations now run via `psycopg.ClientCursor`.
- `load_postgres_config()` resolves the DB password (`password_env` key) from the environment or the root `.env` before connecting.
- Aligned `agent_version` seed values in `V001_initial.sql` with the canonical `pyproject.toml` version (0.1.0).
- Added psycopg to `pyproject.toml` and `main-srv/requirements.txt`.
- Normalized all project versions to `0.1.0` (module `__version__`, `V001_initial.sql` seed prompt version, `scripts/gguf_tokenizer.py`).
- Made `AGENT_DB_PASSWORD` resolution robust: env var -> root `.env` -> fallback to connecting without a password (never crashes on startup).

## 19/12/2026
- Added bilingual README (`docs/README.md`, `docs/README_ru.md`).
- Added project license (AGPL-3.0).
- Added Cline project rules (`.clinerules`).
- Updated Qdrant Docker image from v1.20.2 to v1.20.4.

## 18/12/2026
- Initialized the Kaya repository.
- Added `llama.cpp` git submodule pinned to v1.2.0 (7b923e6).
- Created the `main-srv` prototype with a Python 3.13.18 virtual environment.
- Compiled `llama.cpp` for the RTX 5060 Ti (compute 120a) targeting Qwen3.5-9b.
- Updated pyenv to 2.9.1.
