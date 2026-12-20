#!/usr/bin/env python3
"""
scripts/gguf_tokenizer.py

Extract a HuggingFace `tokenizer.json` from a GGUF model file and verify its
correctness with a round-trip tokenization check against llama.cpp's
`llama-tokenize` tool.

The script reads the tokenizer metadata stored inside the GGUF file
(`tokenizer.ggml.*` keys) and rebuilds a HuggingFace fast-tokenizer JSON
(`tokenizer.json`) that tokenizes text the same way llama.cpp does.

Features:
  * extract a `tokenizer.json` from a GGUF file;
  * save it to a user-selected path;
  * verify it by tokenizing a fixed text corpus with both the extracted
    tokenizer (via the `tokenizers` Python package) and `llama-tokenize`
    (built from llama.cpp) and comparing the resulting token IDs.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

__version__ = "0.1.0"
__description__ = "Extract HuggingFace tokenizer.json from a GGUF model and verify it via llama-tokenize round-trip"

# Логгер для модуля (сообщения — на английском по правилам проекта).
logger = logging.getLogger(__name__)

# Корень проекта — родитель каталога scripts/.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
# Локальная библиотека gguf-py из сабмодуля llama.cpp (читает GGUF без установки).
GGUF_PY_DIR = PROJECT_ROOT / "main-srv" / "llama.cpp" / "gguf-py"
if str(GGUF_PY_DIR) not in sys.path:
    sys.path.insert(0, str(GGUF_PY_DIR))

# Путь по умолчанию к собранному бинарнику llama-tokenize.
DEFAULT_LLAMA_TOKENIZE = PROJECT_ROOT / "main-srv" / "llama.cpp" / "build" / "bin" / "llama-tokenize"

# Значения перечисления gguf.TokenType (см. gguf-py/gguf/constants.py).
TOKEN_TYPE_NORMAL = 1
TOKEN_TYPE_UNKNOWN = 2
TOKEN_TYPE_CONTROL = 3
TOKEN_TYPE_USER_DEFINED = 4
TOKEN_TYPE_UNUSED = 5
TOKEN_TYPE_BYTE = 6

# Типы токенов, которые кладём в model.vocab (базовый словарь).
BASE_TOKEN_TYPES = {TOKEN_TYPE_NORMAL, TOKEN_TYPE_BYTE}
# Типы токенов, которые кладём в added_tokens (добавленные/спец-токены).
ADDED_TOKEN_TYPES = {TOKEN_TYPE_UNKNOWN, TOKEN_TYPE_CONTROL, TOKEN_TYPE_USER_DEFINED}
# UNUSED (5) пропускаем: это паддинг словаря, которого нет в HF tokenizer.json.

# Конфигурация ByteLevel (используется и в decoder, и в post_processor).
BYTELEVEL_CONFIG: dict[str, Any] = {
    "type": "ByteLevel",
    "add_prefix_space": False,
    "trim_offsets": False,
    "use_regex": False,
}

# Соответствие имени пре-токенизатора из GGUF (ключ tokenizer.ggml.pre) и
# оригинальной регулярки из HuggingFace tokenizer.json. Значения взяты из
# комментариев "original regex from tokenizer.json" в src/llama-vocab.cpp.
PRE_TOKENIZER_REGEX: dict[str, str] = {
    "qwen35": r"(?i:'s|'t|'re|'ve|'m|'ll|'d)|[^\r\n\p{L}\p{N}]?[\p{L}\p{M}]+|\p{N}| ?[^\s\p{L}\p{M}\p{N}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+",
    "qwen4": r"(?i:'s|'t|'re|'ve|'m|'ll|'d)|[^\r\n\p{L}\p{N}]?[\p{L}\p{M}]+|\p{N}| ?[^\s\p{L}\p{M}\p{N}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+",
    "qwen2": r"(?i:'s|'t|'re|'ve|'m|'ll|'d)|[^\r\n\p{L}\p{N}]?\p{L}+|\p{N}| ?[^\s\p{L}\p{N}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+",
    "deepseek-r1-qwen": r"(?i:'s|'t|'re|'ve|'m|'ll|'d)|[^\r\n\p{L}\p{N}]?\p{L}+|\p{N}| ?[^\s\p{L}\p{N}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+",
    "llama3": r"(?i:'s|'t|'re|'ve|'m|'ll|'d)|[^\r\n\p{L}\p{N}]?\p{L}+|\p{N}{1,3}| ?[^\s\p{L}\p{N}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+",
    "llama-bpe": r"(?i:'s|'t|'re|'ve|'m|'ll|'d)|[^\r\n\p{L}\p{N}]?\p{L}+|\p{N}{1,3}| ?[^\s\p{L}\p{N}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+",
    "llama-v3": r"(?i:'s|'t|'re|'ve|'m|'ll|'d)|[^\r\n\p{L}\p{N}]?\p{L}+|\p{N}{1,3}| ?[^\s\p{L}\p{N}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+",
    "gpt-2": r"'s|'t|'re|'ve|'m|'ll|'d| ?\p{L}+| ?\p{N}+| ?[^\s\p{L}\p{N}]+|\s+(?!\S)|\s+",
}

# Имена пре-токенизаторов, которые в HF используют ByteLevel со встроенной
# регуляркой (а не отдельный Split). Для них собираем ByteLevel(use_regex=True).
GPT2_STYLE_PRE_NAMES = {"gpt-2", "phi-2", "gpt2"}

# Имена пре-токенизаторов, для которых llama.cpp включает ignore_merges
# (см. присвоения ignore_merges = true в src/llama-vocab.cpp).
IGNORE_MERGES_PRE_NAMES = {
    "minicpm5", "llama3", "llama-v3", "llama-bpe", "falcon3", "falcon-h1",
    "midm-2.0", "jina-v5-nano", "lfm2", "youtu", "qwen4", "glm4", "glm5",
    "tekken", "pixtral", "tekken-num3",
}

# Регулярка "похоже ли значение на простое имя" (qwen35, gpt-2, ...).
# Если значение этому шаблону не соответствует — считаем, что там лежит
# готовая регулярка (старый формат GGUF).
_NAME_LIKE_RE = re.compile(r"[A-Za-z0-9._-]+")

# Тестовые строки для раундтрип-проверки: разные алфавиты, пробелы,
# пунктуация, эмодзи, а также предкомпонованный и разложенный Unicode.
DEFAULT_TEST_TEXTS: list[str] = [
    "Hello, world!",
    "The quick brown fox jumps over the lazy dog.",
    "  leading and trailing spaces  ",
    "tabs\tand newlines\nand CRLF\r\nend",
    "numbers 1234567890 and 3.14159",
    "punctuation: !?.,;:'\"()[]{}<>@#$%^&*-_=+/\\|~`",
    "don't can't it's we're they've I'll I'd",
    "Привет, мир! Русский текст с пунктуацией.",
    "中文测试：你好，世界！",
    "日本語のテスト、カタカナとひらがな。",
    "한국어 테스트입니다.",
    "emoji 😀 🚀 👍 ✅ 🧑‍💻",
    "é (U+00E9) vs e\u0301 (e + U+0301)",
    "mixed: naïve café über façade",
    "code: def foo(x): return x ** 2  # comment",
    "whitespace: a   b\t\tc",
]


def _load_gguf_reader() -> Any:
    """
    Импортирует GGUFReader из локальной библиотеки gguf-py.

    Импорт сделан ленивым, чтобы при отсутствии numpy/gguf выдать понятное
    сообщение, а не стектрейс при старте скрипта.

    Возвращает:
        Класс GGUFReader.
    """
    try:
        from gguf import GGUFReader  # импорт внутри функции: даёт понятную ошибку
    except ModuleNotFoundError as exc:
        logger.error("Failed to import 'gguf' (numpy is required): %s", exc)
        raise SystemExit(2) from exc
    return GGUFReader


def _get_value(reader: Any, key: str, default: Any = None) -> Any:
    """
    Возвращает значение поля GGUF по имени ключа.

    Параметры:
        reader: открытый GGUFReader.
        key: имя ключа, например "tokenizer.ggml.tokens".
        default: значение, если ключ отсутствует.

    Возвращает:
        Значение поля (строка, число, список) либо default.
    """
    field = reader.fields.get(key)
    if field is None:
        return default
    return field.contents()


def _build_normalizer(reader: Any) -> dict[str, Any] | None:
    """
    Собирает секцию normalizer для tokenizer.json по флагам GGUF.

    llama.cpp хранит нормализацию отдельными ключами
    tokenizer.ggml.normalizer.nfc / lowercase / strip_accents.
    Если ключей нет — нормализатор не задаём (None), тогда токенизатор
    ведёт себя так же, как llama.cpp для этого GGUF.
    """
    parts: list[dict[str, Any]] = []
    if _get_value(reader, "tokenizer.ggml.normalizer.nfc"):
        parts.append({"type": "NFC"})
    if _get_value(reader, "tokenizer.ggml.normalizer.lowercase"):
        parts.append({"type": "Lowercase"})
    if _get_value(reader, "tokenizer.ggml.normalizer.strip_accents"):
        parts.append({"type": "StripAccents"})

    if not parts:
        return None
    if len(parts) == 1:
        return parts[0]
    return {"type": "Sequence", "normalizers": parts}


def _split_bytelevel_pre_tokenizer(regex: str) -> dict[str, Any]:
    """
    Собирает пре-токенизатор вида Sequence[Split(regex) + ByteLevel].

    Такой формат используют современные BPE-модели (Qwen, Llama3 и др.):
    сначала текст режется регуляркой, затем каждый кусок кодируется
    byte-level преобразованием.
    """
    return {
        "type": "Sequence",
        "pretokenizers": [
            {
                "type": "Split",
                "pattern": {"Regex": regex},
                "behavior": "Isolated",
                "invert": False,
            },
            {
                "type": "ByteLevel",
                "add_prefix_space": False,
                "trim_offsets": False,
                "use_regex": False,
            },
        ],
    }


def _build_pre_tokenizer(pre_value: str | None) -> dict[str, Any]:
    """
    Собирает секцию pre_tokenizer для tokenizer.json.

    Параметры:
        pre_value: значение ключа tokenizer.ggml.pre из GGUF
                   (имя пре-токенизатора, например "qwen35", или regex).

    Возвращает:
        Словарь конфигурации pre_tokenizer.
    """
    value = (pre_value or "").strip()

    # Старый/нестандартный формат: в ключе лежит готовая регулярка.
    if value and _NAME_LIKE_RE.fullmatch(value) is None:
        return _split_bytelevel_pre_tokenizer(value)

    # GPT-2-семейство: ByteLevel сам применяет встроенную регулярку GPT-2.
    if value in GPT2_STYLE_PRE_NAMES or not value:
        return {
            "type": "ByteLevel",
            "add_prefix_space": False,
            "trim_offsets": False,
            "use_regex": True,
        }

    regex = PRE_TOKENIZER_REGEX.get(value)
    if regex is None:
        logger.warning(
            "Unknown tokenizer.ggml.pre=%r; using ByteLevel built-in regex as fallback.",
            value,
        )
        return {
            "type": "ByteLevel",
            "add_prefix_space": False,
            "trim_offsets": False,
            "use_regex": True,
        }
    return _split_bytelevel_pre_tokenizer(regex)


def extract_from_gguf(gguf_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    Извлекает из GGUF данные токенизатора и пересобирает tokenizer.json.

    Что и откуда берётся (ключи GGUF):
        tokenizer.ggml.model          -> тип токенизатора ("gpt2" = BPE);
        tokenizer.ggml.pre            -> имя пре-токенизатора (регулярка);
        tokenizer.ggml.tokens         -> список всех токенов;
        tokenizer.ggml.token_type     -> тип каждого токена (NORMAL/CONTROL/...);
        tokenizer.ggml.merges         -> BPE-мержи;
        tokenizer.ggml.unknown_token_id -> unk_token;
        tokenizer.ggml.eos/padding/..._token_id -> спец-токены (в конфиг);
        tokenizer.chat_template       -> chat_template (в конфиг).

    Базовый словарь (model.vocab) собирается из токенов типа NORMAL/BYTE,
    добавленные токены (added_tokens) — из CONTROL/USER_DEFINED/UNKNOWN,
    а паддинг типа UNUSED пропускается. Индексы токенов сохраняются как в
    GGUF, чтобы ID при токенизации совпадали с llama.cpp.

    Возвращает:
        Кортеж (tokenizer_dict, tokenizer_config_dict).
    """
    GGUFReader = _load_gguf_reader()
    # Открываем файл только на чтение (mmap, веса в память не грузим).
    reader = GGUFReader(str(gguf_path), "r")

    model_name = (_get_value(reader, "tokenizer.ggml.model") or "").strip().lower()
    if model_name and model_name != "gpt2":
        logger.error(
            "Unsupported tokenizer.ggml.model=%r; only 'gpt2' (BPE) is supported.",
            model_name,
        )
        raise SystemExit(3)

    tokens: list[str] = _get_value(reader, "tokenizer.ggml.tokens") or []
    token_types: list[int] = _get_value(reader, "tokenizer.ggml.token_type") or []
    if not token_types:
        # Если тип не сохранён — считаем все токены обычными.
        token_types = [TOKEN_TYPE_NORMAL] * len(tokens)
    merges: list[str] = _get_value(reader, "tokenizer.ggml.merges") or []
    pre_value = _get_value(reader, "tokenizer.ggml.pre")

    # Раскладываем токены GGUF по секциям HF tokenizer.json.
    vocab: dict[str, int] = {}
    added_tokens: list[dict[str, Any]] = []
    for idx, (token, ttype) in enumerate(zip(tokens, token_types)):
        if ttype in BASE_TOKEN_TYPES:
            vocab[token] = idx
        elif ttype in ADDED_TOKEN_TYPES:
            added_tokens.append(
                {
                    "id": idx,
                    "content": token,
                    "single_word": False,
                    "lstrip": False,
                    "rstrip": False,
                    "normalized": False,
                    # SPECIAL-токены помечаем по типу CONTROL.
                    "special": ttype == TOKEN_TYPE_CONTROL,
                }
            )
        # UNUSED (5) — паддинг словаря, в tokenizer.json его не включаем.

    unk_id = _get_value(reader, "tokenizer.ggml.unknown_token_id")
    unk_token = (
        tokens[unk_id] if isinstance(unk_id, int) and 0 <= unk_id < len(tokens) else None
    )

    pre_name = (pre_value or "").strip()
    ignore_merges = pre_name in IGNORE_MERGES_PRE_NAMES

    tokenizer: dict[str, Any] = {
        "version": "1.0",
        "truncation": None,
        "padding": None,
        "added_tokens": added_tokens,
        "normalizer": _build_normalizer(reader),
        "pre_tokenizer": _build_pre_tokenizer(pre_value),
        "post_processor": dict(BYTELEVEL_CONFIG),
        "decoder": dict(BYTELEVEL_CONFIG),
        "model": {
            "type": "BPE",
            "dropout": None,
            "unk_token": unk_token,
            "continuing_subword_prefix": "",
            "end_of_word_suffix": "",
            "fuse_unk": False,
            "byte_fallback": False,
            "ignore_merges": ignore_merges,
            "vocab": vocab,
            "merges": merges,
        },
    }

    # Опциональный tokenizer_config.json (chat_template и спец-токены).
    config: dict[str, Any] = {}
    chat_template = _get_value(reader, "tokenizer.chat_template")
    if chat_template:
        config["chat_template"] = chat_template
    for gguf_key, cfg_key in (
        ("tokenizer.ggml.eos_token_id", "eos_token"),
        ("tokenizer.ggml.padding_token_id", "pad_token"),
        ("tokenizer.ggml.bos_token_id", "bos_token"),
        ("tokenizer.ggml.unknown_token_id", "unk_token"),
    ):
        tid = _get_value(reader, gguf_key)
        if isinstance(tid, int) and 0 <= tid < len(tokens):
            config[cfg_key] = tokens[tid]

    return tokenizer, config



def resolve_llama_tokenize(explicit: Path | None) -> Path | None:
    """
    Находит бинарник llama-tokenize.

    Порядок поиска: явно указанный путь -> собранный в
    main-srv/llama.cpp/build/bin/llama-tokenize -> PATH системы.
    """
    if explicit is not None:
        return explicit if explicit.is_file() else None
    if DEFAULT_LLAMA_TOKENIZE.is_file():
        return DEFAULT_LLAMA_TOKENIZE
    found = shutil.which("llama-tokenize")
    return Path(found) if found else None


def run_llama_tokenize(llama_bin: Path, gguf_path: Path, text: str) -> list[int]:
    """
    Токенизирует текст эталонным бинарником llama-tokenize и возвращает ID.

    Текст передаётся через stdin в UTF-8; флаги --no-bos, --no-parse-special,
    --no-escape и --ids дают "чистый" список ID без BOS и разбора спец-токенов.
    """
    command = [
        str(llama_bin),
        "-m",
        str(gguf_path),
        "--ids",
        "--no-bos",
        "--no-parse-special",
        "--no-escape",
        "--stdin",
    ]
    result = subprocess.run(command, input=text.encode("utf-8"), capture_output=True)
    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", "replace")
        raise RuntimeError(f"llama-tokenize exited with {result.returncode}: {stderr}")
    stdout = result.stdout.decode("utf-8").strip()
    # llama-tokenize --ids печатает валидный JSON-список, например [1, 2, 3].
    return json.loads(stdout)


def verify_roundtrip(
    gguf_path: Path,
    tokenizer_json_path: Path,
    llama_bin: Path,
    texts: list[str] | None = None,
) -> bool:
    """
    Проверяет извлечённый tokenizer.json раундтрипом через llama-tokenize.

    Для каждой тестовой строки сравниваются ID токенов:
        * извлечённый tokenizer.json (через пакет `tokenizers`);
        * эталон из llama-tokenize (токенизатор самого GGUF).

    Возвращает:
        True — все строки совпали; False — есть расхождения/ошибки.
    """
    texts = texts or DEFAULT_TEST_TEXTS

    try:
        from tokenizers import Tokenizer  # пакет для работы с HF tokenizer.json
    except ModuleNotFoundError as exc:
        logger.error("Python package 'tokenizers' is required for verification: %s", exc)
        return False

    tokenizer = Tokenizer.from_file(str(tokenizer_json_path))
    # Поддержка двух версий пакета `tokenizers`:
    #   0.x — encode() прямо у Tokenizer;
    #   1.x — сначала compile(), затем encode() у CompiledTokenizer.
    # getattr выбран намеренно: в 1.x у Tokenizer нет encode, поэтому прямое
    # обращение не проходит статическую проверку Pylance.
    direct_encode: Any = getattr(tokenizer, "encode", None)
    if direct_encode is not None:
        encode = lambda t: direct_encode(t, add_special_tokens=False).ids  # noqa: E731
    else:
        compiled = tokenizer.compile()
        encode = lambda t: compiled.encode(t, add_special_tokens=False).ids  # noqa: E731

    passed = 0
    failed = 0
    for text in texts:
        hf_ids = encode(text)
        try:
            llama_ids = run_llama_tokenize(llama_bin, gguf_path, text)
        except Exception as exc:  # noqa: BLE001 — сообщаем и продолжаем проверку
            logger.error("llama-tokenize failed on %r: %s", text, exc)
            failed += 1
            continue

        if hf_ids == llama_ids:
            passed += 1
            logger.info("MATCH    %r -> %d tokens", text, len(hf_ids))
        else:
            failed += 1
            logger.error("MISMATCH %r", text)
            logger.error("  extracted tokenizer: %s", hf_ids)
            logger.error("  llama-tokenize:      %s", llama_ids)

    logger.info("Round-trip result: %d passed, %d failed (of %d)", passed, failed, len(texts))
    return failed == 0


def main(argv: list[str] | None = None) -> int:
    """
    Точка входа CLI: извлекает tokenizer.json и запускает проверку.
    """
    parser = argparse.ArgumentParser(
        prog="gguf_tokenizer.py",
        description=(
            "Extract HuggingFace tokenizer.json from a GGUF model and "
            "verify it via llama-tokenize round-trip."
        ),
    )
    parser.add_argument("model", type=Path, help="Path to the GGUF model file.")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Where to save the extracted tokenizer.json "
        "(default: <model_stem>.tokenizer.json next to the model).",
    )
    parser.add_argument(
        "--llama-tokenize",
        type=Path,
        default=None,
        help="Path to the llama-tokenize binary (default: auto-detect).",
    )
    parser.add_argument(
        "--no-verify",
        action="store_true",
        help="Skip the round-trip verification step.",
    )
    parser.add_argument(
        "--write-config",
        action="store_true",
        help="Also write a tokenizer_config.json (chat_template, special tokens).",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable debug logging.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s: %(message)s",
    )

    gguf_path: Path = args.model
    if not gguf_path.is_file():
        logger.error("GGUF model not found: %s", gguf_path)
        return 2

    output_path: Path = args.output or gguf_path.with_suffix(".tokenizer.json")
    output_path.parent.mkdir(parents=True, exist_ok=True)

    logger.info("Reading tokenizer metadata from: %s", gguf_path)
    tokenizer, config = extract_from_gguf(gguf_path)

    with open(output_path, "w", encoding="utf-8") as fh:
        json.dump(tokenizer, fh, ensure_ascii=False, separators=(",", ":"))
    logger.info(
        "Wrote tokenizer.json: %s (%d vocab tokens, %d merges, %d added tokens)",
        output_path,
        len(tokenizer["model"]["vocab"]),
        len(tokenizer["model"]["merges"]),
        len(tokenizer["added_tokens"]),
    )

    if args.write_config and config:
        config_path = output_path.parent / "tokenizer_config.json"
        with open(config_path, "w", encoding="utf-8") as fh:
            json.dump(config, fh, ensure_ascii=False, indent=2)
        logger.info("Wrote tokenizer_config.json: %s", config_path)

    if args.no_verify:
        return 0

    llama_bin = resolve_llama_tokenize(args.llama_tokenize)
    if llama_bin is None:
        logger.error(
            "Could not find llama-tokenize binary; pass --llama-tokenize or use --no-verify."
        )
        return 4

    logger.info("Verifying via llama-tokenize round-trip: %s", llama_bin)
    ok = verify_roundtrip(gguf_path, output_path, llama_bin)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

