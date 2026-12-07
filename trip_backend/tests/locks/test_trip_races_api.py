import pytest

import models
from database import SessionLocal
from routers import participants, trips
from tests.budget.helpers import create_trip, finance_version, make_two_user_trip
from tests.items.test_items_core import create_item
from tests.items.test_items_move import create_category
from tests.locks.lock_harness import assert_outcome, check_state, locked_requests


@pytest.mark.parametrize("operation", ["leave-then-create", "remove-then-update"])
def test_category_write_after_membership_revocation(client, auth_headers, locked_requests, operation):
    owner, member, trip, oid, uid = make_two_user_trip(client, auth_headers)
    tid = trip["id"]
    url = f"/trips/{tid}"
    original = create_category(client, member, tid, "Спорядження")["id"]
    before_version = finance_version(tid)
    leaving = operation == "leave-then-create"

    def revoke(api):
        if leaving:
            return api.delete(f"{url}/leave", headers=member)
        return api.delete(f"{url}/participants/{uid}", headers=owner)

    def write(api):
        if leaving:
            return api.post(f"{url}/categories/", headers=member, json={"name": "Харчі"})
        return api.patch(f"{url}/categories/{original}", headers=member, json={"name": "Харчі"})

    results = locked_requests(revoke, write, hold=(participants, "lock_trip"))

    def state():
        with SessionLocal() as db:
            row = db.get(models.Trip, tid)
            assert row.owner_id == oid and not row.participants
            assert row.finance_version == before_version + 1
            categories = db.query(models.Category).filter_by(trip_id=tid).all()
            assert [(c.id, c.name, c.created_by_id) for c in categories] == [(original, "Спорядження", uid)]
        assert client.get("/users/me", headers=member).status_code == 200
        assert client.get(url, headers=member).status_code == 403

    assert_outcome(results, (200, 403), check_state(state))


@pytest.mark.parametrize("operation", ["delete-category", "unarchive"])
def test_trip_deletion_precedes_mutation(client, auth_headers, locked_requests, operation):
    owner = auth_headers("trip_race_owner")
    tid = create_trip(client, owner)["id"]
    url = f"/trips/{tid}"
    cat = create_category(client, owner, tid, "Спорядження")["id"]
    iid = create_item(client, owner, tid, cat, "Намет", quantity=2)["id"]
    unarchiving = operation == "unarchive"
    if unarchiving:
        response = client.post(f"{url}/archive", headers=owner)
        assert response.status_code == 200 and response.json()["is_archived"], response.text

    def delete(api):
        return api.delete(url, headers=owner)

    def mutate(api):
        if unarchiving:
            return api.post(f"{url}/unarchive", headers=owner)
        return api.delete(f"{url}/categories/{cat}", headers=owner)

    results = locked_requests(delete, mutate, hold=(trips, "lock_trip"))

    def state():
        with SessionLocal() as db:
            assert db.get(models.Trip, tid) is None
            assert db.get(models.Category, cat) is None
            assert db.get(models.Item, iid) is None
            assert not db.query(models.Activity).filter_by(trip_id=tid).count()
        assert client.get("/users/me", headers=owner).status_code == 200
        assert client.get(url, headers=owner).status_code == 404

    assert_outcome(results, (200, 404), check_state(state))


def test_category_deletion_precedes_item_move(client, auth_headers, locked_requests):
    owner = auth_headers("category_race_owner")
    tid = create_trip(client, owner)["id"]
    url = f"/trips/{tid}"
    origin = create_category(client, owner, tid, "Спорядження")["id"]
    target = create_category(client, owner, tid, "Харчі")["id"]
    moving = create_item(client, owner, tid, origin, "Намет", quantity=2)["id"]
    reassigned = create_item(client, owner, tid, target, "Вода", quantity=3)["id"]
    version = finance_version(tid)

    def delete(api):
        return api.delete(f"{url}/categories/{target}", params={"move_to": origin}, headers=owner)

    def move(api):
        return api.patch(f"/items/{moving}", headers=owner, json={"category_id": target, "quantity": 5})

    results = locked_requests(delete, move, hold=(trips, "lock_trip"))

    def state():
        with SessionLocal() as db:
            assert db.get(models.Category, target) is None
            assert db.get(models.Category, origin) is not None
            rows = db.query(models.Item).filter_by(trip_id=tid).all()
            assert {row.id: (row.category_id, row.quantity) for row in rows} == {
                moving: (origin, 2), reassigned: (origin, 3),
            }
            activities = db.query(models.Activity.action).filter_by(trip_id=tid).all()
            assert activities.count(("category_deleted",)) == 1
            assert ("item_moved",) not in activities
        assert finance_version(tid) == version

    assert_outcome(results, (200, 404), check_state(state))


def test_category_creation_precedes_copy(client, auth_headers, locked_requests):
    owner = auth_headers("copy_race_owner")
    source = create_trip(client, owner, "Початкова поїздка")["id"]
    target = create_trip(client, owner, "Цільова поїздка")["id"]
    category = create_category(client, owner, source, "Спорядження")["id"]
    iid = create_item(client, owner, source, category, "Намет", quantity=2)["id"]
    versions = {tid: finance_version(tid) for tid in (source, target)}

    def create(api):
        return api.post(f"/trips/{target}/categories/", headers=owner, json={"name": "Спорядження"})

    def copy(api):
        return api.post(f"/trips/{target}/copy-items", headers=owner, json={"source_trip_id": source})

    results = locked_requests(create, copy, hold=(trips, "lock_trip"))

    def state():
        created, copied = results
        assert created.status == copied.status == 200
        cid = created.response.json()["id"]
        body = copied.response.json()
        assert (body["copied_items"], body["skipped_items"]) == (1, 0)
        with SessionLocal() as db:
            for tid, expected_category in ((target, cid), (source, category)):
                categories = db.query(models.Category).filter_by(trip_id=tid).all()
                assert [(c.id, c.name) for c in categories] == [(expected_category, "Спорядження")]
                row = db.query(models.Item).filter_by(trip_id=tid).one_or_none()
                assert row is not None
                assert (row.name, row.category_id, row.quantity) == ("Намет", expected_category, 2)
                assert (row.id == iid) == (tid == source)
                assert not row.assignments
                assert db.get(models.Trip, tid).finance_version == versions[tid]

    assert_outcome(results, (200, 200), check_state(state))


@pytest.mark.parametrize("operation", ["create-item", "create-category"])
def test_archive_precedes_creation(client, auth_headers, locked_requests, operation):
    owner, member, trip, oid, uid = make_two_user_trip(client, auth_headers)
    tid = trip["id"]
    url = f"/trips/{tid}"
    cid = create_category(client, owner, tid, "Спорядження")["id"]
    iid = create_item(client, owner, tid, cid, "Намет", quantity=2)["id"]
    version = finance_version(tid)

    def archive(api):
        return api.post(f"{url}/archive", headers=owner)

    def create(api):
        if operation == "create-item":
            return api.post("/items/", headers=member, json={
                "name": "Вода", "trip_id": tid, "category_id": cid, "quantity": 3,
            })
        return api.post(f"{url}/categories/", headers=member, json={"name": "Харчі"})

    results = locked_requests(archive, create, hold=(trips, "lock_trip"))

    def state():
        rejected = results[1].response
        assert rejected.status_code == 400, rejected.text
        assert "архівовано" in rejected.json()["detail"]
        with SessionLocal() as db:
            row = db.get(models.Trip, tid)
            assert row.is_archived and row.owner_id == oid and row.finance_version == version
            assert {p.id for p in row.participants} == {uid}
            assert [(c.id, c.name) for c in row.categories] == [(cid, "Спорядження")]
            assert [(i.id, i.category_id, i.quantity) for i in row.items] == [(iid, cid, 2)]
            assert db.query(models.Activity).filter_by(trip_id=tid, action="item_created").count() == 1
        assert client.get(url, headers=member).status_code == 200

    assert_outcome(results, (200, 400), check_state(state))


@pytest.mark.parametrize("operation", ["update-trip", "archive-trip"])
def test_owner_transfer_precedes_former_owner_mutation(client, auth_headers, locked_requests, operation):
    owner, member, trip, oid, uid = make_two_user_trip(client, auth_headers)
    tid = trip["id"]
    url = f"/trips/{tid}"
    version = finance_version(tid)

    def transfer(api):
        return api.patch(f"{url}/transfer-owner", headers=owner, json={"new_owner_id": uid})

    def mutate(api):
        if operation == "archive-trip":
            return api.post(f"{url}/archive", headers=owner)
        return api.patch(url, headers=owner, json={"title": "Нова назва", "start_date": "2030-01-01"})

    results = locked_requests(transfer, mutate)

    def state():
        with SessionLocal() as db:
            row = db.get(models.Trip, tid)
            assert row.owner_id == uid
            assert {p.id for p in row.participants} == {oid}
            assert row.title == trip["title"] and not row.is_archived and row.start_date is None
            assert row.finance_version == version + 1
        assert client.get(url, headers=owner).status_code == 200
        assert client.get(url, headers=member).status_code == 200

    assert_outcome(results, (200, 403), check_state(state))