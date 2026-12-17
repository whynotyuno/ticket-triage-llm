"""Инфраструктура тестов: реальные Postgres и Redis.
Если заданы TEST_DATABASE_URL / TEST_REDIS_URL (CI), используются они, иначе поднимаются testcontainers."""
import asyncio
import os

import pytest
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command

os.environ.setdefault("ANTHROPIC_API_KEY", "test-key")
os.environ["WEBHOOK_TOKEN"] = "test-token"


@pytest.fixture(scope="session", autouse=True)
def infra():
    pg_url, redis_url = os.getenv("TEST_DATABASE_URL"), os.getenv("TEST_REDIS_URL")
    started = []
    if not pg_url:
        from testcontainers.postgres import PostgresContainer
        pg = PostgresContainer("postgres:16", driver="asyncpg").start()
        started.append(pg)
        pg_url = pg.get_connection_url()
    if not redis_url:
        from testcontainers.redis import RedisContainer
        r = RedisContainer("redis:7").start()
        started.append(r)
        redis_url = f"redis://{r.get_container_host_ip()}:{r.get_exposed_port(6379)}/0"
    os.environ["DATABASE_URL"], os.environ["REDIS_URL"] = pg_url, redis_url
    cfg = Config("alembic.ini")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    yield
    for c in started:
        c.stop()


@pytest.fixture(autouse=True)
def clean_state(infra):
    run(_exec("TRUNCATE tickets RESTART IDENTITY"))
    import redis
    redis.Redis.from_url(os.environ["REDIS_URL"]).flushdb()


def run(coro):
    return asyncio.run(coro)


async def _exec(sql, **params):
    engine = create_async_engine(os.environ["DATABASE_URL"], poolclass=NullPool)
    try:
        async with engine.begin() as c:
            res = await c.execute(text(sql), params)
            return res.mappings().all() if res.returns_rows else None
    finally:
        await engine.dispose()


def sql(query, **params):
    return run(_exec(query, **params))


def session_factory():
    engine = create_async_engine(os.environ["DATABASE_URL"], poolclass=NullPool)
    return engine, async_sessionmaker(engine, expire_on_commit=False)
