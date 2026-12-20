import asyncio
import logging
import secrets
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app import cache, tickets
from app.config import get_settings
from app.models import Ticket
from app.schemas import SyncTicket, TicketCreated, TicketIn, TicketOut
from app.tasks import enqueue_ticket
from app.triage import FALLBACK, triage

log = logging.getLogger("triage")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    engine = create_async_engine(s.database_url, pool_size=10, max_overflow=10, pool_pre_ping=True)
    app.state.sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    app.state.redis = Redis.from_url(s.redis_url, decode_responses=True)
    yield
    await app.state.redis.aclose()
    await engine.dispose()


app = FastAPI(title="Ticket Triage LLM", lifespan=lifespan)


async def get_session(request: Request):
    async with request.app.state.sessionmaker() as session:
        yield session


def require_token(x_token: str = Header(default="")) -> None:
    expected = get_settings().webhook_token
    # пустой токен в настройках = сервис не сконфигурирован, пускать нельзя никого
    if not expected or not secrets.compare_digest(x_token.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="bad token")


def _created(ticket: Ticket, duplicate: bool) -> TicketCreated:
    return TicketCreated(ticket_id=ticket.id, task_id=f"ticket-{ticket.id}", status=ticket.status, duplicate=duplicate)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/tickets", status_code=202, response_model=TicketCreated, dependencies=[Depends(require_token)])
async def create_ticket(body: TicketIn, response: Response, session: AsyncSession = Depends(get_session)):
    """202 + task_id: результат модели считается в воркере. Повтор с тем же external_id -> 200 и тот же тикет."""
    ticket, created = await tickets.create_or_get(session, body.external_id, body.text)
    if not created:
        response.status_code = 200
        stale = await tickets.is_stale_pending(session, ticket, get_settings().stale_pending_seconds)
        if not stale:
            return _created(ticket, duplicate=True)
    try:
        await asyncio.to_thread(enqueue_ticket, ticket.id)
    except Exception:
        log.exception("broker unavailable, ticket %s stays pending", ticket.id)
        # тикет уже сохранён: клиент повторяет тот же запрос, и после stale_pending_seconds задача встанет в очередь
        raise HTTPException(status_code=503, detail="queue unavailable, retry with the same external_id") from None
    return _created(ticket, duplicate=not created)


@app.get("/tickets/{ticket_id}", response_model=TicketOut, dependencies=[Depends(require_token)])
async def get_ticket(ticket_id: int, session: AsyncSession = Depends(get_session)):
    ticket = (await session.execute(select(Ticket).where(Ticket.id == ticket_id))).scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=404, detail="ticket not found")
    return ticket


@app.get("/categories")
async def categories(request: Request, session: AsyncSession = Depends(get_session)):
    return await cache.get_categories(session, request.app.state.redis, get_settings().categories_ttl)


@app.get("/stats/categories", dependencies=[Depends(require_token)])
async def stats(days: int = Query(30, ge=1, le=365), session: AsyncSession = Depends(get_session)):
    """Обращения и средняя срочность (1=low..3=high) по категориям за N дней."""
    return await tickets.category_stats(session, days)


@app.post("/triage", dependencies=[Depends(require_token)])
async def triage_sync(t: SyncTicket):
    """Старый синхронный эндпоинт для n8n: без БД, ответ сразу (блокирующий вызов уходит в поток)."""
    if not t.text.strip():  # min_length пропускает "   ": 422 вместо 500
        raise HTTPException(status_code=422, detail="empty ticket text")
    try:
        return await asyncio.to_thread(triage, t.text)
    except Exception:  # API недоступен и т.п.: обращение не должно потеряться, отдаём человеку
        log.exception("sync triage failed, returning fallback for human review")
        return dict(FALLBACK)
