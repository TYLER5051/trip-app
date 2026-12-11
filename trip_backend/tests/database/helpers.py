"""Спільні хелпери для модельних тестів (пряма робота з ORM, без API)."""
import secrets
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

import models


def make_user(db, username=None):
    username = username or f"u_{secrets.token_hex(4)}"
    user = models.User(username=username, hashed_password="x")
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def make_trip(db, owner):
    trip = models.Trip(
        title="Поїздка",
        owner_id=owner.id,
        invite_token=secrets.token_urlsafe(16),
    )
    db.add(trip)
    db.commit()
    db.refresh(trip)
    return trip


def make_transaction(db, trip, type_, amount="10.00", from_user=None, to_user=None,
                     created_by=None, reversal_of=None, idem="auto"):
    """Створює транзакцію. Для bank_payout/repayment idem='auto' дає ключ."""
    if idem == "auto" and type_ in ("bank_payout", "repayment"):
        idem = uuid4()
    elif idem == "auto":
        idem = None
    created_by = created_by or to_user or from_user
    tx = models.FinancialTransaction(
        trip_id=trip.id,
        type=type_,
        amount=Decimal(amount),
        from_user_id=from_user.id if from_user else None,
        to_user_id=to_user.id if to_user else None,
        created_by_id=created_by.id,
        reversal_of_id=reversal_of.id if reversal_of else None,
        idempotency_key=idem,
    )
    db.add(tx)
    db.commit()
    db.refresh(tx)
    return tx


def assert_integrity(db, expected_constraint):
    """Комітить поточні зміни й очікує IntegrityError із конкретним обмеженням БД."""
    with pytest.raises(IntegrityError) as exc_info:
        db.commit()
    db.rollback()
    diag = exc_info.value.orig.diag
    assert diag is not None, "не отримано діагностику помилки PostgreSQL"
    assert diag.constraint_name == expected_constraint, (
        f"очікувалось обмеження {expected_constraint!r}, отримано {diag.constraint_name!r}: {diag.message_primary}"
    )


def assert_execute_fails(db, statement, expected_constraint):
    """Виконує SQL-стейтмент (Core) й очікує IntegrityError із конкретним обмеженням на виконанні."""
    with pytest.raises(IntegrityError) as exc_info:
        db.execute(statement)
    db.rollback()
    diag = exc_info.value.orig.diag
    assert diag is not None, "не отримано діагностику помилки PostgreSQL"
    assert diag.constraint_name == expected_constraint, (
        f"очікувалось обмеження {expected_constraint!r}, отримано {diag.constraint_name!r}: {diag.message_primary}"
    )

