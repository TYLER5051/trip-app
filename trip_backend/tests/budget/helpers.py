"""Спільні хелпери для тестів бюджету."""
import json
import uuid
from decimal import Decimal

import models
from database import SessionLocal


def dec(value):
    """Нормалізація суми з API ('0' vs '0.00') до Decimal для порівнянь."""
    return Decimal(str(value))


def create_trip(client, headers, title="Похід"):
    r = client.post("/trips/", json={"title": title}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def join_trip(client, trip_id, who_headers, org_headers):
    token = client.get(f"/trips/{trip_id}/invite", headers=org_headers).json()["invite_token"]
    r = client.post(f"/trips/invite/{token}", headers=who_headers)
    assert r.status_code == 200, r.text


def trip_detail(client, trip_id, headers):
    r = client.get(f"/trips/{trip_id}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def owner_id(client, trip_id, headers):
    return trip_detail(client, trip_id, headers)["owner"]["id"]


def user_id_of(client, trip_id, username, headers):
    d = trip_detail(client, trip_id, headers)
    return next(u["id"] for u in d["participants"] if u["username"] == username)


def add_contribution(client, trip_id, amount, headers, note=None):
    body = {"amount": amount}
    if note is not None:
        body["note"] = note
    r = client.post(f"/trips/{trip_id}/budget/contributions", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def add_expense(client, trip_id, headers, name, amount, shares,
                paid_from_pool=True, paid_by_user_id=None, note=None):
    r = client.post(
        f"/trips/{trip_id}/budget/expenses",
        json={
            "name": name,
            "amount": amount,
            "paid_from_pool": paid_from_pool,
            "paid_by_user_id": paid_by_user_id,
            "shares": shares,
            "note": note,
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    return r.json()


def budget_list(client, trip_id, headers, **params):
    r = client.get(f"/trips/{trip_id}/budget", params=params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def overview(client, trip_id, headers):
    r = client.get(f"/trips/{trip_id}/budget/overview", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def settlement(client, trip_id, headers):
    r = client.get(f"/trips/{trip_id}/budget/settlement", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def transactions(client, trip_id, headers):
    """Список фінансових транзакцій поїздки."""
    r = client.get(f"/trips/{trip_id}/budget/transactions", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def finance_version(trip_id):
    """Актуальна finance_version поїздки (прямим читанням із БД)."""
    with SessionLocal() as s:
        return s.get(models.Trip, trip_id).finance_version


def confirm(client, trip_id, headers, type_, from_user_id, to_user_id, amount,
            version, key=None):
    """POST /budget/settlements з повним payload."""
    payload = {
        "type": type_,
        "from_user_id": from_user_id,
        "to_user_id": to_user_id,
        "amount": str(amount),
        "expected_finance_version": version,
        "idempotency_key": str(key or uuid.uuid4()),
    }
    return client.post(f"/trips/{trip_id}/budget/settlements", json=payload, headers=headers)


def reverse_tx(client, trip_id, headers, tx_id, version):
    """POST /budget/transactions/{id}/reversal."""
    return client.post(
        f"/trips/{trip_id}/budget/transactions/{tx_id}/reversal",
        json={"expected_finance_version": version},
        headers=headers,
    )


def delete_account(client, headers, password="password123"):
    """Soft-delete поточного акаунта (DELETE /users/me)."""
    return client.request(
        "DELETE", "/users/me",
        content=json.dumps({"current_password": password}),
        headers={**headers, "Content-Type": "application/json"},
    )


def make_two_user_trip(client, auth_headers, org="org_t", user="user_t"):
    """Створює поїздку «організатор + учасник», повертає їх заголовки та id."""
    org_h = auth_headers(org)
    user_h = auth_headers(user)
    trip = create_trip(client, org_h)
    join_trip(client, trip["id"], user_h, org_h)
    oid = owner_id(client, trip["id"], org_h)
    uid = user_id_of(client, trip["id"], user, org_h)
    return org_h, user_h, trip, oid, uid


def three_user_trip(client, auth_headers, org, user, third):
    """Поїздка «організатор + учасник + третій учасник (без фінансів)»."""
    org_h, user_h, trip, oid, uid = make_two_user_trip(client, auth_headers, org, user)
    third_h = auth_headers(third)
    join_trip(client, trip["id"], third_h, org_h)
    return org_h, user_h, third_h, trip, oid, uid
