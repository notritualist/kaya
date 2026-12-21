"""
main-srv/src/services/tokens_counter.py

Model-aware token counting for all LLM providers.

Responsibilities:
- Resolve a per-model tokenizer by model name from configs/tokenizers.yaml.
- Load two tokenizer backends:
  * HuggingFace tokenizer.json via the `tokenizers` package (local GGUF models
    and the qwen3.8 API model);
  * OpenAI tiktoken BPE ranks file (.model/.tiktoken) via the `tiktoken` package
    (the qwen4 API model).
- Count tokens without BOS/EOS, matching each model's context usage.
- Cache tokenizers per model and cache token counts (LRU).
- Fall back to a rough 1 token ≈ 4 chars estimate on errors.
"""

__version__ = "0.1.0"
__description__ = "Model-aware token counting via HF tokenizer.json and tiktoken ranks"

import logging
from pathlib import Path
from functools import lru_cache
from typing import Any, Optional, cast

import yaml

# Логгер для модуля. Подхватит настройки из main.py (файл + консоль).
logger = logging.getLogger(__name__)

# Корень сервера main-srv (tokens_counter.py → services → src → main-srv).
_CURRENT_FILE = Path(__file__).resolve()
_PROJECT_ROOT = _CURRENT_FILE.parent.parent.parent
_MODELS_DIR = _PROJECT_ROOT / "models"
_TOKENIZERS_CONFIG = _PROJECT_ROOT / "configs" / "tokenizers.yaml"

# Регулярное выражение по умолчанию для tiktoken-токенизатора Qwen4.
# Совпадает с qwen35 из scripts/gguf_tokenizer.py (как в llama.cpp).
DEFAULT_TIKTOKEN_PATTERN = (
    r"(?i:'s|'t|'re|'ve|'m|'ll|'d)|[^\r\n\p{L}\p{N}]?[\p{L}\p{M}]+|\p{N}|"
    r" ?[^\s\p{L}\p{M}\p{N}]+[\r\n]*|\s*[\r\n]+|\s+(?!\S)|\s+"
)

# Кэш загруженных токенизаторов по абсолютному пути файла.
_tokenizer_cache: dict[str, Any] = {}
# Кэш конфигурации токенизаторов (читается с диска один раз).
_tokenizer_config_cache: Optional[dict] = None


class _TokenizerAdapter:
    """Единый интерфейс поверх HF-токенизатора и tiktoken-энкодера."""

    def __init__(self, kind: str, backend: Any):
        self.kind = kind
        self.backend = backend

    def encode(self, text: str) -> list[int]:
        """Возвращает список ID токенов без специальных токенов (BOS/EOS)."""
        if self.kind == "tiktoken":
            return list(self.backend.encode(text))
        return list(self.backend.encode(text, add_special_tokens=False).ids)

    def decode(self, ids: list[int]) -> str:
        """Декодирует список ID токенов обратно в текст."""
        if self.kind == "tiktoken":
            return self.backend.decode(ids)
        return self.backend.decode(ids, skip_special_tokens=True)


def _load_tokenizer_config() -> dict:
    """Читает configs/tokenizers.yaml и возвращает секцию models (с кэшем)."""
    global _tokenizer_config_cache
    if _tokenizer_config_cache is not None:
        return _tokenizer_config_cache

    if not _TOKENIZERS_CONFIG.exists():
        logger.warning("Tokenizer config not found: %s", _TOKENIZERS_CONFIG)
        _tokenizer_config_cache = {}
        return _tokenizer_config_cache

    with _TOKENIZERS_CONFIG.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    models = data.get("models") or {}
    _tokenizer_config_cache = cast(dict, models)
    logger.info("Tokenizer config loaded: %d model(s)", len(_tokenizer_config_cache))
    return _tokenizer_config_cache


def _infer_kind(path: Path) -> str:
    """Определяет тип токенизатора по расширению файла."""
    if path.suffix.lower() in (".model", ".tiktoken"):
        return "tiktoken"
    return "huggingface"


def _find_tokenizer_by_stem(model_name: str) -> Optional[Path]:
    """Ищет токенизатор по имени модели (запасной путь без конфига)."""
    stem = Path(model_name).stem  # "Qwen3.5-9B-UD-Q4_K_XL.gguf" -> "Qwen3.5-9B-UD-Q4_K_XL"
    if not stem or not _MODELS_DIR.exists():
        return None
    candidates = sorted(_MODELS_DIR.rglob(f"{stem}.tokenizer.json"))
    return candidates[0] if candidates else None


def _resolve_tokenizer(model_name: Optional[str]) -> Optional[dict]:
    """
    Возвращает спецификацию токенизатора для модели или None.

    Порядок поиска:
    1. Явная запись в configs/tokenizers.yaml (primary).
    2. Поиск файла "<stem>.tokenizer.json" в models/ (fallback).
    3. Первый доступный HF-токенизатор в models/ (аварийный default).

    Returns:
        dict {'file': Path, 'kind': str, 'pattern': str|None} или None.
    """
    config = _load_tokenizer_config()
    name = (model_name or "").strip()

    spec = config.get(name) if name else None
    if spec:
        file_rel = spec.get("file")
        if file_rel:
            path = (_PROJECT_ROOT / file_rel).resolve()
            kind = (spec.get("type") or _infer_kind(path)).lower()
            return {"file": path, "kind": kind, "pattern": spec.get("pattern")}

    # Запасной путь: поиск по stem модели в каталоге models/.
    if name:
        path = _find_tokenizer_by_stem(name)
        if path:
            return {"file": path, "kind": _infer_kind(path), "pattern": None}

    # Совсем без вариантов: берём первый доступный HF-токенизатор как default.
    if _MODELS_DIR.exists():
        for p in sorted(_MODELS_DIR.rglob("*.tokenizer.json")):
            return {"file": p, "kind": "huggingface", "pattern": None}

    return None


def _load_tiktoken_encoding(path: Path, pattern: Optional[str]):
    """Загружает tiktoken-энкодер из BPE ranks-файла (.model/.tiktoken)."""
    try:
        import tiktoken
        from tiktoken.load import load_tiktoken_bpe
    except ImportError as exc:
        raise RuntimeError(
            "The 'tiktoken' package is required for tiktoken tokenizers. "
            "Run: main-srv/.venv/bin/pip install tiktoken"
        ) from exc

    mergeable_ranks = load_tiktoken_bpe(str(path))
    return tiktoken.Encoding(
        name=path.stem,
        pat_str=pattern or DEFAULT_TIKTOKEN_PATTERN,
        mergeable_ranks=mergeable_ranks,
        special_tokens={},
    )


def _load_hf_tokenizer(path: Path):
    """Загружает HF tokenizer.json через пакет tokenizers (версия 1.x)."""
    try:
        from tokenizers import Tokenizer
    except ImportError as exc:
        raise RuntimeError(
            "Library 'tokenizers' is not installed! "
            "Run: main-srv/.venv/bin/pip install tokenizers"
        ) from exc

    tokenizer = Tokenizer.from_file(str(path))
    # В tokenizers 1.0.0 у Tokenizer нет метода encode() — сначала .compile().
    if hasattr(tokenizer, "compile"):
        return tokenizer.compile()
    return tokenizer


def get_tokenizer(model_name: Optional[str] = None) -> Optional[_TokenizerAdapter]:
    """
    Возвращает токенизатор для модели (лениво загружается и кэшируется).

    Args:
        model_name: имя модели (например "Qwen3.5-9B-UD-Q4_K_XL.gguf").

    Returns:
        _TokenizerAdapter или None, если токенизатор не удалось найти.
    """
    spec = _resolve_tokenizer(model_name)
    if not spec or spec["file"] is None:
        logger.warning("No tokenizer found for model %r", model_name)
        return None

    key = str(spec["file"])
    if key not in _tokenizer_cache:
        if spec["kind"] == "tiktoken":
            backend = _load_tiktoken_encoding(spec["file"], spec["pattern"])
        else:
            backend = _load_hf_tokenizer(spec["file"])
        _tokenizer_cache[key] = _TokenizerAdapter(spec["kind"], backend)
        logger.info(
            "Tokenizer loaded for model %r: %s (%s)",
            model_name,
            spec["file"].name,
            spec["kind"],
        )

    return _tokenizer_cache[key]


@lru_cache(maxsize=4096)
def count_tokens(text: str, model_name: Optional[str] = None) -> int:
    """
    Подсчитывает количество токенов в тексте для указанной модели.

    Особенности:
    - Пустой текст = 0 токенов (быстрая проверка без вызова токенизатора).
    - Не добавляет специальные токены (BOS/EOS), как это делает llama.cpp.
    - Результаты кэшируются (LRU на 4096 уникальных пар «текст + модель»).

    Args:
        text: текст для анализа.
        model_name: имя модели, чьим токенизатором считать (None = default).

    Returns:
        Количество токенов. При ошибке — грубая оценка 1 токен ≈ 4 символа.
    """
    if not text:
        return 0

    try:
        tokenizer = get_tokenizer(model_name)
        if tokenizer is None:
            return _rough_estimate(text)
        return len(tokenizer.encode(text))

    except Exception as exc:
        logger.error("Token counting error for model %r: %s", model_name, exc, exc_info=True)
        return _rough_estimate(text)


def _rough_estimate(text: str) -> int:
    """Грубая оценка количества токенов (1 токен ≈ 4 символа)."""
    estimated = max(1, len(text) // 4)
    logger.warning("Using an estimate: ~%d tokens (fallback)", estimated)
    return estimated

