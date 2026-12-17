"""Замер запроса статистики: EXPLAIN (ANALYZE, BUFFERS) + медиана/p95 по N прогонам.
    python -m scripts.bench                 # текущее состояние (с индексом или без)
Сравнение «до/после»: alembic downgrade 0001 -> bench -> alembic upgrade head -> bench."""
import argparse
import asyncio
import statistics
import time

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import get_settings
from app.tickets import STATS_SQL


async def main(runs: int, days: int) -> None:
    engine = create_async_engine(get_settings().database_url)
    explain = text("EXPLAIN (ANALYZE, BUFFERS) " + STATS_SQL.text)
    async with engine.connect() as c:
        for _ in range(3):                                  # прогрев кэша
            await c.execute(STATS_SQL, {"days": days})
        plan = [r[0] for r in (await c.execute(explain, {"days": days}))]
        times = []
        for _ in range(runs):
            t0 = time.perf_counter()
            await c.execute(STATS_SQL, {"days": days})
            times.append((time.perf_counter() - t0) * 1000)
    print("\n".join(plan))
    times.sort()
    print(f"\nclient-side, {runs} прогонов: median {statistics.median(times):.1f} ms, "
          f"p95 {times[int(runs * 0.95) - 1]:.1f} ms, min {times[0]:.1f} ms")
    await engine.dispose()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=50)
    ap.add_argument("--days", type=int, default=30)
    a = ap.parse_args()
    asyncio.run(main(a.runs, a.days))
