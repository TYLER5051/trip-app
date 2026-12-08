import pytest

import models
from database import SessionLocal
from routers import authentication, users
from tests.locks.lock_harness import assert_outcome, check_state, locked_requests


@pytest.mark.parametrize("password_first", [True, False], ids=["password-then-logout", "two-logouts"])
def test_logout_rechecks_token_after_waiting(client, auth_headers, locked_requests, password_first):
    headers = auth_headers("logout_race")
    with SessionLocal() as db:
        version = db.query(models.User.token_version).filter_by(username="logout_race").scalar()

    def logout(api):
        return api.post("/logout", headers=headers)

    def change_password(api):
        return api.patch("/users/me/password", headers=headers, json={
            "old_password": "password123", "new_password": "newpassword123",
        })

    first = change_password if password_first else logout
    module = users if password_first else authentication
    results = locked_requests(first, logout, hold=(module, "lock_user"))

    def state():
        with SessionLocal() as db:
            assert db.query(models.User.token_version).filter_by(username="logout_race").scalar() == version + 1
        assert client.get("/users/me", headers=headers).status_code == 401
        if password_first:
            token = results[0].response.json()["access_token"]
        else:
            login = client.post("/login", data={"username": "logout_race", "password": "password123"})
            assert login.status_code == 200, login.text
            token = login.json()["access_token"]
        assert client.get("/users/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200

    assert_outcome(results, (200, 401), check_state(state))


def test_concurrent_username_claim_rolls_back_losing_profile(client, auth_headers, locked_requests):
    first = auth_headers("username_claim_first")
    second = auth_headers("username_claim_second")
    claimed = "username_claim_target"
    before = client.patch("/users/me", headers=second, json={"avatar_color": "#112233"})
    assert before.status_code == 200, before.text

    def claim(api, headers, color):
        return api.patch("/users/me", headers=headers, json={
            "username": claimed, "current_password": "password123", "avatar_color": color,
        })

    results = locked_requests(
        lambda api: claim(api, first, "#445566"),
        lambda api: claim(api, second, "#778899"),
        hold=(SessionLocal.class_, "flush"),
    )

    def state():
        assert results[0].response.json()["username"] == claimed
        assert results[1].response.json()["detail"] == "Користувач із таким ім'ям вже існує"
        with SessionLocal() as db:
            rows = db.query(models.User.username, models.User.avatar_color).all()
            assert set(rows) == {(claimed, "#445566"), ("username_claim_second", "#112233")}

    assert_outcome(results, (200, 400), check_state(state))