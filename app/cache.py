"""Redis как кэш: справочник категорий (cache-aside, TTL). Если Redis недоступен, читаем из БД."""
import json

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Category

CATEGORIES_KEY = "categories:v1"


async def get_categories(session: AsyncSession, redis: Redis, ttl: int) -> list[dict]:
    try:
        cached = await redis.get(CATEGORIES_KEY)
        if cached:
            return json.loads(cached)
    except RedisError:
        pass
    rows = (await session.execute(select(Category).order_by(Category.slug))).scalars().all()
    data = [{"slug": c.slug, "title": c.title} for c in rows]
    try:
        await redis.set(CATEGORIES_KEY, json.dumps(data, ensure_ascii=False), ex=ttl)
    except RedisError:
        pass
    return data
