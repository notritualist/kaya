#!/bin/bash
# Start Qwen3-Embedding-4B on the emb-srv llama.cpp submodule build (arch 75).

set -euo pipefail

# Каталог этого скрипта и каталог emb-srv/ (рядом лежат сабмодуль llama.cpp и models/)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EMB_SRV_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

# Путь к уже скомпилированному серверу из сабмодуля emb-srv/llama.cpp
SERVER_BIN="${EMB_SERVER_BIN:-$EMB_SRV_DIR/llama.cpp/build/bin/llama-server}"

# Модель лежит в emb-srv/models/ (веса в git не хранятся)
MODEL_PATH="${EMB_MODEL_PATH:-$EMB_SRV_DIR/models/Qwen3-Embedding-4B-Q8_0.gguf}"

if [[ ! -f "$SERVER_BIN" ]]; then
  echo "❌ Server not found: $SERVER_BIN" >&2
  echo "   Build the emb-srv/llama.cpp submodule first (arch 75)." >&2
  exit 1
fi
if [[ ! -f "$MODEL_PATH" ]]; then
  echo "❌ Model not found: $MODEL_PATH" >&2
  exit 1
fi

echo "🚀 Launching embedding server..."
echo "   Model: $MODEL_PATH"
echo "   Server: $SERVER_BIN"

exec "$SERVER_BIN" \
  -m "$MODEL_PATH" \
  --embedding \
  --pooling last \
  -c 4096 \
  -b 512 \
  -ub 512 \
  -ngl -1 \
  --cache-type-k q8_0 \
  --cache-type-v q8_0 \
  --host 0.0.0.0 \
  --port 8081
