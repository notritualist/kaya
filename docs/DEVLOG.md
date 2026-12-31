# Kaya Development Log

## 31/12/2026
- System prompt `agent_core_identity` (base migration `V001_initial.sql`, no new migration added): the trailing block `<Текущие_дата_и_время>` was renamed to `<Моё_текущее_время>` and got one clarifying line "Это моё собственное текущее время — время моей системы, а не пользователя" so Kaya can tell her own time from the user's. The rendering code is unchanged (`{{current_datetime}}` still substitutes the host's local date/time via `services/local_place.py`). The same text was synced into the live DB with an idempotent `UPDATE` (text md5 matches the seed).
- Brought Qdrant (vector DB) to a consistent setup: Docker service `kaya_db_qdrant` on image `qdrant/qdrant:v1.21.0` with bind mounts `main-srv/db/qdrant_data` and `main-srv/db/qdrant_snapshots`; fixed the `/healthz` wait comment/timeout, container names and snapshots dir typo in `start-db.sh`; reduced `configs/qdrant_config.yaml` to a client config (`host 127.0.0.1`, `port 6333`, collection `kaya_db` 2560d, `wal_segments_ahead: 0`).
- Added `load_qdrant_config()` and `ensure_qdrant_collection()` in `db_manager.py` (INT8 quantization, `on_disk_payload`); kept `create_qdrant_collection.py` as a manual script; added `qdrant-client==1.21.0` to dependencies; smoke test: collection is created and idempotent.

- Assembled the physical embedding server `emb-srv` (ASUS PRIME Z370-P, i5-8400, 16 GB RAM in slots DIMM_A2/B2, 250 GB SSD, GTX 1660+ 6 GB, 4U case; NVIDIA driver 580.196.11, CUDA 13.0, toolkit 13.5.1) and launched `llama-server` serving local `Qwen3-Embedding-4B-Q8_0` via `llama.cpp` 1.2.0 (arch 75) for the semantic memory stage.
- Added systemd units under `emb-srv/systemd/`: `llama-server.service` (embeddings: `--embedding --pooling last --ctx-size 4096 --cache-type-k/v q8_0 --host 0.0.0.0 --port 8081`, `Restart=no`), `nvidia-persistent-mode.service` (persistence mode + 100 W power limit) and `gpu-thermal-guard.service`; thermal guard script `emb-srv/scripts/gpu-thermal-guard.sh` (stops the server at `>= 83°C`); config `main-srv/configs/emb-srv_config.yaml` (`192.168.100.3:8081`).
- Added the `emb-srv/llama.cpp` git submodule (llama.cpp v1.2.0, commit 7b923e6), compiled separately on emb-srv for arch 75; the `llama-server.service` unit and the test script now use the binary inside the submodule.
- Bumped the project version `0.1.0 -> 0.2.0` (moving to the semantic memory stage).

## 27/12/2026
- Prepared the **0.1.0** release: `docs/README.md` and `docs/README_ru.md` now document the current 0.1.0 functionality (console loop, PostgreSQL storage + single base migration, background orchestrator with crash recovery, `off/sleep/active` state machine, strict local + external LLM routing, token-budgeted context, sessions/dialogues, unified LLM metrics/artifacts, prompt placeholders) while keeping the original project intent; the roadmap's next stage (Phase 1) is now the agent semantic memory.
- Added local deployment guides tied to the release: `docs/DEPLOYMENT_0.1.0.md` (English) and `docs/DEPLOYMENT_0.1.0_ru.md` (Russian) — how to deploy Kaya 0.1.0 locally with either a local `Qwen3.5-9B` on `llama.cpp` (GPU) or a DashScope API model (no GPU).
- Aligned the `httpx` constraint in `pyproject.toml` (`>=0.29.0`) with the pinned `0.29.0` in `main-srv/requirements.txt`.
- Console startup banner (`_print_welcome` in `interfaces/console_interface.py`) now shows the `Ctrl+N` hint — start a new thematic dialogue (new dialogue / new topic).
- Merged all PostgreSQL migrations into a single base migration `V001_initial.sql` (V002–V005 folded in, the separate files removed): the schema is now created in one pass — `state` schema; `llm_source`/`llm_finish_reason`/`agent_state_type`/`lifecycle_change_reason`/`execution_mode` ENUMs; `metrics.llm_metrics` (with `source`/`provider`/`finish_reason`/`external_request_id`/`usage_extra` and filter indexes); `users.sessions` with `sleep_duration` and no `updated_at` trigger; `orchestrator.task_types.execution_mode`; `state.agent_lifecycle`; and seeds (`response_wait_timeout_seconds = 1200`, `sleep_after_inactive_minutes = 15`). `metrics.llm_artifacts` no longer has `reasoning_id`. Verified on a separate fresh test DB (port 5433): the single V001 applies cleanly, `architect.schema_version` has exactly one applied row, and a re-run reports the schema up to date; the live DB was left untouched.
- Added the global agent state machine `off/sleep/active` (migration `V005_agent_state.sql`, applied): `state` schema; ENUMs `public.agent_state_type`, `public.lifecycle_change_reason`, `public.execution_mode`; table `state.agent_lifecycle` with a partial unique index for the single open record (`lifecycle_active_global`) and a nullable `actor_id` for user traceability; `orchestrator.task_types.execution_mode` (two values `sleep`/`active`; initial mapping: user answer — `active`, vectorizations — `sleep`); setting `settings.state.sleep_after_inactive_minutes = 10`.
- New package `main-srv/src/state_services/agent_state.py`: state read/switch (`get_current_state`, `enter_state`), `close_dangling_state()` (closes a dangling record after a crash + initial `sleep`), `shutdown()` (`off`), `get_sleep_after_minutes()`, `has_recent_activity()`, `has_pending_active_task()`, `get_actor_of_pending_active_task()`, `has_running_task()`.
- Orchestrator: single slot `_composer_busy` -> `_task_busy`; on a free slot the loop switches `sleep/off -> active` when a pending `active` task exists (with `actor_id` traceability) and `active -> sleep` when no dialogue activity remains; tasks are selected by `execution_mode` matching the current state; the running task is always finished before switching state.
- `main.py`: `close_dangling_state()` on startup and `shutdown('system_shutdown')` in `finally`. `console_interface.py`: when a background task is running, an English wait stub `⏳ Please wait a moment, I need to finish my tasks...`.
- Verified by a smoke pipeline against the live DB (temporary data removed): migration, transitions, actor traceability, crash simulation, mode-based task selection, `shutdown -> off`.

## 25/12/2026
- Added the current local host date/time (Debian) substitution into the system prompt via the `{{current_datetime}}` placeholder. The new module `main-srv/src/services/local_place.py` (`get_local_datetime_string()`) returns local date and time (e.g., `2026-12-25 19:42:03`); a user location is planned to be added there later. The substitution is performed by `_render_system_prompt()` in `response_composer`: if a prompt text has no placeholder (procedural prompts), the text stays unchanged. The `<Текущие_дата_и_время>` block was appended to the end of the `agent_core_identity` system prompt (both in the `V001_initial.sql` seed and in the current DB) — at the very end so the static prompt prefix stays in the llama.cpp KV cache.
- Fixed the external model name mismatch: `orchestrator.prompts.params` (`agent_core_identity`) had `model_name='Qwen3.8-27b'` while `model_routing.yaml` uses the exact name `qwen3.8-27b`. With strict routing this produced `No provider found for model 'Qwen3.8-27b'`, and `get_model_info()` returned empty (`n_ctx=32768` -> `available=0`, message trimming). The DB `model_name` was aligned to `qwen3.8-27b`.
- `DashScopeProvider` now accepts `enable_thinking` in the llama-style form (`chat_template_kwargs.enable_thinking`) as well; `enable_thinking` was added to the `safe_params` whitelist in `response_composer`.
- Unified LLM metrics for local and external APIs via a single migration `V004_llm_metrics.sql` (applied, `architect.schema_version` -> `V004`): `metrics.llm_internal` -> `metrics.llm_metrics`, PK/indexes/FKs renamed, comments refreshed; strict ENUMs `public.llm_source` (`local-api`/`external-api`) and `public.llm_finish_reason` added; columns `source`, `provider`, `finish_reason`, `external_request_id`, `usage_extra` (JSONB) and filter indexes (`source`, `provider`, `total_tokens`, composite `source+provider+model`) added; the redundant `reasoning_id` column/index was dropped from `metrics.llm_artifacts`.
- `model_routing.yaml` switched to exact model names (no `*` masks, no fallback): an unknown model returns "No provider found for model"; every provider has a `source` flag (`local-api`/`external-api`); `ModelService.generate()` returns `provider_name` and `source`.
- Providers return the full raw server/API response (`raw_response`, JSON), stored in `metrics.llm_artifacts.raw_response` instead of the filtered `content` (includes `content`, `reasoning_content`, `usage`, `id`, `timings`).
- Honest timing metrics: for `external-api`, `predicted_per_second`/`prompt_ms`/`prompt_per_token_ms`/`prompt_per_second`/`net_latency` are `NULL`, while `resp_time`/`full_time` reflect the real request time; for `local-api` they come from llama-server `timings`. `external_request_id` and `usage_extra` are filled for `local-api` too (`id`, full `timings`). Providers normalize `finish_reason` to the ENUM.
- `DashScopeProvider` (external OpenAI-compatible API) is implemented for real instead of a stub: HTTP call with retry/backoff, parsing of `usage`/`reasoning_content`/`finish_reason`/`id`, `prompt_tokens_details`/`completion_tokens_details`/`system_fingerprint` -> `usage_extra`, client-side `full_time` measurement.
- Smoke tests: local `Qwen3.5-9B-UD-Q4_K_XL.gguf` -> `source='local-api'`, `provider='local_llama'`; external `qwen3.8-27b` (DashScope) -> `source='external-api'`, `provider='dashscope'`; filtering by `source/provider/model/total_tokens` verified.

## 23/12/2026
- Fixed the `users.sessions.sleep_duration` calculation: idle time is now measured from the real end of the previous session instead of the agent restart moment. `SessionManager.close_dangling_sessions()` now stores the session's last real activity time in `closed_at` (max of `created_at`, the last `dialogues.row_messages.timestamp` and `dialogues.dialogues.last_activity_at`) instead of `NOW()`.
- `SessionManager.create_session()` picks the actor's previous completed session by `created_at`, resolves the real end of `system_restart` sessions from their last activity and computes `sleep_duration` in Python.
- `users.sessions.sleep_duration` now uses the "minutes.seconds" (mm.ss) format: the integer part is minutes and the two digits after the point are seconds (3.16 = 3 min 16 s, 1445.34 = 1445 min 34 s). Timestamps are truncated to seconds (`date_trunc('second', ...)`) so the value matches the visible DB timestamps exactly; `NULL` when there is no previous session, negative deltas are clamped to 0.
- Dropped the `trg_sessions_update_updated_at` trigger on `users.sessions`: `common.update_updated_at_column()` wrote `updated_at = now()` on any `UPDATE` (session close, migrations), so `updated_at` stopped being the last-message timestamp and matched `closed_at`. `updated_at` is now updated explicitly via `SessionManager.update_activity()` only.
- Single migration `V003_sleep_duration_fix.sql`: drops the trigger, backfills `closed_at` for historical `system_restart` sessions (from the last activity), restores `updated_at` from the last message, recalculates `sleep_duration` in mm.ss and updates the column comment. Applied, `architect.schema_version` -> `V003`.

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
- Integrated the full question → answer cycle: `interfaces/console_interface.py` (prompt_toolkit, hotkeys Enter/Alt+Enter/Ctrl+N/Ctrl+D/Ctrl+C) and `session_services/session_manager.py` (actor binding, sessions, dialogues, waiting for the agent response in the DB); `main.py` now runs the console instead of `while True: sleep` and closes dangling sessions on startup.
- Migrated `session_manager.py` from psycopg2 to psycopg 3 (`dict_row`, `Jsonb` for `metadata`); normalized the new module/package versions to `0.1.0`.
- Added the `prompt_toolkit` dependency to `pyproject.toml` and `main-srv/requirements.txt` (`prompt_toolkit==3.0.53`).
- Fixed psycopg 3 issues in the full question → answer cycle: UUID values from the DB (`task_id`, `parent_task_id`, `dialogue_id`, `user_actor_id`, `prompt_id`) are now converted to `str`, otherwise code crashed on `id[:8]` and on `Jsonb` serialization.
- Added `cast(LiteralString, sql)` in `session_manager._query` — removes the psycopg 3 typing error (Pylance).
- `metrics.llm_internal.model` now stores the actual model reported by llama-server (basename of the response `model` field) instead of the logical prompt model name; the `agent_core_identity` prompt in the DB was aligned to `Qwen3.5-9B-UD-Q4_K_XL.gguf`.
- Removed the hardcoded response-wait timeout (320 s) in the console interface: `console_interface` now calls `wait_for_agent_response` without an explicit limit, and `SessionManager` reads it from the new `settings.dialogues.response_wait_timeout_seconds` setting (migration `V002_response_wait_timeout.sql`, default 1200 s, fallback 900 s). Aligned with `local_llama.timeout = 900` in `model_routing.yaml`.
- `wait_for_agent_response` now finishes based on task status: if the generation task became `failed` (e.g., llama-server HTTP timeout), the console immediately raises `RuntimeError` instead of waiting the full timeout.
- Added `reasoning_budget_tokens` / `reasoning_budget_message` passthrough in `local_llama` (extra-params whitelist) so Qwen3.5 reasoning looping can be bounded via prompt params.
- `reasoning_budget_tokens` / `reasoning_budget_message` added to the `safe_params` whitelist in `response_composer`; the `agent_core_identity` prompt (DB) now sets `reasoning_budget_tokens = 25000`.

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
