# `gguf_tokenizer.py` — FAQ (English / Русский)

---

## English

### What does it do?
The script extracts the tokenizer metadata stored inside a **GGUF** model file
and rebuilds a HuggingFace `tokenizer.json` that tokenizes text the same way
`llama.cpp` does. It then verifies the result with a **round-trip** check:
the same test strings are tokenized by the extracted `tokenizer.json` (via the
`tokenizers` package) and by `llama-tokenize` (built from llama.cpp), and the
token IDs are compared.

### Requirements (offline)
Declared in the shared root `pyproject.toml` and pinned in `main-srv/requirements.txt`,
installed into the project virtualenv `main-srv/.venv`:

- `numpy` — needed by llama.cpp's local `gguf-py` reader;
- `PyYAML` — imported by `gguf-py` when reading GGUF metadata;
- `tokenizers` — needed for the round-trip verification.

Install:

```bash
main-srv/.venv/bin/pip install -r main-srv/requirements.txt
# offline, from pre-downloaded wheels:
main-srv/.venv/bin/pip install --no-index --find-links ~/Downloads/pip_offline_packages -r main-srv/requirements.txt
```

`gguf-py` is **not** installed as a package; the script adds
`main-srv/llama.cpp/gguf-py` to `sys.path` automatically.

### Usage

```bash
# Extract and verify (default output next to the model: <model_stem>.tokenizer.json)
main-srv/.venv/bin/python scripts/gguf_tokenizer.py \
  main-srv/models/qwen3_5/Qwen3.5-9B-Q4_K_M.gguf

# Choose model path and output path explicitly
main-srv/.venv/bin/python scripts/gguf_tokenizer.py \
  main-srv/models/qwen3_5/Qwen3.5-9B-Q4_K_M.gguf \
  -o /path/to/tokenizer.json

# Also write tokenizer_config.json (chat_template + special tokens)
main-srv/.venv/bin/python scripts/gguf_tokenizer.py model.gguf \
  -o /tmp/qwen/tokenizer.json --write-config

# Skip verification
main-srv/.venv/bin/python scripts/gguf_tokenizer.py model.gguf -o out.json --no-verify

# Explicit llama-tokenize binary
main-srv/.venv/bin/python scripts/gguf_tokenizer.py model.gguf \
  -o out.json --llama-tokenize main-srv/llama.cpp/build/bin/llama-tokenize
```

Options: `model` (GGUF path, required), `-o/--output`, `--llama-tokenize`,
`--no-verify`, `--write-config`, `-v/--verbose`.

Exit codes: `0` success; `1` verification mismatch; `2` model/numpy problem;
`3` unsupported `tokenizer.ggml.model`; `4` llama-tokenize not found.

### Which GGUF keys are read?
| GGUF key | What it gives |
|----------|---------------|
| `tokenizer.ggml.model` | tokenizer type (`"gpt2"` = BPE, only this is supported) |
| `tokenizer.ggml.pre` | pre-tokenizer name (e.g. `qwen35`) -> regex |
| `tokenizer.ggml.tokens` | all token strings |
| `tokenizer.ggml.token_type` | type of each token (NORMAL/CONTROL/USER_DEFINED/UNUSED…) |
| `tokenizer.ggml.merges` | BPE merges |
| `tokenizer.ggml.unknown_token_id` | `unk_token` |
| `tokenizer.ggml.eos/padding/bos_token_id` | special tokens (into `tokenizer_config.json`) |
| `tokenizer.chat_template` | chat template (into `tokenizer_config.json`) |

Reconstruction: `NORMAL`/`BYTE` tokens -> `model.vocab`; `CONTROL`/`USER_DEFINED`/
`UNKNOWN` -> `added_tokens`; `UNUSED` padding is skipped. Token IDs are kept
exactly as in the GGUF, so IDs match `llama.cpp`.

### How does verification work?
A fixed text corpus (ASCII, punctuation, CJK, emoji, decomposed Unicode,
whitespace) is tokenized twice with `add_special_tokens=False`:
1. extracted `tokenizer.json` via `tokenizers`;
2. `llama-tokenize -m model.gguf --ids --no-bos --no-parse-special --no-escape --stdin`.

Each line is reported as `MATCH` or `MISMATCH` with both ID lists.

### Known limitations
- Only BPE (`tokenizer.ggml.model == "gpt2"`) is supported; SPM is not handled.
- GGUF does not store every HF field, so reconstruction is lossy for:
  `scores`, exact `added_tokens` flags (`lstrip/rstrip/single_word/normalized`),
  and normalizer flags. The normalizer is rebuilt only from
  `tokenizer.ggml.normalizer.*` keys; if they are absent (e.g. Qwen3.5),
  the extracted tokenizer has **no** normalizer — exactly like llama.cpp.
  This is why the original Qwen3.5 `tokenizer.json` (with `NFC`) tokenizes
  decomposed `e + U+0301` differently; the verifier detects such mismatch.
- Unknown `tokenizer.ggml.pre` names fall back to the ByteLevel built-in regex.

---

## Русский

### Что делает скрипт?
Скрипт извлекает метаданные токенизатора из файла **GGUF** и заново собирает
HuggingFace `tokenizer.json`, который токенизирует текст так же, как
`llama.cpp`. Затем результат проверяется **раундтрипом**: одни и те же
тестовые строки токенизируются извлечённым `tokenizer.json` (через пакет
`tokenizers`) и бинарником `llama-tokenize` (из llama.cpp), после чего
сравниваются списки ID токенов.

### Зависимости (офлайн)
Объявлены в общем корневом `pyproject.toml` и зафиксированы в `main-srv/requirements.txt`;
устанавливаются в виртуальное окружение проекта `main-srv/.venv`:

- `numpy` — нужен локальному ридеру `gguf-py` из llama.cpp;
- `PyYAML` — импортируется `gguf-py` при чтении метаданных GGUF;
- `tokenizers` — нужен для раундтрип-проверки.

Установка:

```bash
main-srv/.venv/bin/pip install -r main-srv/requirements.txt
# офлайн, из заранее скачанных wheel-файлов:
main-srv/.venv/bin/pip install --no-index --find-links ~/Downloads/pip_offline_packages -r main-srv/requirements.txt
```

`gguf-py` как пакет **не** устанавливается: скрипт сам добавляет
`main-srv/llama.cpp/gguf-py` в `sys.path`.

### Использование

```bash
# Извлечь и проверить (по умолчанию сохраняет рядом с моделью: <модель>.tokenizer.json)
main-srv/.venv/bin/python scripts/gguf_tokenizer.py \
  main-srv/models/qwen3_5/Qwen3.5-9B-Q4_K_M.gguf

# Явно указать путь к модели и путь сохранения
main-srv/.venv/bin/python scripts/gguf_tokenizer.py \
  main-srv/models/qwen3_5/Qwen3.5-9B-Q4_K_M.gguf \
  -o /path/to/tokenizer.json

# Дополнительно сохранить tokenizer_config.json (chat_template и спец-токены)
main-srv/.venv/bin/python scripts/gguf_tokenizer.py model.gguf \
  -o /tmp/qwen/tokenizer.json --write-config

# Пропустить проверку
main-srv/.venv/bin/python scripts/gguf_tokenizer.py model.gguf -o out.json --no-verify

# Указать путь к бинарнику llama-tokenize
main-srv/.venv/bin/python scripts/gguf_tokenizer.py model.gguf \
  -o out.json --llama-tokenize main-srv/llama.cpp/build/bin/llama-tokenize
```

Параметры: `model` (путь к GGUF, обязательный), `-o/--output`,
`--llama-tokenize`, `--no-verify`, `--write-config`, `-v/--verbose`.

Коды выхода: `0` успех; `1` расхождение при проверке; `2` нет модели/numpy;
`3` неподдерживаемый `tokenizer.ggml.model`; `4` не найден `llama-tokenize`.

### Какие ключи GGUF читаются?
| Ключ GGUF | Что даёт |
|-----------|----------|
| `tokenizer.ggml.model` | тип токенизатора (`"gpt2"` = BPE, поддерживается только он) |
| `tokenizer.ggml.pre` | имя пре-токенизатора (например `qwen35`) -> регулярка |
| `tokenizer.ggml.tokens` | все строки токенов |
| `tokenizer.ggml.token_type` | тип каждого токена (NORMAL/CONTROL/USER_DEFINED/UNUSED…) |
| `tokenizer.ggml.merges` | BPE-мержи |
| `tokenizer.ggml.unknown_token_id` | `unk_token` |
| `tokenizer.ggml.eos/padding/bos_token_id` | спец-токены (в `tokenizer_config.json`) |
| `tokenizer.chat_template` | chat-шаблон (в `tokenizer_config.json`) |

Как собирается: токены `NORMAL`/`BYTE` -> `model.vocab`; `CONTROL`/`USER_DEFINED`/
`UNKNOWN` -> `added_tokens`; паддинг `UNUSED` пропускается. ID токенов
сохраняются точно как в GGUF, поэтому совпадают с `llama.cpp`.

### Как работает проверка?
Фиксированный набор тестовых строк (ASCII, пунктуация, CJK, эмодзи,
разложенный Unicode, пробелы) токенизируется дважды с `add_special_tokens=False`:
1. извлечённым `tokenizer.json` через `tokenizers`;
2. командой `llama-tokenize -m model.gguf --ids --no-bos --no-parse-special --no-escape --stdin`.

По каждой строке выводится `MATCH` или `MISMATCH` с обоими списками ID.

### Известные ограничения
- Поддерживается только BPE (`tokenizer.ggml.model == "gpt2"`); SPM не реализован.
- GGUF хранит не все поля HF, поэтому часть данных теряется: `scores`, точные
  флаги `added_tokens` (`lstrip/rstrip/single_word/normalized`) и флаги
  нормализатора. Нормализатор собирается только из ключей
  `tokenizer.ggml.normalizer.*`; если их нет (как у Qwen3.5), у извлечённого
  токенизатора **нормализатора нет** — ровно как в llama.cpp. Поэтому исходный
  Qwen3.5 `tokenizer.json` (с `NFC`) токенизирует разложенный `e + U+0301`
  иначе; верификатор такие расхождения ловит.
- Неизвестное имя `tokenizer.ggml.pre` -> запасной вариант: встроенная
  регулярка ByteLevel.

