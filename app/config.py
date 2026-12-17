"""Настройки из переменных окружения. Читаются при вызове, а не при импорте: так их проще подменять в тестах."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    redis_url: str
    webhook_token: str
    claim_lease_seconds: int = 300      # сколько воркер «владеет» тикетом, прежде чем его можно перехватить
    stale_pending_seconds: int = 60     # повторный POST старше этого возраста переставит pending-тикет в очередь
    categories_ttl: int = 300


def get_settings() -> Settings:
    return Settings(
        database_url=os.getenv("DATABASE_URL", "postgresql+asyncpg://triage:triage@localhost:5432/triage"),
        redis_url=os.getenv("REDIS_URL", "redis://localhost:6379/0"),
        webhook_token=os.getenv("WEBHOOK_TOKEN", ""),
    )
