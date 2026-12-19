"""
Тести внесків у спільний банк.

Правила:
  - внесок може створювати будь-який учасник активної поїздки (не архівованої);
  - amount обов'язково > 0, note ≤ 200 символів;
  - редагувати/видаляти внесок може лише його автор або організатор;
  - банк не повинен піти в мінус: зменшення/видалення внеску, що виснажує банк, заборонене.
"""
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import event

import models
from database import engine
from tests.helpers import create_trip, join_trip, owner_id, trip_detail
from tests.budget.helpers import (
    add_contribution,
    add_expense,
    budget_list,
    delete_account,
    overview,
    dec,
    finance_version,
)


def test_create_contribution_basic(client, auth_headers):
    org = auth_headers("org_c")
    trip = create_trip(client, org)

    c = add_contribution(client, trip["id"], "100.00", org, note="перший внесок")
    assert c["amount"] == "100.00"
    assert c["note"] == "перший внесок"
    assert c["user"]["username"] == "org_c"

    data = budget_list(client, trip["id"], org)
    assert data["total"] == 1
    assert data["contributions"][0]["amount"] == "100.00"

    ov = overview(client, trip["id"], org)
    assert dec(ov["bank_balance"]) == Decimal("100.00")
    assert dec(ov["total_contributions"]) == Decimal("100.00")


def test_amount_must_be_positive(client, auth_headers):
    org = auth_headers("org_c")
    trip = create_trip(client, org)
    for bad in ("0.00", "-5.00"):
        r = client.post(f"/trips/{trip['id']}/budget/contributions", json={"amount": bad}, headers=org)
        assert r.status_code == 422, (bad, r.text)


def test_note_too_long_rejected(client, auth_headers):
    org = auth_headers("org_c")
    trip = create_trip(client, org)
    r = client.post(
        f"/trips/{trip['id']}/budget/contributions",
        json={"amount": "10.00", "note": "а" * 201},
        headers=org,
    )
    assert r.status_code == 422


def test_outsider_forbidden(client, auth_headers):
    org = auth_headers("org_c")
    outsider = auth_headers("outsider_c")
    trip = create_trip(client, org)

    r = client.get(f"/trips/{trip['id']}/budget", headers=outsider)
    assert r.status_code == 403
    r = client.post(f"/trips/{trip['id']}/budget/contributions", json={"amount": "10.00"}, headers=outsider)
    assert r.status_code == 403


def test_archived_trip_rejects_mutations(client, auth_headers):
    org = auth_headers("org_c")
    trip = create_trip(client, org)
    r = client.post(f"/trips/{trip['id']}/archive", headers=org)
    assert r.status_code == 200, r.text

    r = client.post(f"/trips/{trip['id']}/budget/contributions", json={"amount": "10.00"}, headers=org)
    assert r.status_code == 400
    # читання з архіву доступне
    r = client.get(f"/trips/{trip['id']}/budget", headers=org)
    assert r.status_code == 200


def test_update_own_contribution(client, auth_headers):
    org = auth_headers("org_c")
    trip = create_trip(client, org)
    c = add_contribution(client, trip["id"], "50.00", org, note="Початкова примітка")
    url = f"/trips/{trip['id']}/budget/contributions/{c['id']}"

    r = client.patch(url, json={"amount": "80.00"}, headers=org)
    assert r.status_code == 200, r.text
    assert r.json() == {**c, "amount": "80.00"}

    for note in ("Оновлена примітка", None):
        r = client.patch(url, json={"note": note}, headers=org)
        assert r.status_code == 200, r.text
        expected = {**c, "amount": "80.00", "note": note}
        assert r.json() == expected
        assert budget_list(client, trip["id"], org)["contributions"] == [expected]

    assert dec(overview(client, trip["id"], org)["bank_balance"]) == Decimal("80.00")


def test_participant_cannot_update_foreign_contribution(client, auth_headers):
    org = auth_headers("org_c")
    user = auth_headers("user_c")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)

    c = add_contribution(client, trip["id"], "50.00", user)
    r = client.patch(f"/trips/{trip['id']}/budget/contributions/{c['id']}", json={"amount": "1.00"}, headers=org)
    assert r.status_code == 200, r.text  # організатор може редагувати чужий внесок

    c2 = add_contribution(client, trip["id"], "60.00", org)
    r = client.patch(f"/trips/{trip['id']}/budget/contributions/{c2['id']}", json={"amount": "1.00"}, headers=user)
    assert r.status_code == 403


def test_participant_cannot_delete_foreign_contribution(client, auth_headers):
    org = auth_headers("org_c")
    user = auth_headers("user_c")
    trip = create_trip(client, org)
    join_trip(client, trip["id"], user, org)

    c = add_contribution(client, trip["id"], "50.00", org)
    r = client.delete(f"/trips/{trip['id']}/budget/contributions/{c['id']}", headers=user)
    assert r.status_code == 403


def test_delete_own_contribution(client, auth_headers):
    org = auth_headers("org_c")
    trip = create_trip(client, org)
    c = add_contribution(client, trip["id"], "50.00", org)

    r = client.delete(f"/trips/{trip['id']}/budget/contributions/{c['id']}", headers=org)
    assert r.status_code == 200, r.text
    assert budget_list(client, trip["id"], org)["total"] == 0
    assert dec(overview(client, trip["id"], org)["bank_balance"]) == Decimal("0")


def _funded_expense(client, auth_headers):
    org = auth_headers("org_c")
    user = auth_headers("user_c")
    trip_id = create_trip(client, org)["id"]
    join_trip(client, trip_id, user, org)
    oid = owner_id(client, trip_id, org)
    contribution = add_contribution(client, trip_id, "100.00", user)
    add_expense(client, trip_id, org, "Повний банк", "100.00", [{"user_id": oid, "amount": "100.00"}])
    return org, user, trip_id, contribution


def _assert_overdraw_rejected(client, response, trip_id, org, contribution, version):
    assert response.status_code == 400, response.text
    assert response.json()["detail"] == "Недостатньо коштів у банку. Поповніть банк або позначте оплату як особисту"
    assert budget_list(client, trip_id, org)["contributions"] == [contribution]
    assert dec(overview(client, trip_id, org)["bank_balance"]) == dec("0.00")
    assert finance_version(trip_id) == version


def test_delete_contribution_cannot_overdraw_bank(client, auth_headers):
    org, user, trip_id, c = _funded_expense(client, auth_headers)
    version = finance_version(trip_id)
    r = client.delete(f"/trips/{trip_id}/budget/contributions/{c['id']}", headers=user)
    _assert_overdraw_rejected(client, r, trip_id, org, c, version)


def test_update_contribution_cannot_overdraw_bank(client, auth_headers):
    org, user, trip_id, c = _funded_expense(client, auth_headers)
    version = finance_version(trip_id)
    r = client.patch(f"/trips/{trip_id}/budget/contributions/{c['id']}", json={"amount": "50.00"}, headers=user)
    _assert_overdraw_rejected(client, r, trip_id, org, c, version)


def test_update_contribution_rejects_empty_patch_and_null_amount(client, auth_headers):
    org = auth_headers("org_c")
    trip = create_trip(client, org)
    trip_id = trip["id"]
    c = add_contribution(client, trip_id, "50.00", org, note="Початкова примітка")
    url = f"/trips/{trip_id}/budget/contributions/{c['id']}"
    before = budget_list(client, trip_id, org)
    version = finance_version(trip_id)

    for payload, status in (({}, 400), ({"amount": None, "note": None}, 422)):
        r = client.patch(url, json=payload, headers=org)
        assert r.status_code == status, (payload, r.text)
        assert budget_list(client, trip_id, org) == before
        assert finance_version(trip_id) == version


def test_budget_list_pagination_newest_first(client, auth_headers, db_session):
    org = auth_headers("org_c")
    trip_id = create_trip(client, org)["id"]
    oid = owner_id(client, trip_id, org)
    other_trip_id = create_trip(client, org, "Інша поїздка")["id"]
    contributions = [add_contribution(client, trip_id, amount, org)["id"] for amount in ("10.00", "20.00", "30.00")]
    add_contribution(client, other_trip_id, "40.00", org)

    shares = [{"user_id": oid, "amount": "1.00"}]
    first = add_expense(client, trip_id, org, "Перша витрата", "1.00", shares)["id"]
    second = add_expense(client, trip_id, org, "Друга витрата", "1.00", shares)["id"]
    add_expense(client, other_trip_id, org, "Чужа витрата", "1.00", shares)

    older = datetime(2025, 1, 1, tzinfo=timezone.utc)
    newer = datetime(2025, 1, 2, tzinfo=timezone.utc)
    for contribution_id, created_at in zip(contributions, (newer, newer, older)):
        db_session.get(models.Contribution, contribution_id).created_at = created_at
    db_session.get(models.Expense, first).created_at = newer
    db_session.get(models.Expense, second).created_at = older
    db_session.commit()

    for offset, contribution_ids, expense_ids in (
        (0, [contributions[1]], [first]),
        (1, [contributions[0]], [second]),
        (2, [contributions[2]], []),
        (3, [], []),
    ):
        data = budget_list(client, trip_id, org, limit=1, offset=offset)
        assert (data["total"], data["limit"], data["offset"]) == (5, 1, offset)
        assert [record["id"] for record in data["contributions"]] == contribution_ids
        assert [record["id"] for record in data["expenses"]] == expense_ids


def test_budget_list_loads_inactive_contributors_without_n_plus_one(client, auth_headers):
    org = auth_headers("org_qc")
    trip_id = create_trip(client, org)["id"]
    expected = []

    def add_inactive_contributor(index):
        username = f"contributor_{index}"
        user = auth_headers(username)
        join_trip(client, trip_id, user, org)
        record = add_contribution(client, trip_id, f"{index + 1}.01", user, note=username)
        if index % 2:
            r = delete_account(client, user)
        else:
            r = client.delete(f"/trips/{trip_id}/leave", headers=user)
        assert r.status_code == 200, r.text
        expected.insert(0, (record, bool(index % 2)))

    def measure_list():
        assert trip_detail(client, trip_id, org)["participants"] == []
        statements = []

        def record_sql(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(engine, "before_cursor_execute", record_sql)
        try:
            result = budget_list(client, trip_id, org)
        finally:
            event.remove(engine, "before_cursor_execute", record_sql)
        assert result["total"] == len(expected)
        assert result["expenses"] == []
        assert len(result["contributions"]) == len(expected)
        for actual, (record, deleted) in zip(result["contributions"], expected):
            if deleted:
                user = actual["user"]
                assert user["username"].startswith(f"deleted_{record['user']['id']}_")
                record = {**record, "user": {**record["user"], "username": user["username"], "avatar_color": None}}
            assert actual == record
        return len(statements)

    for index in range(2):
        add_inactive_contributor(index)
    small = measure_list()
    for index in range(2, 8):
        add_inactive_contributor(index)
    large = measure_list()
    counts = f"GET /budget SQL: 2 contributions = {small}; 8 contributions = {large}"
    print(counts)
    assert 0 < small == large, counts


def test_contribution_logged_to_activity(client, auth_headers):
    org = auth_headers("org_c")
    trip = create_trip(client, org)
    c = add_contribution(client, trip["id"], "42.00", org)

    feed = client.get("/users/me/activities", headers=org).json()["items"]
    act = next(a for a in feed if a["action"] == "contribution_added")
    assert act["trip_id"] == trip["id"]
    assert act["details"]["amount"] == "42.00"
    assert act["details"]["contribution_id"] == c["id"]

    r = client.delete(f"/trips/{trip['id']}/budget/contributions/{c['id']}", headers=org)
    assert r.status_code == 200, r.text
    feed = client.get("/users/me/activities", headers=org).json()["items"]
    assert any(a["action"] == "contribution_deleted" for a in feed)
