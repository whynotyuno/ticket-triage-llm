"""Фоновая обработка: вызов LLM в воркере Celery.

Ретраи: 429 / 5xx / сетевые ошибки -> экспоненциальная задержка (2, 4, 8... c, потолок 120 c, jitter), до 5 повторов.
Прочие ошибки (например 400) ретраить бессмысленно -> сразу failed.
Повторная доставка и параллельные воркеры: тикет захватывается в БД (см. tickets.claim), второй воркер уходит ни с чем.
"""
import asyncio
import random
from contextlib import asynccontextmanager

import anthropic
from celery import Task
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app import tickets
from app.celery_app import celery_app
from app.config import get_settings
from app.triage import _default_client, triage

MAX_RETRIES = 5
BACKOFF_BASE, BACKOFF_MAX = 2, 120


def is_retryable(exc: Exception) -> bool:
    """Ретраим то, что проходит само: сеть/таймаут, 408/409/429 и любые 5xx (включая 529 overloaded).
    Проверка по коду статуса, а не по классам SDK: названия классов меняются между версиями."""
    if isinstance(exc, anthropic.APIConnectionError):
        return True
    code = getattr(exc, "status_code", None)
    return isinstance(code, int) and (code in (408, 409, 429) or code >= 500)


def backoff(retries: int) -> float:
    """2, 4, 8, 16, 32 c ... не больше 120 c, плюс jitter, чтобы воркеры не бились в API одновременно."""
    return min(BACKOFF_MAX, BACKOFF_BASE * 2**retries) * random.uniform(0.5, 1.0)


@asynccontextmanager
async def _session():
    # asyncio.run создаёт новый event loop на каждую операцию -> пул соединений нельзя переиспользовать
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as s:
            yield s
    finally:
        await engine.dispose()


async def _claim(tid):
    async with _session() as s:
        return await tickets.claim(s, tid, get_settings().claim_lease_seconds)


async def _release(tid):
    async with _session() as s:
        await tickets.release(s, tid)


async def _save(tid, result):
    async with _session() as s:
        await tickets.save_result(s, tid, result)


async def _fail(tid, error):
    async with _session() as s:
        await tickets.mark_failed(s, tid, error)


class ProcessTask(Task):
    def on_failure(self, exc, task_id, args, kwargs, einfo):
        """Вызывается, когда ретраи кончились: фиксируем failed, чтобы GET не показывал pending вечно."""
        asyncio.run(_fail(args[0], f"{type(exc).__name__}: {exc}"))


@celery_app.task(
    bind=True, base=ProcessTask, name="tickets.process",
    max_retries=MAX_RETRIES, acks_late=True, reject_on_worker_lost=True,
)
def process_ticket(self, ticket_id: int) -> str:
    text = asyncio.run(_claim(ticket_id))
    if text is None:
        return "skipped"            # уже обработан или обрабатывается другим воркером
    try:
        result = triage(text, client=_default_client(max_retries=0))
    except Exception as exc:
        if is_retryable(exc):
            asyncio.run(_release(ticket_id))     # вернуть тикет в pending, иначе повтор не сможет его захватить
            # пока ретраи не кончились — повтор с задержкой; потом исключение уходит в on_failure -> failed
            raise self.retry(exc=exc, countdown=backoff(self.request.retries)) from exc
        asyncio.run(_fail(ticket_id, f"{type(exc).__name__}: {exc}"))   # неретраибельное: 400, ключ, баг
        return "failed"
    asyncio.run(_save(ticket_id, result))
    return "done"


def enqueue_ticket(ticket_id: int) -> None:
    # фиксированный task_id: в мониторинге видно, какой тикет за какой задачей
    process_ticket.apply_async(args=[ticket_id], task_id=f"ticket-{ticket_id}")
