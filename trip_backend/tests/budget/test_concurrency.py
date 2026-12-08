"""API-тести конкурентності та атомарності."""
import json
import threading
import uuid
from decimal import Decimal

from fastapi.testclient import TestClient
import main
from tests.budget.helpers import add_contribution, add_expense, dec, three_user_trip, overview, settlement, transactions, finance_version, confirm, reverse_tx
from tests.helpers import make_two_user_trip


def _concurrent(fns):
    barrier = threading.Barrier(len(fns))
    results = [None] * len(fns)
    errors = []
    lock = threading.Lock()

    def run(fn, idx):
        barrier.wait(timeout=10)
        try:
            value = fn()
        except Exception as exc:  # pragma: no cover - діагностика
            with lock:
                errors.append((idx, repr(exc)))
            value = None
        with lock:
            results[idx] = value

    threads = [threading.Thread(target=run, args=(fn, i)) for i, fn in enumerate(fns)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert all(not t.is_alive() for t in threads), "потоки зависли"
    assert not errors, f"винятки у потоках: {errors}"
    return results


def _POST_settlement(trip_id, payload, headers):
    return lambda: TestClient(main.app).post(
        f"/trips/{trip_id}/budget/settlements", json=payload, headers=headers
    ).status_code


def _POST_reversal(trip_id, tx_id, payload, headers):
    return lambda: TestClient(main.app).post(
        f"/trips/{trip_id}/budget/transactions/{tx_id}/reversal", json=payload, headers=headers
    ).status_code


def _POST_contribution(trip_id, amount, headers):
    return lambda: TestClient(main.app).post(
        f"/trips/{trip_id}/budget/contributions", json={"amount": amount}, headers=headers
    ).status_code


def test_concurrent_same_key_single_transaction(client, auth_headers):
    """Одночасне підтвердження з однаковим idempotency_key → рівно одна транзакція."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_cs1", "user_cs1")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    version = st["finance_version"]
    key = str(uuid.uuid4())
    payload = {"type": "bank_payout", "from_user_id": None, "to_user_id": oid,
               "amount": "50.00", "expected_finance_version": version,
               "idempotency_key": key}

    codes = _concurrent([
        _POST_settlement(trip["id"], payload, org),
        _POST_settlement(trip["id"], payload, org),
    ])
    assert all(c in (200, 409) for c in codes), codes
    tx = transactions(client, trip["id"], org)
    assert len(tx) == 1, tx
    assert tx[0]["type"] == "bank_payout"
    assert tx[0]["amount"] == "50.00"



def test_confirm_parallel_with_finance_change(client, auth_headers):
    """Підтвердження паралельно зі зміною фінансів: без подвійних платежів і 500."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_cp", "user_cp")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    version = st["finance_version"]
    payout = {"type": "bank_payout", "from_user_id": None, "to_user_id": uid, "amount": "50.00",
              "expected_finance_version": version, "idempotency_key": str(uuid.uuid4())}

    codes = _concurrent([
        _POST_settlement(trip["id"], payout, org),
        _POST_contribution(trip["id"], "10.00", user),
    ])
    assert 500 not in codes, codes

    tx = transactions(client, trip["id"], org)
    assert len([t for t in tx if t["type"] == "bank_payout"]) in (0, 1)
    # інваріант: банк невід'ємний, суми сходяться
    ov = overview(client, trip["id"], org)
    assert dec(ov["bank_balance"]) >= dec("0.00")
    total_net = sum((dec(p["net"]) for p in ov["participants"]), Decimal("0"))
    assert total_net == dec(ov["bank_balance"])



def test_concurrent_same_payout_different_keys_no_double(client, auth_headers):
    """Одна й та сама виплата з різними ключами не може пройти двічі."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_cs3", "user_cs3")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    version = st["finance_version"]
    p1 = {"type": "bank_payout", "from_user_id": None, "to_user_id": oid, "amount": "50.00",
          "expected_finance_version": version, "idempotency_key": str(uuid.uuid4())}
    p2 = dict(p1, idempotency_key=str(uuid.uuid4()))

    codes = _concurrent([
        _POST_settlement(trip["id"], p1, org),
        _POST_settlement(trip["id"], p2, org),
    ])
    assert sorted(codes) == [200, 409], codes
    tx = transactions(client, trip["id"], org)
    assert len(tx) == 1



def test_confirm_parallel_with_account_delete(client, auth_headers):
    """Підтвердження паралельно з видаленням акаунта третього учасника
    (без фінансового перетину): без подвійних платежів, 500 і порушення стану.

    Примітка: у сценарії «видалення учасника, що фігурує в платіжці» виникає
    deadlock (DELETE /users/me блокує users->trips, POST /settlements — trips
    ->users) — баг реалізації, зафіксований у звіті окремо."""
    org, user, third, trip, oid, uid = three_user_trip(client, auth_headers, "org_cad", "user_cad", "third_cad")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    version = st["finance_version"]
    payout = {"type": "bank_payout", "from_user_id": None, "to_user_id": uid, "amount": "50.00",
              "expected_finance_version": version, "idempotency_key": str(uuid.uuid4())}

    def _delete(headers):
        return TestClient(main.app).request(
            "DELETE", "/users/me",
            content=json.dumps({"current_password": "password123"}),
            headers={**headers, "Content-Type": "application/json"},
        ).status_code

    codes = _concurrent([
        _POST_settlement(trip["id"], payout, org),
        lambda: _delete(third),
    ])
    assert 500 not in codes, codes

    tx = transactions(client, trip["id"], org)
    assert 0 <= len([t for t in tx if t["type"] == "bank_payout"]) <= 1
    ov = overview(client, trip["id"], org)
    total_net = sum((dec(p["net"]) for p in ov["participants"]), Decimal("0"))
    assert total_net == dec(ov["bank_balance"])

    # видалений третій учасник анонімізований
    assert client.get("/users/me", headers=third).status_code == 401



def test_concurrent_different_keys_two_payouts(client, auth_headers):
    """Однакові параметри платежу з різними ключами: рівно один успіх
    (finance_version блокує подвійне підтвердження), без подвійного платежу."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_cs2", "user_cs2")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    version = st["finance_version"]
    p1 = {"type": "bank_payout", "from_user_id": None, "to_user_id": oid, "amount": "50.00",
          "expected_finance_version": version, "idempotency_key": str(uuid.uuid4())}
    p2 = dict(p1, idempotency_key=str(uuid.uuid4()))

    codes = _concurrent([
        _POST_settlement(trip["id"], p1, org),
        _POST_settlement(trip["id"], p2, org),
    ])
    assert sorted(codes) == [200, 409], codes
    tx = transactions(client, trip["id"], org)
    assert len(tx) == 1
    # повний інваріант зберігається
    ov = overview(client, trip["id"], org)
    total_net = sum((dec(p["net"]) for p in ov["participants"]), Decimal("0"))
    assert total_net == dec(ov["bank_balance"])



def test_concurrent_reversal_single_record(client, auth_headers):
    """Одночасне скасування однієї транзакції → рівно один reversal-запис."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_cr", "user_cr")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", st["finance_version"])
    tx_id = r.json()["id"]
    v = finance_version(trip["id"])
    payload = {"expected_finance_version": v}

    codes = _concurrent([
        _POST_reversal(trip["id"], tx_id, payload, org),
        _POST_reversal(trip["id"], tx_id, payload, org),
    ])
    assert all(c in (200, 409) for c in codes), codes
    all_tx = transactions(client, trip["id"], org)
    assert sum(1 for t in all_tx if t["type"] == "reversal") == 1
    # версія проінкрементована рівно один раз
    assert finance_version(trip["id"]) == v + 1



def test_confirm_parallel_with_leave(client, auth_headers):
    """Підтвердження паралельно з виходом учасника — без порушення стану."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_cl", "user_cl")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    version = st["finance_version"]
    payout = {"type": "bank_payout", "from_user_id": None, "to_user_id": uid, "amount": "50.00",
              "expected_finance_version": version, "idempotency_key": str(uuid.uuid4())}

    codes = _concurrent([
        _POST_settlement(trip["id"], payout, org),
        lambda: TestClient(main.app).delete(f"/trips/{trip['id']}/leave", headers=user).status_code,
    ])
    assert 500 not in codes, codes
    assert 200 in codes, codes

    tx = transactions(client, trip["id"], org)
    assert 0 <= len([t for t in tx if t["type"] == "bank_payout"]) <= 1
    ov = overview(client, trip["id"], org)
    total_net = sum((dec(p["net"]) for p in ov["participants"]), Decimal("0"))
    assert total_net == dec(ov["bank_balance"])



