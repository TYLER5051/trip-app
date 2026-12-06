import pytest

import models
from database import SessionLocal
from routers import items
from tests.budget.helpers import create_trip, delete_account, finance_version, make_two_user_trip
from tests.items.test_items_core import create_item
from tests.items.test_items_move import create_category
from tests.locks.lock_harness import assert_outcome, check_state, locked_requests
from tests.locks.test_delete_account_races_api import assert_deleted, identity


def mutate(api, headers, iid, operation, category_id=None):
    url = f"/items/{iid}"
    if operation == "assign":
        return api.post(f"{url}/assign", headers=headers, json={"quantity": 1})
    if operation == "unassign":
        return api.delete(f"{url}/assign", headers=headers)
    if operation == "move":
        return api.patch(url, headers=headers, json={"category_id": category_id})
    if operation == "quantity":
        return api.patch(url, headers=headers, json={"quantity": 3})
    assert operation == "delete"
    return api.delete(url, headers=headers)


def assignments(db, iid):
    return {row.user_id: row.quantity for row in db.query(models.ItemAssignment).filter_by(item_id=iid)}


@pytest.mark.parametrize(("operation", "deletion"), [
    ("assign", "delete_trip"), ("assign", "delete_owner"),
    ("move", "delete_trip"), ("unassign", "delete_trip"), ("delete", "delete_trip"),
    ("quantity", "delete_trip"),
])
def test_item_write_vs_trip_cascade(client, auth_headers, locked_requests, operation, deletion):
    owner = auth_headers("packing_owner")
    oid, token_version = identity(client, owner)
    tid = create_trip(client, owner)["id"]
    original_category = create_category(client, owner, tid, "Спорядження")["id"]
    target_category = (
        create_category(client, owner, tid, "Інше спорядження")["id"] if operation == "move" else None
    )
    iid = create_item(client, owner, tid, original_category, "Намет", quantity=2)["id"]
    if operation in ("unassign", "delete"):
        seeded = mutate(client, owner, iid, "assign")
        assert seeded.status_code == 200, seeded.text
    before_version = finance_version(tid)
    action = {"assign": "item_assigned", "move": "item_moved", "unassign": "item_unassigned",
              "delete": "item_deleted"}.get(operation)

    def write(api):
        return mutate(api, owner, iid, operation, target_category)

    def remove(api):
        if deletion == "delete_owner":
            return delete_account(api, owner)
        return api.delete(f"/trips/{tid}", headers=owner)

    first, second, removed_first = locked_requests(
        write, remove, hold=(items, "get_trip_item"), db_arg=1, allow_second_to_finish=True,
    )
    expected = ((401 if deletion == "delete_owner" else 404) if removed_first else 200, 200)

    def final_state():
        removed = second.status == 200
        written = first.status == 200
        with SessionLocal() as db:
            trip = db.get(models.Trip, tid)
            item = db.get(models.Item, iid)
            if removed:
                assert trip is None and item is None
                assert not assignments(db, iid)
                assert not db.query(models.Category).filter_by(trip_id=tid).count()
                assert not db.query(models.Activity).filter_by(trip_id=tid).count()
            else:
                assert trip.owner_id == oid and not trip.participants
                assert trip.finance_version == before_version
                if action:
                    assert db.query(models.Activity).filter_by(trip_id=tid, action=action).count() == int(written)
                if operation == "delete" and written:
                    assert item is None and not assignments(db, iid)
                else:
                    assert item.quantity == (3 if operation == "quantity" and written else 2)
                    assert item.category_id == (target_category if operation == "move" and written else original_category)
                    assigned = (operation == "assign" and written) or (operation in ("unassign", "delete") and not written)
                    assert assignments(db, iid) == ({oid: 1} if assigned else {})
        if removed and deletion == "delete_owner":
            assert_deleted(client, owner, oid, token_version)
        else:
            assert identity(client, owner) == (oid, token_version)
        if removed:
            assert client.get(f"/trips/{tid}", headers=owner).status_code == (
                401 if deletion == "delete_owner" else 404
            )

    assert_outcome((first, second), expected, check_state(final_state))


@pytest.mark.parametrize(("operation", "revocation"), [
    ("assign", "delete_member"), ("assign", "leave"), ("assign", "remove"),
    ("quantity", "remove"), ("unassign", "leave"), ("delete", "remove"),
    ("create", "delete_member"), ("copy", "leave"),
])
def test_item_write_vs_revoked_access(client, auth_headers, locked_requests, operation, revocation):
    owner, member, trip, oid, uid = make_two_user_trip(client, auth_headers)
    tid = trip["id"]
    url = f"/trips/{tid}"
    _, token_version = identity(client, member)
    cat = create_category(client, owner, tid, "Спорядження")["id"]
    iid = create_item(client, member, tid, cat, "Намет", quantity=2)["id"]
    assert mutate(client, owner, iid, "assign").status_code == 200
    if operation == "unassign":
        assert mutate(client, member, iid, "assign").status_code == 200
    if operation == "copy":
        source = create_trip(client, member)["id"]
        source_category = create_category(client, member, source, "Харчі")["id"]
        create_item(client, member, source, source_category, "Вода", quantity=3)
    before_version = finance_version(tid)

    def snapshot():
        with SessionLocal() as db:
            return (
                [(row.name, row.quantity, assignments(db, row.id)) for row in
                 db.query(models.Item).filter_by(trip_id=tid).order_by(models.Item.id)],
                [row.name for row in db.query(models.Category).filter_by(trip_id=tid).order_by(models.Category.id)],
                [row.action for row in db.query(models.Activity).filter_by(trip_id=tid).order_by(models.Activity.id)],
            )

    _, original_categories, original_activity = snapshot()

    def write(api):
        if operation == "create":
            return api.post("/items/", headers=member, json={
                "name": "Вода", "trip_id": tid, "category_id": cat, "quantity": 3,
            })
        if operation == "copy":
            return api.post(f"{url}/copy-items", headers=member, json={"source_trip_id": source})
        return mutate(api, member, iid, operation)

    def revoke(api):
        if revocation == "delete_member":
            return delete_account(api, member)
        path = "leave" if revocation == "leave" else f"participants/{uid}"
        return api.delete(f"{url}/{path}", headers=member if revocation == "leave" else owner)

    first, second, revoked_first = locked_requests(write, revoke, allow_second_to_finish=True)
    denied = 401 if revocation == "delete_member" else 403
    expected = (denied if revoked_first else 200, 200)

    def final_state():
        revoked = second.status == 200
        valid_write = not revoked_first and first.status == 200
        expected_assignments = {oid: 1}
        if not revoked and (operation == "unassign" and not valid_write or operation == "assign" and valid_write):
            expected_assignments[uid] = 1
        expected_items = [("Намет", 3 if operation == "quantity" and valid_write else 2, expected_assignments)]
        categories, activity = original_categories.copy(), original_activity.copy()
        if valid_write:
            if operation in ("copy", "create"):
                expected_items.append(("Вода", 3, {}))
            if operation == "copy":
                categories.append("Харчі")
            if operation == "delete":
                expected_items.clear()
                activity.extend(["item_unassigned", "item_deleted"])
            if operation in ("assign", "unassign", "create"):
                activity.append({"assign": "item_assigned", "unassign": "item_unassigned", "create": "item_created"}[operation])
        with SessionLocal() as db:
            current = db.get(models.Trip, tid)
            assert current.owner_id == oid
            assert {user.id for user in current.participants} == (set() if revoked else {uid})
        assert finance_version(tid) == before_version + revoked
        if revoked:
            assert client.get(url, headers=member).status_code == denied
            later = write(client)
            later_status = 404 if operation == "delete" and first.status == 200 else denied
            assert later.status_code == later_status, later.text
        if revoked and revocation == "delete_member":
            assert_deleted(client, member, uid, token_version)
        else:
            assert identity(client, member) == (uid, token_version)
        actual_items, actual_categories, actual_activity = snapshot()
        assert actual_items == expected_items
        assert actual_categories == categories
        assert actual_activity == activity

    assert_outcome((first, second), expected, check_state(final_state))