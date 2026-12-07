"""
Тести видалення поїздки (DELETE /trips/{id}).

Правила:
  - поїздку без інших учасників і чужої фіністорії можна видалити (200);
  - наявність активних учасників блокує видалення (409);
  - чужа фінансова історія (включно з розрахованою) блокує видалення (409);
  - залишені reversed-транзакції теж є фінансовою історією (409).
"""
from tests.budget.helpers import (
    create_trip,
    add_contribution,
    add_expense,
    settlement,
    confirm,
    reverse_tx,
    delete_account,
    make_two_user_trip,
)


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
    assert "інші учасники" in r.json()["detail"]