import logging

import pytest
from fastapi.routing import iter_route_contexts
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import main
from tests.helpers import create_trip
from tests.items.helpers import create_item, setup_hardening_trip as setup_trip


def test_healthz_ok(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_cors_allowed_origin_reflected(client):
    r = client.get("/healthz", headers={"Origin": "http://localhost:5173"})
    assert r.headers.get("access-control-allow-origin") == "http://localhost:5173"


def test_cors_unknown_origin_not_reflected(client):
    r = client.get("/healthz", headers={"Origin": "http://evil.example"})
    assert r.headers.get("access-control-allow-origin") is None


@pytest.fixture
def enabled_limiter(monkeypatch):
    limiter = main.app.state.limiter
    limiter.reset()
    with monkeypatch.context() as patch:
        patch.setattr(limiter, "enabled", True)
        try:
            yield
        finally:
            limiter.reset()


def test_register_rate_limited_after_5(client, enabled_limiter):
    for i in range(5):
        r = client.post("/register", json={"username": f"rl_{i}", "password": "password123"})
        assert r.status_code == 200, r.text
    r = client.post("/register", json={"username": "rl_last", "password": "password123"})
    assert r.status_code == 429


def test_read_endpoint_rate_limited_without_blocking_another(client, auth_headers, enabled_limiter):
    headers = auth_headers("rl_reader")
    trip = create_trip(client, headers)
    for _ in range(100):
        r = client.get("/trips/", headers=headers)
        assert r.status_code == 200, r.text
    assert client.get("/trips/", headers=headers).status_code == 429

    r = client.get(f"/trips/{trip['id']}", headers=headers)
    assert r.status_code == 200, r.text


def test_invite_preview_shares_quota_and_redacts_tokens(client, auth_headers, enabled_limiter, caplog):
    headers = auth_headers("rl_invite_owner")
    tokens = []
    for _ in range(3):
        trip = create_trip(client, headers)
        r = client.get(f"/trips/{trip['id']}/invite", headers=headers)
        assert r.status_code == 200, r.text
        tokens.append(r.json()["invite_token"])
    assert len(set(tokens)) == 3

    caplog.clear()
    with (
        caplog.at_level(logging.WARNING, logger="httpx2"),
        caplog.at_level(logging.INFO, logger="trip_api"),
    ):
        for i in range(60):
            r = client.get(f"/trips/invite/{tokens[i % 2]}/preview")
            assert r.status_code == 200, r.text
        r = client.get(f"/trips/invite/{tokens[2]}/preview")
        assert r.status_code == 429, r.text

    assert all(token not in caplog.text for token in tokens)
    messages = [record.getMessage() for record in caplog.records if record.name == "trip_api"]
    assert sum("GET /trips/invite/***/preview -> 200" in message for message in messages) == 60
    assert sum("GET /trips/invite/***/preview -> 429" in message for message in messages) == 1


def test_delete_item_integrity_error_returns_409(client, auth_headers):
    trip_id, cat1, cat2, org, u1, u2 = setup_trip(client, auth_headers)
    item = create_item(client, org, trip_id, cat1, "Намет")

    def boom():
        raise IntegrityError("DELETE FROM items", {}, Exception("fk violation"))

    from unittest import mock
    with mock.patch.object(Session, "commit", side_effect=boom):
        r = client.delete(f"/items/{item['id']}", headers=org)
    assert r.status_code == 409


MUTATING_ROUTES = [
    ("POST", "/items/"),
    ("PATCH", "/items/{item_id}"),
    ("POST", "/items/{item_id}/assign"),
    ("DELETE", "/items/{item_id}/assign"),
    ("DELETE", "/items/{item_id}"),
    ("POST", "/trips/"),
    ("PATCH", "/trips/{trip_id}"),
    ("POST", "/trips/{trip_id}/categories/"),
    ("PATCH", "/trips/{trip_id}/categories/{category_id}"),
    ("DELETE", "/trips/{trip_id}/categories/{category_id}"),
    ("POST", "/trips/{trip_id}/copy-items"),
    ("PATCH", "/trips/{trip_id}/transfer-owner"),
    ("POST", "/trips/{trip_id}/archive"),
    ("POST", "/trips/{trip_id}/unarchive"),
    ("DELETE", "/trips/{trip_id}"),
    ("POST", "/trips/{trip_id}/invite"),
    ("POST", "/trips/invite/{token}"),
    ("DELETE", "/trips/{trip_id}/participants/{user_id}"),
    ("DELETE", "/trips/{trip_id}/leave"),
    ("PATCH", "/users/me"),
    ("PATCH", "/users/me/password"),
    ("DELETE", "/users/me"),
]


def test_mutating_endpoints_have_rate_limits():
    """Метадата-перевірка: кожен мутаційний ендпоінт обгорнутий @limiter.limit
    slowapi (обгортка має `__wrapped__`). Сам лімітер у тестах вимкнено,
    тому перевіряємо лише факт наявності декоратора."""
    routes = list(iter_route_contexts(main.app.routes))
    for method, path in MUTATING_ROUTES:
        matches = [
            r for r in routes
            if r.path == path and method in (r.methods or set())
        ]
        assert matches, f"Маршрут {method} {path} не знайдено"
        endpoint = matches[0].endpoint
        assert hasattr(endpoint, "__wrapped__"), f"{method} {path}: rate-limit не виставлено"