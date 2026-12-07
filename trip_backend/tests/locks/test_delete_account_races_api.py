import pytest

import auth
import models
from database import SessionLocal
from routers import participants, trips, users
from tests.budget.helpers import create_trip, delete_account, finance_version, trip_detail
from tests.locks.lock_harness import assert_outcome, check_state, locked_requests


def identity(client, headers):
    response = client.get("/users/me", headers=headers)
    assert response.status_code == 200, response.text
    uid = response.json()["id"]
    with SessionLocal() as db:
        return uid, db.get(models.User, uid).token_version


def assert_deleted(client, headers, uid, version):
    assert client.get("/users/me", headers=headers).status_code == 401
    with SessionLocal() as db:
        user = db.get(models.User, uid)
        assert user.is_deleted and user.deleted_at is not None
        assert user.hashed_password is None and user.avatar_color is None
        assert user.token_version == version + 1
        assert not user.participating_trips and not user.owned_trips


@pytest.mark.parametrize("join_first", [True, False], ids=["join-first", "delete-first"])
def test_delete_account_vs_join(client, auth_headers, locked_requests, join_first):
    org, member = auth_headers("join_org"), auth_headers("join_member")
    tid = create_trip(client, org)["id"]
    invite = client.get(f"/trips/{tid}/invite", headers=org)
    assert invite.status_code == 200, invite.text
    token = invite.json()["invite_token"]
    uid, version = identity(client, member)
    finance_before = finance_version(tid)

    def join(api):
        return api.post(f"/trips/invite/{token}", headers=member)

    def delete(api):
        return delete_account(api, member)

    if join_first:
        results = locked_requests(join, delete, hold=(participants, "lock_user"))
    else:
        results = locked_requests(delete, join, hold=(users, "lock_user"))

    def final_state():
        assert_deleted(client, member, uid, version)
        assert trip_detail(client, tid, org)["participants"] == []
        assert finance_version(tid) == finance_before + join_first
        with SessionLocal() as db:
            count = db.query(models.Activity).filter_by(trip_id=tid, user_id=uid, action="participant_joined").count()
        assert count == int(join_first)
        assert join(client).status_code == 401

    assert_outcome(results, (200, 200 if join_first else 401), check_state(final_state))


@pytest.mark.parametrize("password_first", [True, False], ids=["password-first", "delete-first"])
def test_delete_account_vs_password(client, auth_headers, locked_requests, password_first):
    headers = auth_headers("password_user")
    uid, version = identity(client, headers)
    new_password = "newpassword456"

    def change(api):
        return api.patch("/users/me/password", headers=headers, json={
            "old_password": "password123", "new_password": new_password,
        })

    def delete(api):
        return delete_account(api, headers)

    first, second = (change, delete) if password_first else (delete, change)
    results = locked_requests(first, second, hold=(users, "lock_user"))

    def final_state():
        assert client.get("/users/me", headers=headers).status_code == 401
        if password_first:
            with SessionLocal() as db:
                user = db.get(models.User, uid)
                assert not user.is_deleted and user.deleted_at is None
                assert user.token_version == version + 1
                assert auth.verify_password(new_password, user.hashed_password)
                assert not auth.verify_password("password123", user.hashed_password)
            if results[0].status == 200:
                token = results[0].response.json()["access_token"]
                assert client.get("/users/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200
        else:
            assert_deleted(client, headers, uid, version)

    assert_outcome(results, (200, 401), check_state(final_state))


def test_two_concurrent_deletes(client, auth_headers, locked_requests):
    headers = auth_headers("duplicate_delete")
    uid, version = identity(client, headers)

    def delete(api):
        return delete_account(api, headers)

    results = locked_requests(delete, delete, hold=(users, "lock_user"))
    assert_outcome(results, (200, 401), check_state(lambda: assert_deleted(client, headers, uid, version)))


@pytest.mark.parametrize("trip_first", [True, False], ids=["trip-first", "account-first"])
def test_delete_account_vs_owned_trip(client, auth_headers, locked_requests, trip_first):
    headers = auth_headers("trip_owner")
    uid, version = identity(client, headers)
    tid = create_trip(client, headers)["id"]
    url = f"/trips/{tid}"

    def delete_trip(api):
        return api.delete(url, headers=headers)

    def delete_user(api):
        return delete_account(api, headers)

    if trip_first:
        results = locked_requests(delete_trip, delete_user, hold=(trips, "lock_trip"))
    else:
        results = locked_requests(delete_user, delete_trip, hold=(users, "lock_trip"))

    def final_state():
        with SessionLocal() as db:
            assert db.get(models.Trip, tid) is None
            assert db.query(models.Activity).filter_by(trip_id=tid).count() == 0
        assert_deleted(client, headers, uid, version)

    assert_outcome(results, (200, 200 if trip_first else 404), check_state(final_state))