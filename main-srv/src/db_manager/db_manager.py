"""/main-srv/src/db_manager/db_manager.py

The main module for database configuration and initialization for both
PostgreSQL (connection setup and pending schema migrations) and Qdrant
(connection settings and creation of the agent memory collection).
"""

__version__ = "0.2.0"
__description__ = "Main module for database operations (PostgreSQL and Qdrant)"


import os
import yaml
import logging
from pathlib import Path
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance, VectorParams, HnswConfigDiff,
    OptimizersConfigDiff, ScalarQuantization,
    ScalarQuantizationConfig, ScalarType, WalConfigDiff,
)
from .migrations.pg_migration_manager import PGMigrationManager


# Логгер для этого модуля
logger = logging.getLogger(__name__)


# ============================================================================
# === PostgreSQL ===
# ============================================================================

# Корень проекта kaya (main-srv/src/db_manager/db_manager.py -> /opt/kaya)
PROJECT_ROOT = Path(__file__).parent.parent.parent.parent
# Файл .env в корне проекта (в git не хранится)
DOTENV_PATH = PROJECT_ROOT / ".env"


def _read_env_file_value(dotenv_path: Path, key: str) -> str | None:
    """
    Читает значение переменной из .env-файла (формат KEY=VALUE).

    Простой ручной парсер без внешних зависимостей: пропускает пустые строки и
    комментарии, поддерживает префикс `export`, убирает окружающие кавычки.

    Args:
        dotenv_path: путь к .env-файлу
        key: имя переменной
    Returns:
        str | None: значение переменной или None, если не найдено
    """
    if not dotenv_path.exists():
        return None
    try:
        for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            # Пропускаем пустые строки и комментарии
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, _, value = line.partition("=")
            name = name.strip()
            # Поддержка записи вида "export KEY=VALUE"
            if name.startswith("export "):
                name = name[len("export "):].strip()
            if name == key:
                return value.strip().strip('"').strip("'")
    except Exception as e:
        logger.warning(f"Failed to read .env file {dotenv_path}: {e}")
    return None


def _resolve_postgres_password(database_config: dict) -> dict:
    """
    Подставляет реальный пароль вместо ключа `password_env`.

    В YAML-конфиге пароль не хранится: там указано только имя переменной окружения
    (`password_env`). psycopg.connect() не знает аргумента `password_env`, поэтому
    ключ убирается, а вместо него добавляется обычный `password`.

    Порядок поиска пароля:
    1) переменная окружения процесса (`os.environ`);
    2) корневой `.env` проекта (если переменная задана там).
    Если пароль нигде не найден — запуск НЕ прерывается: пишется предупреждение,
    и подключение идёт без пароля (локально в pg_hba.conf действует trust).

    Args:
        database_config: блок `database` из postgres_config.yaml
    Returns:
        dict: копия конфига, готовая для передачи в psycopg.connect()
    """
    # Делаем копию, чтобы не менять исходный словарь
    config = dict(database_config)

    # Забираем имя переменной окружения и удаляем ключ password_env из конфига
    password_env = config.pop("password_env", None)

    # Если имя переменной задано — ищем пароль
    if password_env:
        # 1) Сначала смотрим в окружение процесса
        password = os.environ.get(password_env)
        # 2) Если там нет — пробуем прочитать из корневого .env
        if password is None:
            password = _read_env_file_value(DOTENV_PATH, password_env)
        # 3) Если так и не нашли — не падаем, работаем без пароля
        if password is None:
            logger.warning(
                f"Postgres password '{password_env}' not found in environment or .env; "
                f"connecting without password (trust auth)."
            )
        else:
            config["password"] = password

    return config


def load_postgres_config(config_path: str | None = None) -> dict:
    """
    Загружает конфигурацию подключения к PostgreSQL из YAML-файла.

    После чтения файла пароль подставляется из переменной окружения или из
    корневого `.env` (см. `_resolve_postgres_password`).

    Args:
        config_path: путь к файлу конфигурации (необязательно)
    Returns:
        dict: словарь параметров подключения для psycopg.connect()
    Raises:
        FileNotFoundError: если файл конфигурации не найден
        Exception: при ошибке парсинга YAML
    """
    # Определяем путь к конфигу: по умолчанию main-srv/configs/postgres_config.yaml
    if config_path is None:
        config_file_path = Path(__file__).parent.parent.parent / "configs" / "postgres_config.yaml"
    else:
        config_file_path = Path(config_path)

    logger.debug(f"Loading Postgres DB configuration from: {config_file_path}")

    # Проверка существования файла
    if not config_file_path.exists():
        error_msg = f"Postgres configuration file not found: {config_file_path}"
        logger.error(error_msg)
        raise FileNotFoundError(error_msg)

    # Загрузка и парсинг YAML
    try:
        with config_file_path.open('r', encoding='utf-8') as f:
            config_data = yaml.safe_load(f)

        # Резолвим пароль (ожидаемо из окружения или .env)
        database_config = _resolve_postgres_password(config_data["database"])

        logger.info(f"Postgres DB configuration successfully loaded from: {config_file_path}")

        return database_config

    except Exception as e:
        logger.error(f"Error loading Postgres DB configuration: {e}")
        raise


# === PostgreSQL ===
def ensure_postgres_schema_ready(postgres_config: dict | None = None) -> bool:
    """
    Проверяет, что схема БД Postgres актуальна (все миграции применены).

    Args:
        postgres_config: параметры подключения (необязательно, иначе грузятся из конфига)
    Returns:
        bool: True если схема актуальна, False при ошибках
    """
    try:
        if postgres_config is None:
            postgres_config = load_postgres_config()

        # Путь к миграциям относительно этого файла
        migrations_path = Path(__file__).parent / "migrations"
        migration_manager = PGMigrationManager(str(migrations_path))
        logger.info("Checking Postgres DB schema up-to-date status...")

        result = migration_manager.ensure_schema_ready(postgres_config)

        if result:
            logger.info("Postgres DB migration schema check completed successfully")
        else:
            logger.error("Postgres DB migration schema check completed with errors")

        return result

    except Exception as e:
        logger.error(f"Critical error during DB migration schema check: {e}", exc_info=True)
        return False


# ============================================================================
# === Qdrant ===
# ============================================================================

def load_qdrant_config(config_path: str | None = None) -> dict:
    """
    Загружает конфигурацию подключения и параметров коллекции Qdrant из YAML.

    Args:
        config_path: путь к файлу конфигурации (необязательно)
    Returns:
        dict: содержимое qdrant_config.yaml
    Raises:
        FileNotFoundError: если файл конфигурации не найден
        Exception: при ошибке парсинга YAML
    """
    if config_path is None:
        config_file_path = Path(__file__).parent.parent.parent / "configs" / "qdrant_config.yaml"
    else:
        config_file_path = Path(config_path)
    
    logger.debug(f"Loading Qdrant database configuration from: {config_file_path}")
    
    if not config_file_path.exists():
        error_msg = f"Qdrant configuration file not found: {config_file_path}"
        logger.error(error_msg)
        raise FileNotFoundError(error_msg)
    
    try:
        with config_file_path.open('r', encoding='utf-8') as f:
            config_data = yaml.safe_load(f)
        logger.info(f"Qdrant database configuration successfully loaded")
        return config_data
    except Exception as e:
        logger.error(f"Error loading Qdrant database configuration: {e}")
        raise


def ensure_qdrant_collection(qdrant_config: dict | None = None) -> bool:
    """
    Проверяет подключение к Qdrant и создаёт коллекцию, если её ещё нет.

    Параметры коллекции (размерность, метрика, HNSW, оптимизаторы, WAL,
    квантование, payload) берутся из секции `collection` конфига
    qdrant_config.yaml. Если коллекция уже существует — ничего не меняется
    и функция возвращает True.

    Args:
        qdrant_config: содержимое конфига (необязательно, иначе из файла)
    Returns:
        bool: True при успехе, False при ошибке подключения/создания
    """
    try:
        if qdrant_config is None:
            qdrant_config = load_qdrant_config()

        # --- Базовые параметры подключения ---
        host = qdrant_config.get("host", "127.0.0.1")
        port = int(qdrant_config.get("port", 6333))
        collection_name = qdrant_config.get("collection_name", "kaya_db")
        vector_size = int(qdrant_config.get("vector_size", 2560))

        # --- Секция параметров коллекции ---
        coll = qdrant_config.get("collection", {}) or {}
        vec = coll.get("vectors", {}) or {}
        hnsw = coll.get("hnsw", {}) or {}
        opt = coll.get("optimizers", {}) or {}
        wal = coll.get("wal", {}) or {}
        quant = coll.get("quantization", {}) or {}

        # --- Маппинг строк из YAML в enum-ы ---
        distance_map = {
            "COSINE": Distance.COSINE,
            "EUCLID": Distance.EUCLID,
            "DOT": Distance.DOT,
            "MANHATTAN": Distance.MANHATTAN,
        }
        distance = distance_map.get(str(vec.get("distance", "COSINE")).upper(), Distance.COSINE)

        scalar_type_map = {
            "INT8": ScalarType.INT8,
        }

        client = QdrantClient(host=host, port=port, timeout=30)

        # Проверка подключения
        client.get_collections()
        logger.info("Successfully connected to the Qdrant database")

        # Если коллекция уже есть — выходим
        if client.collection_exists(collection_name):
            logger.info(f"Collection '{collection_name}' already exists, exiting")
            return True

        logger.info(f"Creating collection '{collection_name}'...")

        # --- Квантизация (опционально) ---
        quantization_config = None
        if quant.get("enabled", True):
            scalar_type = scalar_type_map.get(
                str(quant.get("type", "INT8")).upper(), ScalarType.INT8
            )
            quantization_config = ScalarQuantization(
                scalar=ScalarQuantizationConfig(
                    type=scalar_type,
                    quantile=float(quant.get("quantile", 0.99)),
                    always_ram=bool(quant.get("always_ram", True)),
                )
            )

        # --- Создание коллекции ---
        client.create_collection(
            collection_name=collection_name,
            vectors_config=VectorParams(
                size=vector_size,
                distance=distance,
                on_disk=bool(vec.get("on_disk", False)),
            ),
            hnsw_config=HnswConfigDiff(
                m=int(hnsw.get("m", 16)),
                ef_construct=int(hnsw.get("ef_construct", 100)),
                full_scan_threshold=int(hnsw.get("full_scan_threshold", 10000)),
                max_indexing_threads=int(hnsw.get("max_indexing_threads", 0)),
                on_disk=bool(hnsw.get("on_disk", False)),
            ),
            optimizers_config=OptimizersConfigDiff(
                deleted_threshold=float(opt.get("deleted_threshold", 0.2)),
                vacuum_min_vector_number=int(opt.get("vacuum_min_vector_number", 1000)),
                default_segment_number=int(opt.get("default_segment_number", 2)),
                memmap_threshold=int(opt.get("memmap_threshold", 10000)),
                indexing_threshold=int(opt.get("indexing_threshold", 10000)),
                flush_interval_sec=int(opt.get("flush_interval_sec", 5)),
                max_optimization_threads=int(opt.get("max_optimization_threads", 2)),
            ),
            wal_config=WalConfigDiff(
                wal_capacity_mb=int(wal.get("wal_capacity_mb", 1024)),
                wal_segments_ahead=int(wal.get("wal_segments_ahead", 0)),
            ),
            quantization_config=quantization_config,
            on_disk_payload=bool(coll.get("on_disk_payload", True)),
            replication_factor=int(coll.get("replication_factor", 1)),
            shard_number=int(coll.get("shard_number", 1)),
        )

        logger.info(f"Collection '{collection_name}' successfully created")
        return True
    except Exception as e:
        logger.error(f"Failed to ensure Qdrant collection: {e}")
        return False
