"""
Тести видалення акаунта (Soft Delete) з фінансовими записами.

Правила:
  - видалення акаунта НЕ видаляє фінзаписи: записи зберігаються, а користувач
    анонімізується (username -> deleted_<id>_<token>, is_deleted=True);
  - членство (trip_users) та призначення речей (item_assignments) чистяться;
  - колишній власник більше не може автентифікуватися (get_current_user / login);
  - організатор поїздки з активними учасниками мусить спочатку передати права
    (DELETE /users/me -> 409); інакше поїздка архівується (якщо є чужа фіністорія)
    або видаляється каскадом;
  - PATCH і DELETE фінзаписів за участю колишніх/видалених учасників блокуються.
"""
from tests.helpers import create_trip, join_trip, make_two_user_trip, owner_id, trip_detail, user_id_of
from tests.budget.helpers import (
    add_contribution,
    add_expense,
    budget_list,
    overview,
    settlement,
    dec,
    transactions,
    confirm,
    delete_account,
)


def test_delete_account_preserves_and_anonymizes_contribution(client, auth_headers):
    org = auth_headers("org_d")
    user = auth_headers("user_d")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)

    uid = user_id_of(client, trip["id"], "user_d", org)
    add_contribution(client, trip["id"], "100.00", user)
    assert delete_account(client, user).status_code == 200

    # рядок внеску збережено, user тепер анонімізований (не NULL)
    data = budget_list(client, trip["id"], org)
    assert data["total"] == 1
    contribs = data["contributions"]
    assert len(contribs) == 1
    assert contribs[0]["user"]["id"] == uid
    assert contribs[0]["user"]["username"].startswith("deleted_")

    ov = overview(client, trip["id"], org)
    assert dec(ov["bank_balance"]) == dec("100.00")
    parts = {p["user"]["id"]: p for p in ov["participants"]}
    delete_part = parts[uid]
    assert delete_part["is_deleted"] is True
    assert dec(delete_part["contributed"]) == dec("100.00")
    assert dec(delete_part["net"]) == dec("100.00")
    # видаленого учасника немає серед живих учасників поїздки
    assert not any(u["id"] == uid for u in trip_detail(client, trip["id"], org)["participants"])

    # видалений користувач більше не може автентифікуватися
    assert client.get("/users/me", headers=user).status_code == 401


def test_delete_account_preserves_payer_and_shares(client, auth_headers):
    org = auth_headers("org_d")
    user = auth_headers("user_d")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)
    oid = owner_id(client, trip["id"], org)
    uid = user_id_of(client, trip["id"], "user_d", org)

    add_contribution(client, trip["id"], "300.00", org)
    add_expense(client, trip["id"], user, "Особисте", "50.00",
                [{"user_id": uid, "amount": "50.00"}],
                paid_from_pool=False, paid_by_user_id=uid)
    add_expense(client, trip["id"], org, "Спільна", "150.00",
                [{"user_id": oid, "amount": "75.00"}, {"user_id": uid, "amount": "75.00"}])

    assert delete_account(client, user).status_code == 200

    expenses = {e["name"]: e for e in budget_list(client, trip["id"], org)["expenses"]}
    # платник/автор/частка залишаються посиланням на анонімізованого юзера
    assert expenses["Особисте"]["paid_by_user"]["id"] == uid
    assert expenses["Особисте"]["paid_by_user"]["username"].startswith("deleted_")
    assert expenses["Особисте"]["created_by"]["username"].startswith("deleted_")
    assert expenses["Особисте"]["shares"][0]["user"]["id"] == uid
    # живий організатор не зачеплений
    assert expenses["Спільна"]["created_by"]["username"] == "org_d"
    share_users = {s["user"]["username"] if s["user"] else None for s in expenses["Спільна"]["shares"]}
    assert "org_d" in share_users
    assert any(u and u.startswith("deleted_") for u in share_users)

    ov = overview(client, trip["id"], org)
    parts = {p["user"]["id"]: p for p in ov["participants"]}
    deleted_part = parts[uid]
    assert dec(deleted_part["share_costs"]) == dec("125.00")  # 50 + 75
    assert dec(deleted_part["paid_by_self"]) == dec("50.00")
    assert dec(deleted_part["net"]) == dec("-75.00")          # paid_by_self 50 - share_costs 125


def test_delete_account_wrong_password_untouched(client, auth_headers):
    org = auth_headers("org_d")
    user = auth_headers("user_d")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)

    add_contribution(client, trip["id"], "100.00", user)
    assert delete_account(client, user, password="wrong").status_code == 400

    c = budget_list(client, trip["id"], org)["contributions"][0]
    assert c["user"]["username"] == "user_d"
    assert client.get("/users/me", headers=user).status_code == 200


def test_delete_account_keeps_live_org_finances(client, auth_headers):
    org = auth_headers("org_d")
    user = auth_headers("user_d")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)
    oid = owner_id(client, trip["id"], org)
    uid = user_id_of(client, trip["id"], "user_d", org)

    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "50.00",
                [{"user_id": oid, "amount": "50.00"}])

    assert delete_account(client, user).status_code == 200

    # банк 150 (200 внесків - 50 з банку), живий net=50, видалений вклад 100 → залишок
    st = settlement(client, trip["id"], org)
    assert dec(st["bank_balance"]) == dec("150.00")
    payouts = {p["user"]["id"]: p for p in st["bank_payouts"]}
    # живий організатор та видалений користувач обидва отримують payout
    assert dec(payouts[oid]["amount"]) == dec("50.00")
    assert payouts[oid]["is_deleted"] is False
    assert dec(payouts[uid]["amount"]) == dec("100.00")
    assert payouts[uid]["is_deleted"] is True
    assert payouts[uid]["user"]["username"].startswith("deleted_")


def test_delete_owner_with_active_participant_requires_transfer(client, auth_headers):
    org = auth_headers("org_d")
    user = auth_headers("user_d")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)
    oid = owner_id(client, trip["id"], org)
    uid = user_id_of(client, trip["id"], "user_d", org)

    add_contribution(client, trip["id"], "200.00", org)
    add_expense(client, trip["id"], org, "Обід", "50.00",
                [{"user_id": oid, "amount": "50.00"}])

    # поки є активні учасники — видалення організатора заблоковане
    assert delete_account(client, org).status_code == 409
    assert delete_account(client, org).json()["detail"] == "Спочатку передайте права організатора"

    # після передачі прав видалення дозволено, поїздка збережена
    t = client.patch(f"/trips/{trip['id']}/transfer-owner",
                     json={"new_owner_id": uid}, headers=org)
    assert t.status_code == 200, t.text

    assert delete_account(client, org).status_code == 200

    r = client.get(f"/trips/{trip['id']}", headers=user)
    assert r.status_code == 200
    assert r.json()["owner"]["id"] == uid
    assert r.json()["is_archived"] is False

    trips = client.get("/trips/", headers=user).json()
    assert trips["total"] == 1
    # колишній організатор не може ввійти
    assert client.post("/login", data={"username": "org_d", "password": "password123"}).status_code == 401


def test_edit_expense_with_deleted_user_share_blocked(client, auth_headers):
    org = auth_headers("org_d")
    user = auth_headers("user_d")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)
    uid = user_id_of(client, trip["id"], "user_d", org)

    add_contribution(client, trip["id"], "300.00", org)
    add_expense(client, trip["id"], user, "Особисте", "50.00",
                [{"user_id": uid, "amount": "50.00"}],
                paid_from_pool=False, paid_by_user_id=uid)

    assert delete_account(client, user).status_code == 200

    e = budget_list(client, trip["id"], org)["expenses"][0]
    assert e["shares"][0]["user"]["id"] == uid
    assert e["shares"][0]["user"]["username"].startswith("deleted_")  # частка збережена, юзер анонімізований

    # редагування витрати з часткою/платником видаленого користувача заборонене (400)
    r = client.patch(f"/trips/{trip['id']}/budget/expenses/{e['id']}", json={"name": "Нове"}, headers=org)
    assert r.status_code == 400
    assert "видалених" in r.json()["detail"]

    # видалення такої витрати ТАКОЖ заборонене (Soft Delete: не можна чіпати фінзаписи
    # за участю колишніх/видалених учасників)
    r = client.delete(f"/trips/{trip['id']}/budget/expenses/{e['id']}", headers=org)
    assert r.status_code == 400


def test_soft_delete_after_settlements(client, auth_headers):
    """Після повного розрахунку soft delete зберігає транзакції, а юзер анонімізується."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_sd", "user_sd")
    add_contribution(client, trip["id"], "100.00", org)
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], org, "Обід", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    # повне врегулювання: банк роздається обом учасникам
    st = settlement(client, trip["id"], org)
    assert dec(st["bank_balance"]) == dec("100.00")
    for uid_ in (uid, oid):
        r = confirm(client, trip["id"], org, "bank_payout", None, uid_, "50.00", st["finance_version"])
        assert r.status_code == 200, r.text
        st = settlement(client, trip["id"], org)

    assert delete_account(client, user).status_code == 200

    # транзакції розрахунку збережені, отримувач анонімізований
    tx = transactions(client, trip["id"], org)
    payouts = [t for t in tx if t["type"] == "bank_payout"]
    assert len(payouts) == 2
    to_user = next(t for t in payouts if t["to_user"]["id"] == uid)
    assert to_user["to_user"]["username"].startswith("deleted_")

    ov = overview(client, trip["id"], org)
    part = next(p for p in ov["participants"] if p["user"]["id"] == uid)
    assert part["is_deleted"] is True
    assert dec(part["net"]) == dec("0.00")

    # видалений користувач більше не може автентифікуватися
    assert client.get("/users/me", headers=user).status_code == 401
