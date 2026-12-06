"""Настройки сервиса — из переменных окружения (см. .env.example)."""
import os


class Settings:
    """Простое чтение окружения без внешних зависимостей."""

    def __init__(self) -> None:
        self.app_name: str = "Barny-Kontur KCR API"
        self.database_url: str = os.getenv(
            "DATABASE_URL",
            # по умолчанию — локальный файл, чтобы скелет поднимался без Docker;
            # в docker-compose задаётся PostgreSQL
            "sqlite:///./kcr.db",
        )
        # Спринт 4: серверный вход. Срок жизни сессии и имя cookie.
        self.session_ttl_hours: float = float(os.getenv("KCR_SESSION_TTL_HOURS", "12"))
        self.session_cookie: str = "kcr_session"


settings = Settings()
