"""Сид обращений прямо в БД одним INSERT ... SELECT generate_series (200k строк за секунды).
    python -m scripts.seed --n 200000          добавить
    python -m scripts.seed --reset --n 200000  сначала удалить прежний сид"""
import argparse
import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import get_settings

SQL = text("""
INSERT INTO tickets (external_id, text, status, category, urgency, summary, order_id, needs_human,
                     draft_reply, attempts, created_at, updated_at, processed_at)
SELECT 'seed-' || g,
       'Здравствуйте! Заказ №' || (100000 + g) || '. ' || repeat(md5(g::text), 6),
       status,
       CASE WHEN status = 'done' THEN cat END,
       CASE WHEN status = 'done' THEN urg END,
       CASE WHEN status = 'done' THEN 'Обращение по теме ' || cat END,
       CASE WHEN status = 'done' THEN (100000 + g)::text END,
       CASE WHEN status = 'done' THEN r4 < 0.15 END,
       CASE WHEN status = 'done' THEN 'Спасибо за обращение. ' || repeat(md5((g * 7)::text), 6) ELSE NULL END,
       CASE WHEN status = 'pending' THEN 0 ELSE 1 END,
       ts, ts, CASE WHEN status = 'done' THEN ts + interval '5 seconds' END
FROM (
    SELECT g, r4, ts,
           CASE WHEN r1 < 0.35 THEN 'payment' WHEN r1 < 0.65 THEN 'delivery' WHEN r1 < 0.85 THEN 'refund'
                WHEN r1 < 0.95 THEN 'technical' ELSE 'other' END AS cat,
           CASE WHEN r2 < 0.5 THEN 'low' WHEN r2 < 0.85 THEN 'medium' ELSE 'high' END AS urg,
           CASE WHEN r3 < 0.94 THEN 'done' WHEN r3 < 0.97 THEN 'pending' ELSE 'failed' END AS status
    FROM (
        SELECT g, random() r1, random() r2, random() r3, random() r4,
               now() - random() * interval '180 days' AS ts
        FROM generate_series(1, :n) g
    ) x
) y
ON CONFLICT (external_id) DO NOTHING
""")


async def main(n: int, reset: bool) -> None:
    engine = create_async_engine(get_settings().database_url)
    async with engine.begin() as c:
        if reset:
            await c.execute(text("DELETE FROM tickets WHERE external_id LIKE 'seed-%'"))
        await c.execute(SQL, {"n": n})
    # VACUUM нужен для карты видимости: без неё index-only scan всё равно ходит в таблицу
    async with engine.connect() as c:
        await c.execution_options(isolation_level="AUTOCOMMIT")
        await c.execute(text("VACUUM ANALYZE tickets"))
        total = (await c.execute(text("SELECT count(*) FROM tickets"))).scalar_one()
    print(f"tickets в таблице: {total}")
    await engine.dispose()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=200_000)
    ap.add_argument("--reset", action="store_true")
    a = ap.parse_args()
    asyncio.run(main(a.n, a.reset))
