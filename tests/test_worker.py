import asyncio
import importlib

import anthropic
import pytest

from app import tasks, tickets
from app.tasks import process_ticket
from tests.conftest import run, session_factory, sql

# Какую HTTP-библиотеку использует SDK (httpx или httpx2 — зависит от версии), такой и MockTransport берём.
# respx тут не годится: он патчит только настоящий httpx.
http = importlib.import_module(anthropic.DefaultHttpxClient.__mro__[1].__module__.split(".")[0])
GOOD = {"category": "payment", "urgency": "high", "summary": "Двойное списание", "order_id": "A-1",
        "needs_human": False, "draft_reply": "Проверим платёж."}


def api_ok(inp=GOOD):
    return http.Response(200, json={
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
        "content": [{"type": "tool_use", "id": "toolu_1", "name": "submit_triage", "input": inp}],
        "stop_reason": "tool_use", "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 10}})


def api_err(code):
    return http.Response(code, json={"type": "error", "error": {"type": "api_error", "message": "boom"}})


async def _create(ext, text):
    engine, sm = session_factory()
    async with sm() as s:
        t, _ = await tickets.create_or_get(s, ext, text)
    await engine.dispose()
    return t.id


def make_ticket(text="Деньги списались дважды, мой email a@b.ru", ext="e1"):
    return run(_create(ext, text))


def row(tid):
    return sql("SELECT * FROM tickets WHERE id = :i", i=tid)[0]


class MockAPI:
    """Имитация api.anthropic.com: отдаёт ответы по очереди, последний повторяется. Пишет все запросы."""

    def __init__(self):
        self.responses, self.calls = [], []

    def mock(self, return_value=None, side_effect=None):
        self.responses = list(side_effect) if side_effect else [return_value]

    @property
    def call_count(self):
        return len(self.calls)

    def handler(self, request):
        self.calls.append(request)
        i = min(len(self.calls), len(self.responses)) - 1
        return self.responses[i]


@pytest.fixture
def api(monkeypatch):
    m = MockAPI()
    transport = http.MockTransport(m.handler)
    client = anthropic.Anthropic(api_key="test", max_retries=0, http_client=http.Client(transport=transport))
    monkeypatch.setattr(tasks, "_default_client", lambda max_retries=0: client)
    return m


def test_happy_path_and_masking(api):
    api.mock(return_value=api_ok())
    tid = make_ticket()
    assert process_ticket.apply(args=[tid]).get() == "done"
    r = row(tid)
    assert (r["status"], r["category"], r["urgency"], r["needs_human"]) == ("done", "payment", "high", False)
    assert r["draft_reply"] and r["processed_at"] and r["attempts"] == 1
    assert b"a@b.ru" not in api.calls[0].content          # ПДн не ушли в API


@pytest.mark.parametrize("code", [408, 429, 500, 529])
def test_retry_on_transient_api_error(api, code):
    api.mock(side_effect=[api_err(code), api_ok()])
    tid = make_ticket()
    process_ticket.apply(args=[tid]).get()
    assert api.call_count == 2                                    # первая попытка упала, ретрай прошёл
    r = row(tid)
    assert r["status"] == "done" and r["attempts"] == 2


def test_retries_exhausted_marks_failed(api):
    api.mock(return_value=api_err(500))
    tid = make_ticket()
    process_ticket.apply(args=[tid])
    assert api.call_count == 6                                    # 1 попытка + 5 ретраев
    r = row(tid)
    assert r["status"] == "failed" and "500" in r["error"]


def test_non_retryable_error_fails_immediately(api):
    api.mock(return_value=api_err(400))
    tid = make_ticket()
    assert process_ticket.apply(args=[tid]).get() == "failed"
    assert api.call_count == 1 and row(tid)["status"] == "failed"


def test_redelivery_does_not_call_llm_twice(api):
    api.mock(return_value=api_ok())
    tid = make_ticket()
    assert process_ticket.apply(args=[tid]).get() == "done"
    assert process_ticket.apply(args=[tid]).get() == "skipped"    # та же задача доставлена повторно
    assert api.call_count == 1


def test_bad_model_output_goes_to_human(api):
    api.mock(return_value=api_ok({**GOOD, "category": "HACKED"}))
    tid = make_ticket()
    process_ticket.apply(args=[tid])
    r = row(tid)
    assert r["status"] == "done" and r["needs_human"] is True and r["category"] == "other"


def test_parallel_workers_only_one_claims():
    tid = make_ticket()

    async def one(sm):
        async with sm() as s:
            return await tickets.claim(s, tid, 300)

    async def main():
        engine, sm = session_factory()
        try:
            return await asyncio.gather(*[one(sm) for _ in range(10)])
        finally:
            await engine.dispose()

    results = run(main())
    assert sum(r is not None for r in results) == 1               # SKIP LOCKED + смена статуса: взял ровно один
    assert row(tid)["status"] == "processing"


def test_expired_lease_can_be_reclaimed():
    tid = make_ticket()

    async def claim(lease):
        engine, sm = session_factory()
        async with sm() as s:
            out = await tickets.claim(s, tid, lease)
        await engine.dispose()
        return out

    assert run(claim(300)) is not None
    assert run(claim(300)) is None                                # аренда свежая: перехватывать нельзя
    sql("UPDATE tickets SET claimed_at = now() - interval '1 hour'")
    assert run(claim(300)) is not None                            # воркер, видимо, умер: перехватываем
    assert row(tid)["attempts"] == 2


def test_backoff_is_exponential_and_capped():
    from app.tasks import backoff
    assert 1 <= backoff(0) <= 2 and 4 <= backoff(2) <= 8
    assert backoff(10) <= 120
