"""Модельні тести нових полів User (is_deleted, deleted_at, nullable credentials)."""
from datetime import datetime, timezone
from sqlalchemy import text
import models


def test_user_defaults_via_orm(db_session):
    user = models.User(username="soft_default_orm", hashed_password="x")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    assert user.is_deleted is False
    assert user.deleted_at is None
    assert user.token_version == 1
    assert user.avatar_color is None
    assert user.hashed_password == "x"


def test_user_is_deleted_server_default_via_sql(db_session):
    row = db_session.execute(
        text(
            "INSERT INTO users (username, hashed_password, token_version) "
            "VALUES ('soft_default_sql', 'x', 1) RETURNING is_deleted, deleted_at"
        )
    ).one()
    assert row.is_deleted is False
    assert row.deleted_at is None


def test_user_soft_delete_fields_persist(db_session):
    user = models.User(username="soft_deleted_user", hashed_password="x")
    db_session.add(user)
    db_session.commit()

    user.hashed_password = None
    user.avatar_color = None
    user.is_deleted = True
    user.deleted_at = datetime.now(timezone.utc)
    db_session.commit()

    db_session.expire_all()
    reloaded = db_session.get(models.User, user.id)
    assert reloaded.is_deleted is True
    assert reloaded.deleted_at is not None
    assert reloaded.hashed_password is None
    assert reloaded.avatar_color is None
