# Kaya 0.1.0 — Deployment Guide

> Release **0.1.0** · Local deployment · English
> Русская версия: [DEPLOYMENT_0.1.0_ru.md](DEPLOYMENT_0.1.0_ru.md)

This guide walks through deploying **Kaya 0.1.0** locally and starting your first
conversation. The agent needs **PostgreSQL 18 + pgvector** and an **LLM**. There are
two options for the LLM:

- **Option A — local model** `Qwen3.5-9B` on `llama.cpp` — requires a **GPU**
  (tested on RTX 5060 Ti) and a compiled `llama.cpp`.
- **Option B — external API model** (DashScope, OpenAI-compatible) — **no GPU
  required**: just an API key and one routing setting.

You can start with Option B and switch to Option A later (or vice versa).

## Requirements

| Component | Requirement |
|-----------|-------------|
| OS | Linux (tested on Debian) |
| Python | 3.13+ |
| Docker | Docker + `docker compose` (PostgreSQL) |
| GPU (Option A only) | NVIDIA GPU with CUDA and a compiled `llama.cpp` |
| Network (Option B only) | Outbound HTTPS to the DashScope API |
| RAM | `postgresql.conf` assumes ~32 GB+; lower `shared_buffers`/`effective_cache_size` for smaller machines |

## 1. Clone the repository

```bash
git clone --recurse-submodules https://github.com/notritualist/kaya.git
cd kaya
# if you cloned without submodules:
git submodule update --init --recursive
```

The `llama.cpp` submodule is pinned to v1.2.0 inside `main-srv/llama.cpp`.

## 2. Python virtual environment and dependencies

```bash
python3.13 -m venv main-srv/.venv
main-srv/.venv/bin/pip install -r main-srv/requirements.txt
```

Pinned runtime dependencies: `numpy`, `PyYAML`, `tokenizers`, `psycopg` + `psycopg-c`,
`httpx`, `tiktoken`, `prompt_toolkit`. Dev only: `pytest`.

## 3. Create the `.env` file (project root)

```dotenv
# required — PostgreSQL password (used by docker-compose)
AGENT_DB_PASSWORD=change_me
# optional — needed only for Option B (API model)
DASHSCOPE_API_KEY=sk-...
```

`.env` is git-ignored and is read by both the database layer and the DashScope provider.

## 4. Start PostgreSQL 18 + pgvector

```bash
bash main-srv/scripts/start-db.sh
```

This launch script uses absolute paths under `/opt/kaya`. If you cloned elsewhere,
either edit the paths in `main-srv/scripts/start-db.sh` or run:

```bash
mkdir -p main-srv/db/pg_data
docker compose -p kaya --env-file .env -f main-srv/configs/docker-compose.yaml up -d
```

The container `kaya_db_postgres` creates the role `kaya` and database `kaya_db_postgres`.
All schemas/tables and the `vector` extension are created automatically by the base
migration `V001_initial.sql` on the agent's first start. Data lives in the bind mount
`main-srv/db/pg_data` (git-ignored).

> ⚠️ `pg_hba.conf` uses `trust` for local/LAN development only — not for production.

## 5. Choose the LLM

### Option A — local Qwen3.5-9B (GPU)

1. Build `llama.cpp` with CUDA:

```bash
cd main-srv/llama.cpp
cmake -B build -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=120a
cmake --build build --config Release -j
cd ../..
```
*(Set `CMAKE_CUDA_ARCHITECTURES` to your GPU compute capability; `120a` matches RTX 50-series / Blackwell.)*

2. Download the GGUF model into `main-srv/models/qwen3_5/`:
   `Qwen3.5-9B-UD-Q4_K_XL.gguf` (~6 GB).

3. Extract `tokenizer.json` for accurate token counting:

```bash
main-srv/.venv/bin/python scripts/gguf_tokenizer.py \
  main-srv/models/qwen3_5/Qwen3.5-9B-UD-Q4_K_XL.gguf
```

4. Start `llama-server` (port 8081, context 262144):

```bash
bash main-srv/scripts/start_llama-server.sh
```

5. Check the endpoint in `main-srv/configs/model_routing.yaml`:

```yaml
providers:
  local_llama:
    base_url: "http://192.168.100.1:8081/v1/chat/completions"
```

Set `base_url` to your llama-server address (e.g. `http://127.0.0.1:8081/v1/chat/completions` for the same machine).

6. Ensure the dialogue model is the local GGUF (default in the seed). If needed:

```sql
UPDATE orchestrator.prompts
SET params = jsonb_set(params, '{model_name}', '"Qwen3.5-9B-UD-Q4_K_XL.gguf"')
WHERE name = 'agent_core_identity';
```

### Option B — external API model (no GPU)

1. Put `DASHSCOPE_API_KEY` into `.env` (step 3).

2. Point the dialogue model at an API model by its **exact** routing name
   (`qwen3.8-27b` or `qwen4-35b-a3b`):

```sql
UPDATE orchestrator.prompts
SET params = jsonb_set(params, '{model_name}', '"qwen3.8-27b"')
WHERE name = 'agent_core_identity';
```

Routing is strict and exact — add new models only in `main-srv/configs/model_routing.yaml`
(exact names, no wildcards). The API key is never stored in config.

3. (Recommended) place the API model tokenizer for accurate token counting:
   `main-srv/models/qwen3_8/Qwen3.8_27b_tokenizer.json` (HF `tokenizer.json`).
   If a tokenizer file is missing, token counting falls back to a rough estimate (1 token ≈ 4 chars).

## 6. Run the agent

```bash
cd main-srv/src
../.venv/bin/python main.py
```

Run from `main-srv/src` so the flat module imports (`version`, `db_manager`,
`orchestrator`, ...) resolve. On start the agent applies/checks the DB schema, closes
dangling sessions/tasks/state after a crash, initializes the `sleep` state, starts the
background orchestrator and opens the console.

### Console hotkeys

| Key | Action |
|-----|--------|
| `Enter` | send message |
| `Alt+Enter` | new line |
| `Ctrl+N` | start a new thematic dialogue (new topic) |
| `Ctrl+D` / `exit` / `выход` | quit |

## What you get in 0.1.0

- Console question → answer loop with session/dialogue history in PostgreSQL.
- Background task orchestrator with crash recovery and `off / sleep / active` agent state machine.
- LLM routing: local `llama-server` (`local-api`) and external DashScope (`external-api`).
- Model-aware token counting and token-budgeted context assembly.
- Unified LLM metrics (`metrics.llm_metrics`) and full artifacts (`metrics.llm_artifacts`).
- System prompt placeholders: `{{current_datetime}}`, `{{knowledge_self}}`, `{{knowledge_user}}`, `{{knowledge_topic}}`.

## Logs & where to look

| What | Where |
|------|-------|
| Full log (DEBUG+) | `main-srv/logs/agent_full.log` |
| LLM metrics | `metrics.llm_metrics` (filter by `source`, `provider`, `model`) |
| LLM artifacts (raw response) | `metrics.llm_artifacts` |
| Tasks / steps | `orchestrator.orchestrator_tasks` / `orchestrator_steps` |
| Agent state history | `state.agent_lifecycle` |
| DB config | `main-srv/configs/postgres_config.yaml` |
| LLM routing | `main-srv/configs/model_routing.yaml` |
| Tokenizers map | `main-srv/configs/tokenizers.yaml` |

## Troubleshooting

- `No provider found for model '...'` — the `model_name` is not an exact routing rule in
  `model_routing.yaml` (case-sensitive: `qwen3.8-27b`, not `Qwen3.8-27b`).
- Console shows `Agent is thinking...` then fails — check `main-srv/logs/agent_full.log`;
  for Option A verify `llama-server` is up (`curl http://<host>:8081/v1/models`).
- DB connection errors — confirm the container is healthy (`docker ps` → `kaya_db_postgres`)
  and `.env` has `AGENT_DB_PASSWORD`.
