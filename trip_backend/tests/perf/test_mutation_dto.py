import pytest
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError

from database import SessionLocal, engine
from tests.budget.helpers import (
    add_contribution, add_expense, budget_list, finance_version,
)
from tests.helpers import make_two_user_trip
from tests.items.helpers import create_category, create_item


@pytest.mark.parametrize("operation", [
    "create_contribution", "update_contribution", "create_expense", "update_expense",
    "create_item", "update_item", "assign_item", "unassign_item", "transfer_owner",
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
    elif operation == "transfer_owner":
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
    elif operation == "transfer_owner":
        assert body["id"] == tid and body["owner"]["id"] == uid
        assert {user["id"] for user in body["participants"]} == {oid}
    else:
        assert body["category"] == category
        assert body["created_by"]["id"] == oid
        assert body["name"] == ("Палатка" if operation == "update_item" else "Намет")
        assert [(a["user"]["id"], a["quantity"]) for a in body["assignments"]] == (
            [(uid, 2)] if operation == "assign_item" else []
        )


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