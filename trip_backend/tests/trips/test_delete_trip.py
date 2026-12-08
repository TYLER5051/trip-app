"""
Тести видалення поїздки (DELETE /trips/{id}).

Правила:
  - поїздку без інших учасників і чужої фіністорії можна видалити (200);
  - наявність активних учасників блокує видалення (409);
  - чужа фінансова історія (включно з розрахованою) блокує видалення (409);
  - залишені reversed-транзакції теж є фінансовою історією (409).
"""
from sqlalchemy import bindparam, text

from database import engine
from tests.budget.helpers import (
    add_contribution,
    add_expense,
    settlement,
    confirm,
    reverse_tx,
    delete_account,
)
from tests.helpers import create_trip, make_two_user_trip, setup_full_trip


def test_delete_trip_without_other_history_ok(client, auth_headers):
    org = auth_headers("org_dt0")
    trip = create_trip(client, org)

    r = client.delete(f"/trips/{trip['id']}", headers=org)
    assert r.status_code == 200, r.text
    assert r.json()["message"] == "Поїздку успішно видалено"


def test_delete_trip_blocked_with_foreign_history_settled(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_dt1", "user_dt1")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    for uid_ in (uid, oid):
        r = confirm(client, trip["id"], org, "bank_payout", None, uid_, "50.00", st["finance_version"])
        assert r.status_code == 200, r.text
        st = settlement(client, trip["id"], org)

    # учасник (з фіністорією) soft-deleted: активних лишається лише організатор,
    # але чужа фінансова історія однаково блокує видалення
    assert delete_account(client, user).status_code == 200
    r = client.delete(f"/trips/{trip['id']}", headers=org)
    assert r.status_code == 409, r.text
    assert "фінансовою історією" in r.json()["detail"]


def test_delete_trip_blocked_with_reversed_transactions(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_dt2", "user_dt2")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    st = settlement(client, trip["id"], org)
    r = confirm(client, trip["id"], org, "bank_payout", None, uid, "50.00", st["finance_version"])
    assert r.status_code == 200, r.text
    v = settlement(client, trip["id"], org)["finance_version"]
    rv = reverse_tx(client, trip["id"], org, r.json()["id"], v)
    assert rv.status_code == 200, rv.text

    # навіть після reversal рядки транзакцій (bank_payout + reversal) лишаються
    # фінансовою історією іншого учасника
    assert delete_account(client, user).status_code == 200
    r = client.delete(f"/trips/{trip['id']}", headers=org)
    assert r.status_code == 409, r.text


def test_delete_trip_blocked_with_active_participant(client, auth_headers):
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_dt3", "user_dt3")
    r = client.delete(f"/trips/{trip['id']}", headers=org)
    assert r.status_code == 409, r.text


def _count(conn, sql, **params):
    stmt = text(sql)
    for name, value in params.items():
        if isinstance(value, tuple):
            stmt = stmt.bindparams(bindparam(name, expanding=True))
    return conn.execute(stmt, params).scalar()


def test_delete_trip_cascades_everything(client, auth_headers):
    """Видалення поїздки з каскадними FK не залишає сиріт.

    поїздку з активними учасниками видалити не можна (409);
    попередньо звільняємо учасника (фінзаписів у нього немає - removal
    дозволений), і лише тоді видаляємо поїздку."""

    data = setup_full_trip(client, auth_headers)
    trip_id = data["trip_id"]
    cat_ids = data["cat_ids"]
    item_ids = data["item_ids"]

    r = client.delete(f"/trips/{trip_id}", headers=data["org"])
    assert r.status_code == 409, r.text
    assert "інші учасники" in r.json()["detail"]

    part_id = client.get("/users/me", headers=data["part"]).json()["id"]
    r = client.delete(f"/trips/{trip_id}/participants/{part_id}", headers=data["org"])
    assert r.status_code == 200, r.text

    r = client.delete(f"/trips/{trip_id}", headers=data["org"])
    assert r.status_code == 200, r.text

    with engine.connect() as conn:
        assert _count(conn, "SELECT count(*) FROM items WHERE id IN :ids",
                      ids=tuple(item_ids)) == 0
        assert _count(conn, "SELECT count(*) FROM categories WHERE id IN :ids",
                      ids=tuple(cat_ids)) == 0
        assert _count(conn,
                      "SELECT count(*) FROM item_assignments WHERE item_id IN :ids",
                      ids=tuple(item_ids)) == 0
        assert _count(conn, "SELECT count(*) FROM trip_users WHERE trip_id = :t",
                      t=trip_id) == 0
        assert _count(conn, "SELECT count(*) FROM activities WHERE trip_id = :t",
                      t=trip_id) == 0
        assert _count(conn, "SELECT count(*) FROM trips WHERE id = :t", t=trip_id) == 0