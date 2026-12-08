import models
from database import SessionLocal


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