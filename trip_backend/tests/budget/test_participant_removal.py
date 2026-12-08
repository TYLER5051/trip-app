"""
Тести видалення учасника з фінансовими записами.

Правила:
  - remove_participant / leave ДОЗВОЛЕНІ навіть за наявності фінзаписів:
    фінансову історію (внески, витрати, частки) збережено, а учасник стає
    «колишнім» (is_former=True) у розрахунках;
  - без таких записів removal/leave працюють як раніше (200);
  - редагування/видалення фінзаписів колишніх учасників блокуються.
"""
from tests.helpers import create_trip, join_trip, make_two_user_trip, owner_id, trip_detail, user_id_of
from tests.budget.helpers import (
    add_contribution,
    add_expense,
    budget_list,
    overview,
    dec,
    finance_version,
    settlement
)


def test_remove_allowed_contribution_preserved(client, auth_headers):
    org = auth_headers("org_p")
    user = auth_headers("user_p")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)

    add_contribution(client, trip["id"], "100.00", user)
    uid = user_id_of(client, trip["id"], "user_p", org)

    r = client.delete(f"/trips/{trip['id']}/participants/{uid}", headers=org)
    assert r.status_code == 200, r.text
    assert not any(u["id"] == uid for u in trip_detail(client, trip["id"], org)["participants"])

    # внесок збережено, юзер лишився в розрахунках як «колишній»
    data = budget_list(client, trip["id"], org)
    assert data["total"] == 1
    assert data["contributions"][0]["user"]["id"] == uid

    part = next(p for p in overview(client, trip["id"], org)["participants"] if p["user"]["id"] == uid)
    assert part["is_former"] is True
    assert dec(part["contributed"]) == dec("100.00")
    assert dec(part["net"]) == dec("100.00")


def test_leave_allowed_contribution_preserved(client, auth_headers):
    org = auth_headers("org_p")
    user = auth_headers("user_p")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)

    add_contribution(client, trip["id"], "100.00", user)
    uid = user_id_of(client, trip["id"], "user_p", org)
    r = client.delete(f"/trips/{trip['id']}/leave", headers=user)
    assert r.status_code == 200, r.text

    assert budget_list(client, trip["id"], org)["total"] == 1
    part = next(p for p in overview(client, trip["id"], org)["participants"] if p["user"]["id"] == uid)
    assert part["is_former"] is True
    assert dec(part["contributed"]) == dec("100.00")


def test_remove_allowed_personal_expense_preserved(client, auth_headers):
    org = auth_headers("org_p")
    user = auth_headers("user_p")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)
    uid = user_id_of(client, trip["id"], "user_p", org)

    add_expense(client, trip["id"], user, "Таксі", "50.00",
                [{"user_id": uid, "amount": "50.00"}],
                paid_from_pool=False, paid_by_user_id=uid)

    r = client.delete(f"/trips/{trip['id']}/participants/{uid}", headers=org)
    assert r.status_code == 200, r.text

    expenses = budget_list(client, trip["id"], org)["expenses"]
    assert len(expenses) == 1
    assert expenses[0]["paid_by_user"]["id"] == uid
    assert expenses[0]["shares"][0]["user"]["id"] == uid


def test_remove_allowed_share_only_preserved(client, auth_headers):
    org = auth_headers("org_p")
    user = auth_headers("user_p")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)
    oid = owner_id(client, trip["id"], org)
    uid = user_id_of(client, trip["id"], "user_p", org)

    # сам юзер нічого не створював — лише фігурує у частці чужої витрати
    add_contribution(client, trip["id"], "200.00", org)
    add_expense(client, trip["id"], org, "Обід", "200.00",
                [{"user_id": oid, "amount": "100.00"}, {"user_id": uid, "amount": "100.00"}])

    r = client.delete(f"/trips/{trip['id']}/participants/{uid}", headers=org)
    assert r.status_code == 200, r.text

    expenses = budget_list(client, trip["id"], org)["expenses"]
    assert any(s["user"]["id"] == uid for s in expenses[0]["shares"])
    part = next(p for p in overview(client, trip["id"], org)["participants"] if p["user"]["id"] == uid)
    assert part["is_former"] is True
    assert dec(part["share_costs"]) == dec("100.00")


def test_remove_allowed_user_created_pool_expense(client, auth_headers):
    org = auth_headers("org_p")
    user = auth_headers("user_p")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)
    oid = owner_id(client, trip["id"], org)
    uid = user_id_of(client, trip["id"], "user_p", org)

    add_contribution(client, trip["id"], "200.00", org)
    # автор витрати — user (платник None, оплата з банку)
    add_expense(client, trip["id"], user, "Продукти", "100.00",
                [{"user_id": oid, "amount": "50.00"}, {"user_id": uid, "amount": "50.00"}])

    r = client.delete(f"/trips/{trip['id']}/participants/{uid}", headers=org)
    assert r.status_code == 200, r.text

    expenses = budget_list(client, trip["id"], org)["expenses"]
    assert len(expenses) == 1
    assert expenses[0]["created_by"]["id"] == uid
    assert any(s["user"]["id"] == uid for s in expenses[0]["shares"])


def test_remove_ok_after_finances_cleared(client, auth_headers):
    org = auth_headers("org_p")
    user = auth_headers("user_p")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)
    uid = user_id_of(client, trip["id"], "user_p", org)

    c = add_contribution(client, trip["id"], "100.00", user)
    assert client.delete(f"/trips/{trip['id']}/budget/contributions/{c['id']}", headers=org).status_code == 200

    r = client.delete(f"/trips/{trip['id']}/participants/{uid}", headers=org)
    assert r.status_code == 200, r.text


def test_remove_ok_without_budget_records(client, auth_headers):
    org = auth_headers("org_p")
    user = auth_headers("user_p")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)
    uid = user_id_of(client, trip["id"], "user_p", org)

    r = client.delete(f"/trips/{trip['id']}/participants/{uid}", headers=org)
    assert r.status_code == 200, r.text
    assert not any(u["username"] == "user_p" for u in trip_detail(client, trip["id"], org)["participants"])


def test_leave_ok_without_budget_records(client, auth_headers):
    org = auth_headers("org_p")
    user = auth_headers("user_p")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)

    r = client.delete(f"/trips/{trip['id']}/leave", headers=user)
    assert r.status_code == 200, r.text
    assert not any(u["username"] == "user_p" for u in trip_detail(client, trip["id"], org)["participants"])


def test_leave_archived_trip_without_finances_allowed(client, auth_headers):
    org = auth_headers("org_p")
    user = auth_headers("user_p")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)
    assert client.post(f"/trips/{trip['id']}/archive", headers=org).status_code == 200

    r = client.delete(f"/trips/{trip['id']}/leave", headers=user)
    assert r.status_code == 200, r.text
def test_leave_and_rejoin_preserves_balance(client, auth_headers):
    """Вихід із позитивним балансом та повторне приєднання без втрати балансу."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_lj", "user_lj")
    add_contribution(client, trip["id"], "100.00", user)

    v0 = finance_version(trip["id"])
    r = client.delete(f"/trips/{trip['id']}/leave", headers=user)
    assert r.status_code == 200, r.text
    v1 = finance_version(trip["id"])
    assert v1 == v0 + 1

    part = next(p for p in overview(client, trip["id"], org)["participants"] if p["user"]["id"] == uid)
    assert part["is_former"] is True
    assert dec(part["contributed"]) == dec("100.00")
    assert dec(part["net"]) == dec("100.00")

    # повторне приєднання: баланс зберігається, учасник знову активний
    token = client.get(f"/trips/{trip['id']}/invite", headers=org).json()["invite_token"]
    r = client.post(f"/trips/invite/{token}", headers=user)
    assert r.status_code == 200, r.text

    v2 = finance_version(trip["id"])
    assert v2 == v1 + 1  # bump, бо є фінансова історія
    part = next(p for p in overview(client, trip["id"], org)["participants"] if p["user"]["id"] == uid)
    assert part["is_former"] is False
    assert dec(part["contributed"]) == dec("100.00")
    assert dec(part["net"]) == dec("100.00")


def test_remove_former_with_negative_balance(client, auth_headers):
    """Видалення учасника з від'ємним балансом зберігає борг у розрахунках."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_ng", "user_ng")
    add_contribution(client, trip["id"], "200.00", org)
    add_expense(client, trip["id"], org, "Обід", "200.00",
                [{"user_id": oid, "amount": "100.00"}, {"user_id": uid, "amount": "100.00"}])

    r = client.delete(f"/trips/{trip['id']}/participants/{uid}", headers=org)
    assert r.status_code == 200, r.text

    part = next(p for p in overview(client, trip["id"], org)["participants"] if p["user"]["id"] == uid)
    assert part["is_former"] is True
    assert dec(part["net"]) == dec("-100.00")

    st = settlement(client, trip["id"], org)
    got = [(t["from_user"]["id"], t["to_user"]["id"], dec(t["amount"])) for t in st["transfers"]]
    assert got == [(uid, oid, dec("100.00"))]


def test_edit_financial_records_of_former_blocked(client, auth_headers):
    """Редагування/видалення фінзаписів колишніх учасників заборонене."""
    org, user, trip, oid, uid = make_two_user_trip(client, auth_headers, "org_fo", "user_fo")
    add_contribution(client, trip["id"], "100.00", user)
    add_expense(client, trip["id"], user, "Особисте", "50.00",
                [{"user_id": uid, "amount": "50.00"}], paid_from_pool=False, paid_by_user_id=uid)

    r = client.delete(f"/trips/{trip['id']}/leave", headers=user)
    assert r.status_code == 200, r.text

    data = budget_list(client, trip["id"], org)
    c = data["contributions"][0]
    e = data["expenses"][0]

    r = client.patch(f"/trips/{trip['id']}/budget/contributions/{c['id']}", json={"amount": "150.00"}, headers=org)
    assert r.status_code == 400, r.text
    r = client.delete(f"/trips/{trip['id']}/budget/contributions/{c['id']}", headers=org)
    assert r.status_code == 400, r.text
    r = client.patch(f"/trips/{trip['id']}/budget/expenses/{e['id']}", json={"name": "Нове"}, headers=org)
    assert r.status_code == 400, r.text
    r = client.delete(f"/trips/{trip['id']}/budget/expenses/{e['id']}", headers=org)
    assert r.status_code == 400, r.text
