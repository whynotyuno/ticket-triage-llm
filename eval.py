"""Оценка качества: сравнение ответов модели с ручной разметкой в data/tickets.json.
Запуск: python eval.py            (все обращения)
        python eval.py --limit 10 (только первые 10, чтобы сэкономить)"""

import argparse
import json
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from dotenv import load_dotenv

load_dotenv()
from app.triage import triage  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--limit", type=int, default=None)
args = ap.parse_args()

cases = json.load(open("data/tickets.json", encoding="utf-8"))[: args.limit]
by_tag = defaultdict(lambda: [0, 0])  # tag -> [верно, всего] по категории
by_cat = defaultdict(lambda: [0, 0])
cat_ok = urg_ok = both_ok = 0
fails = []


def run(c):
    for attempt in range(3):
        try:
            return c, triage(c["text"])
        except Exception as e:
            print("ОШИБКА API", repr(c["text"][:40]), e)
            time.sleep(2**attempt)
    return c, None


# запросы идут параллельно (по 5 одновременно), порядок результатов сохраняется
with ThreadPoolExecutor(max_workers=5) as pool:
    results = list(pool.map(run, cases))

for c, r in results:
    a, b = r["category"] == c["category"], r["urgency"] == c["urgency"]
    cat_ok += a
    urg_ok += b
    both_ok += a and b
    for k, store in ((c.get("tag", "normal"), by_tag), (c["category"], by_cat)):
        store[k][0] += a
        store[k][1] += 1
    if not (a and b):
        fails.append((c, r))

n = len(cases)
print(
    f"Категория: {cat_ok}/{n} ({cat_ok/n:.0%})   Срочность: {urg_ok}/{n} ({urg_ok/n:.0%})   Обе верно: {both_ok}/{n}"
)
print(
    "\nТочность категории по классам:",
    {k: f"{v[0]}/{v[1]}" for k, v in sorted(by_cat.items())},
)
print(
    "Точность категории по типам обращений:",
    {k: f"{v[0]}/{v[1]}" for k, v in sorted(by_tag.items())},
)
print(f"\n--- Ошибки ({len(fails)}) ---")
for c, r in fails:
    print(
        f"* {c['text'][:70]!r}\n    модель: {r['category']}/{r['urgency']}   "
        f"разметка: {c['category']}/{c['urgency']}   [{c.get('tag', 'normal')}]"
    )
