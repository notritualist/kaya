"""/main-srv/src/db_manager/db_manager.py

The main module for managing PostgreSQL database configuration and schema
initialization. Handles loading the connection configuration and ensuring the
schema is up to date by applying pending migrations.
"""

__version__ = "0.1.0"
__description__ = "Main module for database (PostgreSQL) operations"


import os
import yaml
import logging
from pathlib import Path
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
