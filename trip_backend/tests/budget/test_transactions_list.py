"""API-тести історії транзакцій."""
from sqlalchemy.event import listen, remove
from database import engine
from tests.budget.helpers import add_contribution, add_expense, dec, settlement, transactions, finance_version, confirm, reverse_tx, delete_account
from tests.helpers import make_two_user_trip


def test_transactions_empty_list(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_em", "user_em")
    tx = transactions(client, trip["id"], org)
    assert tx == []



def test_transactions_sorted_newest_first_and_is_reversed(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_sr", "user_sr")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    r1 = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", st["finance_version"])
    st = settlement(client, trip["id"], org)
    r2 = confirm(client, trip["id"], org, "bank_payout", None, oid, "50.00", st["finance_version"])
    v = finance_version(trip["id"])
    rrv = reverse_tx(client, trip["id"], org, r1.json()["id"], v)
    assert rrv.status_code == 200, rrv.text

    tx = transactions(client, trip["id"], org)
    assert len(tx) == 3
    # сортування за created_at DESC, id DESC: найновіший перший
    assert tx[0]["id"] > tx[1]["id"] > tx[2]["id"]
    by_id = {t["id"]: t for t in tx}
    assert by_id[r1.json()["id"]]["is_reversed"] is True
    assert by_id[r2.json()["id"]]["is_reversed"] is False
    assert by_id[rrv.json()["id"]]["type"] == "reversal"
    assert by_id[rrv.json()["id"]]["reversal_of_id"] == r1.json()["id"]



def test_transactions_access_and_no_n1(client, auth_headers):
    """GET /transactions: доступ по ролях + відсутність N+1 (мало SQL-запитів)."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_q", "user_q")
    outsider = auth_headers("outsider_q")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", st["finance_version"])
    assert r.status_code == 200, r.text
    st = settlement(client, trip["id"], org)
    confirm(client, trip["id"], org, "bank_payout", None, oid, "50.00", st["finance_version"])

    # сторонній — 403
    assert client.get(f"/trips/{trip['id']}/budget/transactions", headers=outsider).status_code == 403

    query_count = {"n": 0}

    def _count(conn, cursor, statement, parameters, context, executemany):
        query_count["n"] += 1

    listen(engine, "before_cursor_execute", _count)
    try:
        tx = transactions(client, trip["id"], org)
    finally:
        remove(engine, "before_cursor_execute", _count)

    assert len(tx) == 2
    # 1 основний SELECT + selectinload по from/to/created_by (гуртом), без N+1
    assert query_count["n"] < 10, f"SQL-запитів забагато: {query_count['n']}"





# ===========================================================================
# 6. Конкурентність та атомарність
# ===========================================================================


def test_transactions_with_deleted_user(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_dz", "user_dz")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", st["finance_version"])
    assert r.status_code == 200, r.text

    assert delete_account(client, user).status_code == 200

    tx = transactions(client, trip["id"], org)
    assert len(tx) == 1
    assert tx[0]["to_user"]["id"] == uid
    assert tx[0]["to_user"]["username"].startswith("deleted_")
    assert tx[0]["created_by"]["username"] == "org_dz"
    assert tx[0]["amount"] == "50.00"



def test_transactions_reversed_rows_preserved(client, auth_headers):
    """Після скасування оригінальна транзакція залишається в історії."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_ps", "user_ps")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", st["finance_version"])
    original_id = r.json()["id"]
    v = finance_version(trip["id"])
    assert reverse_tx(client, trip["id"], org, original_id, v).status_code == 200

    tx = transactions(client, trip["id"], org)
    assert any(t["id"] == original_id and t["is_reversed"] is True and t["type"] == "bank_payout" for t in tx)
    assert any(t["type"] == "reversal" and t["reversal_of_id"] == original_id for t in tx)


