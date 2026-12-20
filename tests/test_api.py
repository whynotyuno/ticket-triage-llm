import pytest
from fastapi.testclient import TestClient

from app import main
from app.triage import MAX_LEN
from tests.conftest import sql

H = {"X-Token": "test-token"}


@pytest.fixture
def enqueued(monkeypatch):
    calls = []
    monkeypatch.setattr(main, "enqueue_ticket", calls.append)
    return calls


@pytest.fixture
def client():
    with TestClient(main.app) as c:
        yield c


def test_auth_required(client):
    assert client.post("/tickets", json={"external_id": "a", "text": "t"}).status_code == 401
    assert client.get("/tickets/1").status_code == 401
    assert client.post("/tickets", json={"external_id": "a", "text": "t"}, headers={"X-Token": "x"}).status_code == 401


def test_create_returns_202_and_pending(client, enqueued):
    r = client.post("/tickets", headers=H, json={"external_id": "ext-1", "text": "Деньги списались дважды"})
    assert r.status_code == 202
    body = r.json()
    assert body["task_id"] == f"ticket-{body['ticket_id']}" and body["duplicate"] is False
    assert enqueued == [body["ticket_id"]]
    got = client.get(f"/tickets/{body['ticket_id']}", headers=H).json()
    assert got["status"] == "pending" and got["category"] is None


def test_pii_is_masked_before_storage(client, enqueued):
    client.post("/tickets", headers=H, json={"external_id": "p", "text": "пишите ivan@mail.ru"})
    stored = sql("SELECT text FROM tickets")[0]["text"]
    assert "ivan@mail.ru" not in stored and "[EMAIL]" in stored


def test_idempotent_post(client, enqueued):
    body = {"external_id": "same", "text": "первый"}
    r1 = client.post("/tickets", headers=H, json=body)
    r2 = client.post("/tickets", headers=H, json={"external_id": "same", "text": "другой текст"})
    assert (r1.status_code, r2.status_code) == (202, 200)
    assert r1.json()["ticket_id"] == r2.json()["ticket_id"] and r2.json()["duplicate"] is True
    assert len(enqueued) == 1                                  # вторая доставка не создала вторую задачу
    assert sql("SELECT count(*) AS n FROM tickets")[0]["n"] == 1


def test_stale_pending_duplicate_is_requeued(client, enqueued):
    body = {"external_id": "stuck", "text": "t"}
    client.post("/tickets", headers=H, json=body)
    sql("UPDATE tickets SET updated_at = now() - interval '10 minutes'")
    r = client.post("/tickets", headers=H, json=body)
    assert r.status_code == 200 and len(enqueued) == 2


def test_broker_down_gives_503_and_keeps_ticket(client, monkeypatch):
    def boom(_):
        raise ConnectionError("redis down")
    monkeypatch.setattr(main, "enqueue_ticket", boom)
    r = client.post("/tickets", headers=H, json={"external_id": "x", "text": "t"})
    assert r.status_code == 503
    assert sql("SELECT status FROM tickets")[0]["status"] == "pending"


def test_unknown_ticket_404(client):
    assert client.get("/tickets/999", headers=H).status_code == 404


def test_validation(client, enqueued):
    assert client.post("/tickets", headers=H, json={"external_id": "", "text": "t"}).status_code == 422


def test_categories_cached_in_redis(client):
    first = client.get("/categories").json()
    assert {c["slug"] for c in first} == {"payment", "delivery", "refund", "technical", "other"}
    sql("DELETE FROM categories WHERE slug = 'other'")          # БД изменилась, кэш ещё живой
    assert client.get("/categories").json() == first
    sql("INSERT INTO categories VALUES ('other', 'Другое')")


def test_stats(client):
    sql("""INSERT INTO tickets (external_id, text, status, category, urgency) VALUES
           ('a','t','done','payment','high'), ('b','t','done','payment','low'), ('c','t','pending',NULL,NULL)""")
    rows = client.get("/stats/categories?days=30", headers=H).json()
    assert rows == [{"category": "payment", "tickets": 2, "avg_urgency": 2.0}]


def test_sync_triage_endpoint(client, monkeypatch):
    monkeypatch.setattr(main, "triage", lambda text: {"category": "other", "urgency": "low"})
    r = client.post("/triage", headers=H, json={"text": "спасибо"})
    assert r.status_code == 200 and r.json()["category"] == "other"
    assert client.get("/health").json() == {"status": "ok"}


def test_non_ascii_token_is_401_not_500(client):
    r = client.post("/triage", headers={"X-Token": "пароль".encode()}, json={"text": "t"})
    assert r.status_code == 401


def test_sync_triage_whitespace_is_422(client):
    assert client.post("/triage", headers=H, json={"text": "   "}).status_code == 422


def test_sync_triage_failure_returns_fallback(client, monkeypatch):
    def boom(text):
        raise RuntimeError("API down")
    monkeypatch.setattr(main, "triage", boom)
    r = client.post("/triage", headers=H, json={"text": "где заказ?"})
    assert r.status_code == 200 and r.json()["needs_human"] is True


def test_pii_on_truncation_boundary_is_masked(client, enqueued):
    text = "x" * (MAX_LEN - 5) + " ivan@mail.ru"       # email пересекает границу обрезки
    client.post("/tickets", headers=H, json={"external_id": "edge", "text": text})
    stored = sql("SELECT text FROM tickets")[0]["text"]
    assert "ivan" not in stored and "mail.ru" not in stored


def test_categories_work_when_redis_is_down(client):
    from redis.exceptions import RedisError

    class Dead:
        async def get(self, *_):
            raise RedisError("down")

        async def set(self, *_, **__):
            raise RedisError("down")

        async def aclose(self):
            pass

    client.app.state.redis = Dead()
    assert len(client.get("/categories").json()) == 5          # деградируем в БД, а не падаем
