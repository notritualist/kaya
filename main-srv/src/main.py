"""
/main-srv/src/main.py

Main launch module of agent.

Sequence:
1. Logging setup
2. Postgres schema check
3. Close dangling sessions/dialogues
4. Start the background task orchestrator
5. Run the console interface (question → answer loop)
"""

__version__ = "0.1.0"
__description__ = "Main launch module of agent"

import sys
import logging
from pathlib import Path
from version import __version__ as agent_version # Версия агента
from db_manager.db_manager import load_postgres_config, ensure_postgres_schema_ready
from orchestrator.orchestrator import start_orchestrator
from session_services.session_manager import SessionManager
from state_services.agent_state import close_dangling_state, shutdown as shutdown_agent_state
from interfaces.console_interface import run_console_interface


def setup_logging():
    """
    Настройка глобального логирования с фильтрацией.
    
    Создаёт логгер с двумя handlers:
    - Файловый: DEBUG и выше в logs/agent_full.log
    - Консольный: WARNING и выше в stdout
    """
    project_root = Path(__file__).parent.parent
    log_dir = project_root / "logs"
    log_dir.mkdir(exist_ok=True)
    
    # Создаем логгер
    logger = logging.getLogger()
    logger.setLevel(logging.DEBUG)
    
    # Подавляем DEBUG-сообщения от HTTP-библиотек
    # При желании можно оставить DEBUG для httpx, если нужны полные сводки запросов:
    # logging.getLogger("httpx").setLevel(logging.DEBUG)
    
    logging.getLogger("httpcore").setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.INFO)

    # Форматтер
    formatter = logging.Formatter('[%(asctime)s] %(levelname)-8s | %(name)-15s | %(message)s')
    
    # 1. Файловый handler - пишет ВСЁ (DEBUG и выше)
    file_handler = logging.FileHandler(log_dir / "agent_full.log", encoding='utf-8')
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)
    
    # 2. Консольный handler - вывод в консоль только WARNING и выше
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.WARNING)
    console_handler.setFormatter(formatter)
    
    # Удаляем старые handlers
    logger.handlers.clear()
    
    # Добавляем новые
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    
    return logging.getLogger(__name__)


def main():
    """
    Точка входа проекта.
    Последовательность:
    1. Логгирование старта агента
    2. Загрузка и проверка схемы БД Postgres
    3. Закрытие зависших сессий/диалогов
    4. Запуск фонового оркестратора задач
    5. Запуск консольного интерфейса (цикл вопрос → ответ)
    """
    # Инициализация логгирования
    success = False
    logger = setup_logging()
    postgres_config = None

    try:
        # 1. Пишем старт сессии в лог
        logger.info(f"Launching agent version {agent_version}")

        # 2. Убеждаемся, что схема БД Postgres актуальна (миграции применены)
        postgres_config = load_postgres_config()
        if not ensure_postgres_schema_ready(postgres_config):
            logger.critical(f"Postgres database schema initialization failed")
            return 1

        # 3. Закрываем зависшие сессии и диалоги, оставшиеся после прошлого запуска.
        # Иначе старые «active» записи мешали бы корректному подсчёту и ротации.
        closed_sessions = SessionManager.close_dangling_sessions(postgres_config)
        logger.info("Closed %d dangling session(s) on startup", closed_sessions)

        # 4. Очищаем повисшее состояние агента (после краша) и выставляем
        # начальное состояние sleep до первого сообщения пользователя.
        close_dangling_state(postgres_config)

        # 5. Запускаем фоновый оркестратор задач (daemon-поток)
        start_orchestrator()

        # Флаг успеха поднимаем только после того, как выполнены ВСЕ шаги старта
        success = True

        # 6. Запускаем консольный интерфейс: полный цикл вопрос → ответ.
        # Оркестратор работает в фоновом потоке и обрабатывает задачи генерации
        # ответа, которые создаёт интерфейс через orchestrator.on_user_message().
        exit_code = run_console_interface(postgres_config, agent_version)
        logger.info("Console interface finished with exit code %d", exit_code)
        return exit_code

    except Exception as e:
        logger.critical(f"Critical startup error {e}", exc_info=True)
        return 1

    finally:
        # Фиксируем выключение агента (переход в состояние off), если БД была доступна.
        if postgres_config is not None:
            try:
                shutdown_agent_state(postgres_config, "system_shutdown")
            except Exception as shutdown_error:
                logger.error(
                    f"Failed to record agent shutdown state: {shutdown_error}",
                    exc_info=True,
                )
        # Итог сессии только логируем: код возврата задают try/except,
        # return внутри finally перехватывал бы его и маскировал ошибки
        if success:
            logger.info("Session completed successfully")
        else:
            logger.critical("Session terminated with error")

    return 0

if __name__ == "__main__":
    exit(main())
