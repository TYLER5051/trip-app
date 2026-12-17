"""
Тести авторизації: реєстрація + різні сценарії логіна.
Розрізняємо:
  - юзера немає АБО пароль невірний -> 401 (щоб не розкривати, чи існує акаунт)
  - все вірно                       -> 200 + access_token
"""
from datetime import datetime, timedelta, timezone
import logging
from unittest.mock import patch

import jwt
import pytest
from sqlalchemy import event, select

import auth
import models
from routers.authentication import PASSWORD_FOR_TIMING


@pytest.fixture
def hash_verify_spy():
    hasher = auth.password_hash.current_hasher
    with patch.object(hasher, "verify", wraps=hasher.verify) as verify:
        yield verify


@pytest.mark.parametrize("password", ["12345678", "a" * 73, "ї" * 128], ids=["min-length", "73-ascii-bytes", "128-unicode-characters"])
def test_register_and_login_success(client, db_session, password, hash_verify_spy):
    r = client.post("/register", json={"username": "test_user", "password": password})
    assert r.status_code == 200, r.text
    stored_hash = db_session.scalars(
        select(models.User.hashed_password).where(models.User.id == r.json()["id"])
    ).one()
    assert stored_hash.startswith("$argon2id$")

    r = client.post("/login", data={"username": "test_user", "password": password})
    assert r.status_code == 200
    data = r.json()
    assert "access_token" in data
    assert data["token_type"] == "bearer"
    hash_verify_spy.assert_called_once_with(password, stored_hash)


@pytest.mark.parametrize(
    ("password", "wrong_password"),
    [("password123", "nespravnyi-parol"), ("a" * 72 + "x", "a" * 72 + "y")],
    ids=["wrong-password", "differs-after-byte-72"],
)
def test_login_wrong_password(client, db_session, password, wrong_password, hash_verify_spy):
    r = client.post("/register", json={"username": "test_user", "password": password})
    assert r.status_code == 200, r.text
    stored_hash = db_session.scalars(
        select(models.User.hashed_password).where(models.User.id == r.json()["id"])
    ).one()

    r = client.post("/login", data={"username": "test_user", "password": wrong_password})
    assert r.status_code == 401
    assert r.json() == {"detail": "Неправильний логін або пароль"}
    hash_verify_spy.assert_called_once_with(wrong_password, stored_hash)


def test_login_unknown_user(client, hash_verify_spy):
    assert PASSWORD_FOR_TIMING.startswith("$argon2id$")
    r = client.post("/login", data={"username": "nobody", "password": "password123"})
    assert r.status_code == 401
    assert r.json() == {"detail": "Неправильний логін або пароль"}
    hash_verify_spy.assert_called_once_with("password123", PASSWORD_FOR_TIMING)


def test_login_rejects_129_character_password_before_sql_or_verification(client, db_session):
    engine = db_session.get_bind()
    statements = []

    def record_sql(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record_sql)
    try:
        with patch.object(auth, "verify_password", wraps=auth.verify_password) as verify:
            r = client.post("/login", data={"username": "test_user", "password": "ї" * 128 + " "})
            verify.assert_not_called()
    finally:
        event.remove(engine, "before_cursor_execute", record_sql)

    assert r.status_code == 422
    assert statements == []


@pytest.mark.parametrize(
    ("stored_hash", "error_name"),
    [
        ("unrecognized-hash-marker", "UnknownHashError"),
        ("$argon2id$v=19$m=65536,t=3,p=4$invalid!salt$invalid!digest", "HashVerificationError"),
    ],
    ids=["unknown-format", "corrupt-argon2id"],
)
def test_login_with_invalid_hash_logs_only_error_type(client, db_session, caplog, stored_hash, error_name):
    password = "password-log-marker"
    db_session.add(models.User(username="invalid_hash_user", hashed_password=stored_hash))
    db_session.commit()

    with caplog.at_level(logging.WARNING, logger="trip_api.auth"):
        r = client.post("/login", data={"username": "invalid_hash_user", "password": password})

    assert r.status_code == 401
    assert r.json() == {"detail": "Неправильний логін або пароль"}
    records = [record for record in caplog.records if record.name == "trip_api.auth"]
    assert [(record.levelno, record.getMessage(), record.exc_info) for record in records] == [
        (logging.WARNING, f"Password hash verification failed: {error_name}", None)
    ]
    assert password not in caplog.text
    assert stored_hash not in caplog.text


def _token_headers(token):
    return {"Authorization": f"Bearer {token}"}


def _get_me(client, headers):
    r = client.get("/users/me", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _assert_token_rejected(client, token):
    r = client.get("/users/me", headers=_token_headers(token))
    assert r.status_code == 401, r.text
    assert r.headers["WWW-Authenticate"] == "Bearer"
    assert r.json() == {"detail": "Не вдалося підтвердити авторизацію"}


def test_token_claims_carry_user_id_and_version(client, auth_headers):
    headers = auth_headers("traveller")
    me = _get_me(client, headers)

    token = headers["Authorization"].split(" ")[1]
    payload = jwt.decode(token, auth.SECRET_KEY, algorithms=[auth.ALGORITHM])
    assert payload["sub"] == str(me["id"])
    assert type(payload["ver"]) is int and payload["ver"] == 1
    assert type(payload["exp"]) is int


@pytest.mark.parametrize("claim", ["exp", "sub", "ver"])
def test_token_missing_required_claim_rejected(client, auth_headers, claim):
    me = _get_me(client, auth_headers("traveller"))
    claims = {"sub": str(me["id"]), "ver": 1, "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}
    del claims[claim]
    token = jwt.encode(claims, auth.SECRET_KEY, algorithm=auth.ALGORITHM)
    _assert_token_rejected(client, token)


@pytest.mark.parametrize("claim", ["ver", "exp"])
@pytest.mark.parametrize("claim_type", [bool, float, str], ids=["bool", "float", "str"])
def test_token_with_invalid_claim_type_rejected(client, auth_headers, monkeypatch, claim, claim_type):
    me = _get_me(client, auth_headers("traveller"))
    expires_at = int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp())
    claims = {"sub": str(me["id"]), "ver": 1, "exp": expires_at}
    claims[claim] = claim_type(claims[claim])
    if claim == "exp" and claim_type is bool:
        class EpochClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromtimestamp(0, tz)

        monkeypatch.setattr(jwt.api_jwt, "datetime", EpochClock)

    token = jwt.encode(claims, auth.SECRET_KEY, algorithm=auth.ALGORITHM)
    _assert_token_rejected(client, token)


@pytest.mark.parametrize("sub_type", ["username", "integer"], ids=["legacy-username", "integer-user-id"])
def test_token_with_invalid_sub_rejected(client, auth_headers, sub_type):
    me = _get_me(client, auth_headers("traveller"))
    sub = me["username"] if sub_type == "username" else me["id"]
    token = auth.create_access_token(data={"sub": sub, "ver": 1})
    _assert_token_rejected(client, token)


def test_expired_access_token_rejected(client, auth_headers):
    me = _get_me(client, auth_headers("traveller"))
    claims = {"sub": str(me["id"]), "ver": 1, "exp": datetime.now(timezone.utc) - timedelta(minutes=1)}
    token = jwt.encode(claims, auth.SECRET_KEY, algorithm=auth.ALGORITHM)
    _assert_token_rejected(client, token)


def test_access_token_with_invalid_signature_rejected(client, auth_headers):
    headers = auth_headers("traveller")
    token = headers["Authorization"].split(" ")[1]
    message, signature = token.rsplit(".", 1)
    first_char = "A" if signature[0] != "A" else "B"
    _assert_token_rejected(client, f"{message}.{first_char}{signature[1:]}")


def test_token_with_stale_version_rejected(client, auth_headers):
    # Правильний id, але застаріла версія токена -> сесія невалідна.
    headers = auth_headers("traveller")
    me = _get_me(client, headers)

    stale = auth.create_access_token(data={"sub": str(me["id"]), "ver": 999})
    _assert_token_rejected(client, stale)
