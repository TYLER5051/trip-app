import pytest
from fastapi import HTTPException

import auth
import models
from database import SessionLocal
from deps import ensure_trip_access, get_current_user, lock_user
from finance import lock_trip
from tests.database.helpers import make_trip, make_user


@pytest.mark.parametrize("reload", ["populate_existing", "refresh"])
def test_reauthorization_rejects_stale_jwt_after_orm_reload(db_session, reload):
    user = make_user(db_session)
    trip = make_trip(db_session, user)
    version = user.token_version
    token = auth.create_access_token({"sub": str(user.id), "ver": version})
    current_user = get_current_user(token=token, db=db_session)
    assert current_user._authenticated_token_version == version
    ensure_trip_access(db_session, trip, current_user)

    with SessionLocal() as other_db:
        other_user = other_db.get(models.User, user.id)
        other_user.token_version = version + 1
        other_db.commit()

    assert current_user.token_version == version
    if reload == "populate_existing":
        lock_trip(db_session, trip)
        assert trip.owner is current_user
    else:
        db_session.refresh(current_user)

    assert current_user.token_version == version + 1
    assert current_user._authenticated_token_version == version
    with pytest.raises(HTTPException) as access_error:
        ensure_trip_access(db_session, trip, current_user)
    assert access_error.value.status_code == 401
    with pytest.raises(HTTPException) as lock_error:
        lock_user(db_session, current_user)
    assert lock_error.value.status_code == 401


def test_reauthorization_requires_authenticated_context(db_session):
    user = make_user(db_session)
    trip = make_trip(db_session, user)
    assert not hasattr(user, "_authenticated_token_version")

    with pytest.raises(HTTPException) as access_error:
        ensure_trip_access(db_session, trip, user)
    assert access_error.value.status_code == 401
    with pytest.raises(HTTPException) as lock_error:
        lock_user(db_session, user)
    assert lock_error.value.status_code == 401


def test_lock_user_can_lock_target_without_authenticated_context(db_session):
    target = make_user(db_session)
    assert not hasattr(target, "_authenticated_token_version")

    locked = lock_user(db_session, target, status_code=404, check_token_version=False)

    assert locked is target
    assert not hasattr(locked, "_authenticated_token_version")