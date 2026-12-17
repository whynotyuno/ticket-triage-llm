"""Работа с тикетами в БД: идемпотентное создание, захват в работу, сохранение результата, статистика."""
from datetime import timedelta

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Ticket
from app.redact import redact
from app.triage import MAX_LEN


async def create_or_get(session: AsyncSession, external_id: str, raw_text: str) -> tuple[Ticket, bool]:
    """INSERT ... ON CONFLICT DO NOTHING по external_id. Возвращает (тикет, создан_ли_сейчас).
    Гонка двух одинаковых POST решается уникальным индексом, а не проверкой «сначала SELECT»."""
    stmt = (
        pg_insert(Ticket)
        .values(external_id=external_id, text=redact(raw_text[:MAX_LEN]))
        .on_conflict_do_nothing(index_elements=["external_id"])
        .returning(Ticket.id)
    )
    new_id = (await session.execute(stmt)).scalar_one_or_none()
    await session.commit()
    ticket = (await session.execute(select(Ticket).where(Ticket.external_id == external_id))).scalar_one()
    return ticket, new_id is not None


async def is_stale_pending(session: AsyncSession, ticket: Ticket, seconds: int) -> bool:
    """Тикет завис в pending (например, брокер упал между commit и публикацией задачи)."""
    q = select(func.count()).where(
        Ticket.id == ticket.id, Ticket.status == "pending",
        Ticket.updated_at < func.now() - timedelta(seconds=seconds),
    )
    return (await session.execute(q)).scalar_one() == 1


async def claim(session: AsyncSession, ticket_id: int, lease_seconds: int) -> str | None:
    """Захват тикета: SELECT ... FOR UPDATE SKIP LOCKED + перевод в processing в одной короткой транзакции.
    Возвращает текст, если тикет захвачен именно нами, иначе None (уже done/failed, занят другим воркером).
    processing с просроченной «арендой» можно перехватить: воркер мог умереть после захвата."""
    expired = and_(Ticket.status == "processing", Ticket.claimed_at < func.now() - timedelta(seconds=lease_seconds))
    q = (
        select(Ticket)
        .where(Ticket.id == ticket_id, or_(Ticket.status == "pending", expired))
        .with_for_update(skip_locked=True)
    )
    async with session.begin():
        row = (await session.execute(q)).scalar_one_or_none()
        if row is None:
            return None
        row.status = "processing"
        row.claimed_at = func.now()
        row.attempts = (row.attempts or 0) + 1
        return row.text


async def release(session: AsyncSession, ticket_id: int) -> None:
    """Перед ретраем отдаём тикет обратно, иначе следующая попытка не сможет его захватить."""
    async with session.begin():
        await session.execute(
            update(Ticket).where(Ticket.id == ticket_id, Ticket.status == "processing")
            .values(status="pending", claimed_at=None)
        )


async def save_result(session: AsyncSession, ticket_id: int, result: dict) -> None:
    async with session.begin():
        await session.execute(
            update(Ticket).where(Ticket.id == ticket_id, Ticket.status != "done").values(
                status="done", category=result["category"], urgency=result["urgency"],
                summary=result["summary"], order_id=result.get("order_id"),
                needs_human=result["needs_human"], draft_reply=result["draft_reply"],
                error=None, claimed_at=None, processed_at=func.now(),
            )
        )


async def mark_failed(session: AsyncSession, ticket_id: int, error: str) -> None:
    async with session.begin():
        await session.execute(
            update(Ticket).where(Ticket.id == ticket_id, Ticket.status != "done")
            .values(status="failed", error=error[:1000], claimed_at=None)
        )


# Запрос, который оптимизируем: число обращений и средняя срочность по категориям за N дней.
STATS_SQL = text("""
    SELECT category,
           count(*) AS tickets,
           round(avg(CASE urgency WHEN 'low' THEN 1 WHEN 'medium' THEN 2 WHEN 'high' THEN 3 END), 2) AS avg_urgency
    FROM tickets
    WHERE status = 'done' AND created_at >= now() - make_interval(days => :days)
    GROUP BY category
    ORDER BY category
""")


async def category_stats(session: AsyncSession, days: int) -> list[dict]:
    rows = (await session.execute(STATS_SQL, {"days": days})).mappings().all()
    return [{"category": r["category"], "tickets": r["tickets"], "avg_urgency": float(r["avg_urgency"])} for r in rows]
