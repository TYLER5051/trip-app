import pytest
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError

import models
from schemas import TripDetailResponse
from database import SessionLocal, engine
from tests.budget.helpers import (
    add_contribution, add_expense, budget_list, finance_version,
)
from tests.helpers import make_two_user_trip, trip_detail
from tests.items.helpers import create_category, create_item


@pytest.mark.parametrize("operation", [
    "create_contribution", "update_contribution", "create_expense", "update_expense",
    "create_item", "update_item", "assign_item", "unassign_item",
    "create_trip", "update_trip", "transfer_owner",
])
def test_mutation_dto_without_post_commit_select(client, auth_headers, operation):
    owner, member, trip, oid, uid = make_two_user_trip(client, auth_headers)
    tid = trip["id"]
    url = f"/trips/{tid}"
    method, headers = "POST", owner
    if operation.endswith("contribution"):
        collection = "contributions"
        path = f"{url}/budget/{collection}"
        payload = {"amount": "10", "note": "Внесок"}
        if operation.startswith("update"):
            original = add_contribution(client, tid, "20.00", owner)
            method, path = "PATCH", f"{path}/{original['id']}"
    elif operation.endswith("expense"):
        collection = "expenses"
        path = f"{url}/budget/{collection}"
        shares = [{"user_id": uid, "amount": "10"}]
        payload = {"name": "Квитки", "amount": "10", "shares": shares,
                   "paid_from_pool": False, "paid_by_user_id": uid}
        if operation.startswith("update"):
            original = add_expense(client, tid, owner, "Проїзд", "20.00", [
                {"user_id": uid, "amount": "20.00"},
            ], paid_from_pool=False, paid_by_user_id=oid)
            method, path = "PATCH", f"{path}/{original['id']}"
    elif operation == "create_trip":
        path, payload = "/trips/", {"title": "Новий похід"}
    elif operation == "update_trip":
        method, path, payload = "PATCH", url, {"title": "Оновлений похід"}
    elif operation == "transfer_owner":
        category = create_category(client, owner, tid, "Спорядження")
        item = create_item(client, owner, tid, category["id"], "Намет", quantity=7)
        create_item(client, owner, tid, category["id"], "Ліхтар", quantity=4)
        for headers_, quantity in ((owner, 2), (member, 3)):
            assigned = client.post(f"/items/{item['id']}/assign", headers=headers_, json={"quantity": quantity})
            assert assigned.status_code == 200, assigned.text
        method, path = "PATCH", f"{url}/transfer-owner"
        payload = {"new_owner_id": uid}
    else:
        category = create_category(client, owner, tid, "Спорядження")
        payload = {"name": "Намет", "quantity": 2, "category_id": category["id"], "trip_id": tid}
        path = "/items/"
        if operation != "create_item":
            item = create_item(client, owner, tid, category["id"], "Намет", quantity=2)
            path = f"/items/{item['id']}"
            if operation == "update_item":
                method, payload = "PATCH", {"name": "Палатка"}
            else:
                path += "/assign"
                headers, payload = member, {"quantity": 2}
                if operation == "unassign_item":
                    assigned = client.post(path, headers=member, json=payload)
                    assert assigned.status_code == 200, assigned.text
                    method, payload = "DELETE", None

    commits = []
    selects = []

    def committed(session):
        commits.append(session)

    def record_sql(conn, cursor, statement, parameters, context, executemany):
        if commits and statement.lstrip().upper().startswith("SELECT"):
            selects.append(statement)

    event.listen(SessionLocal, "after_commit", committed)
    event.listen(engine, "before_cursor_execute", record_sql)
    try:
        response = client.request(method, path, headers=headers, json=payload)
    finally:
        event.remove(engine, "before_cursor_execute", record_sql)
        event.remove(SessionLocal, "after_commit", committed)

    assert response.status_code == 200, response.text
    assert len(commits) == 1
    assert not selects, selects
    body = response.json()
    if operation.endswith(("contribution", "expense")):
        (persisted,) = budget_list(client, tid, owner)[collection]
        assert body == persisted
        if collection == "contributions":
            assert body["user"]["id"] == oid
        else:
            assert body["paid_by_user"]["id"] == uid
            assert body["created_by"]["id"] == oid
            assert [share["user"]["id"] for share in body["shares"]] == [uid]
    elif operation in {"create_trip", "update_trip", "transfer_owner"}:
        assert body == trip_detail(client, body["id"], owner)
        if operation == "transfer_owner":
            assert body["id"] == tid and body["owner"]["id"] == uid
            assert {user["id"] for user in body["participants"]} == {oid}
            assert (body["total_items"], body["packed_items"]) == (11, 5)
        else:
            assert body["title"] == payload["title"] and body["owner"]["id"] == oid
            assert (body["total_items"], body["packed_items"]) == (0, 0)
            assert body["id"] != tid if operation == "create_trip" else body["id"] == tid
    else:
        assert body["category"] == category
        assert body["created_by"]["id"] == oid
        assert body["name"] == ("Палатка" if operation == "update_item" else "Намет")
        assert [(a["user"]["id"], a["quantity"]) for a in body["assignments"]] == (
            [(uid, 2)] if operation == "assign_item" else []
        )


@pytest.mark.parametrize("operation", ["create_trip", "update_trip", "transfer_owner"])
def test_trip_mutation_rolls_back_when_dto_fails(client, auth_headers, monkeypatch, operation):
    owner, _, trip, oid, uid = make_two_user_trip(client, auth_headers)
    tid = trip["id"]
    url = f"/trips/{tid}"

    def snapshot():
        with SessionLocal() as db:
            return tuple(
                set(db.execute(select(table)).tuples())
                for table in (models.Trip.__table__, models.Activity.__table__, models.trip_users)
            )

    before = snapshot()
    attempted = []

    def reject_dto(cls, obj):
        attempted.append((obj.id, obj.owner_id, obj.title))
        raise ValueError("test trip DTO failure")

    monkeypatch.setattr(TripDetailResponse, "model_validate", classmethod(reject_dto))

    with pytest.raises(ValueError, match="^test trip DTO failure$"):
        if operation == "create_trip":
            client.post("/trips/", headers=owner, json={"title": "Новий похід"})
        elif operation == "update_trip":
            client.patch(url, headers=owner, json={"title": "Оновлений похід"})
        else:
            client.patch(f"{url}/transfer-owner", headers=owner, json={"new_owner_id": uid})

    ((attempted_id, attempted_owner, attempted_title),) = attempted
    if operation == "create_trip":
        assert attempted_id is not None and attempted_id != tid
        assert (attempted_owner, attempted_title) == (oid, "Новий похід")
    elif operation == "update_trip":
        assert (attempted_id, attempted_owner, attempted_title) == (tid, oid, "Оновлений похід")
    else:
        assert (attempted_id, attempted_owner) == (tid, uid)
    assert snapshot() == before


def test_contribution_dto_is_not_returned_when_commit_fails(client, auth_headers):
    owner, _, trip, _, _ = make_two_user_trip(client, auth_headers)
    tid = trip["id"]
    before = budget_list(client, tid, owner)
    version = finance_version(tid)
    attempts = []

    def reject_commit(connection):
        attempts.append(connection)
        raise IntegrityError(None, None, RuntimeError("test commit rejected"))

    event.listen(engine, "commit", reject_commit)
    try:
        response = client.post(f"/trips/{tid}/budget/contributions", headers=owner, json={"amount": "10.00"})
    finally:
        event.remove(engine, "commit", reject_commit)

    assert len(attempts) == 1
    assert response.status_code == 409, response.text
    assert set(response.json()) == {"detail"}
    assert budget_list(client, tid, owner) == before
    assert finance_version(tid) == version