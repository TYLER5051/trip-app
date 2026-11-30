from sqlalchemy.orm import Session, selectinload
from sqlalchemy import or_
from fastapi import HTTPException
import models

def bump_finance_version(trip: models.Trip) -> None:
    trip.finance_version += 1

def lock_trip(db: Session, trip: models.Trip) -> None:
    row = (
        db.query(models.Trip)
        .options(
            selectinload(models.Trip.participants),
            selectinload(models.Trip.owner),
        )
        .filter(models.Trip.id == trip.id)
        .populate_existing()
        .with_for_update()
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Поїздку не знайдено")

def has_financial_history(
    db: Session,
    trip_id: int,
    user_id: int
) -> bool:
    has_contribution = (
        db.query(models.Contribution)
        .filter(
            models.Contribution.trip_id == trip_id,
            models.Contribution.user_id == user_id
        )
        .first()
        is not None
    )

    has_expense = (
        db.query(models.Expense)
        .filter(
            models.Expense.trip_id == trip_id,
            models.Expense.paid_by_user_id == user_id
        )
        .first()
        is not None
    )

    has_share = (
        db.query(models.ExpenseShare)
        .join(
            models.Expense,
            models.Expense.id == models.ExpenseShare.expense_id
        )
        .filter(
            models.ExpenseShare.user_id == user_id,
            models.Expense.trip_id == trip_id
        )
        .first()
        is not None
    )

    has_transaction = (
        db.query(models.FinancialTransaction)
        .filter(
            models.FinancialTransaction.trip_id == trip_id,
            or_(
                models.FinancialTransaction.from_user_id == user_id,
                models.FinancialTransaction.to_user_id == user_id
            )
        )
        .first()
        is not None
    )

    return has_contribution or has_expense or has_share or has_transaction