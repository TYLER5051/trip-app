from sqlalchemy.orm import Session, selectinload
from sqlalchemy import or_, and_
from fastapi import HTTPException
from decimal import Decimal
import models, schemas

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

def has_other_active_participants(trip: models.Trip) -> bool:
    return any(u.id != trip.owner_id for u in trip.participants if not u.is_deleted)

def has_other_financial_history(
    db: Session,
    trip: models.Trip
) -> bool:
    has_contribution = (
        db.query(models.Contribution)
        .filter(
            models.Contribution.trip_id == trip.id,
            models.Contribution.user_id != trip.owner_id
        )
        .first()
        is not None
    )

    if has_contribution:
        return True

    has_expense = (
        db.query(models.Expense)
        .filter(
            models.Expense.trip_id == trip.id,
            models.Expense.paid_by_user_id != trip.owner_id,
            models.Expense.paid_from_pool.is_(False)
        )
        .first()
        is not None
    )

    if has_expense:
        return True

    has_share = (
        db.query(models.ExpenseShare)
        .join(
            models.Expense,
            models.Expense.id == models.ExpenseShare.expense_id
        )
        .filter(
            models.ExpenseShare.user_id != trip.owner_id,
            models.Expense.trip_id == trip.id
        )
        .first()
        is not None
    )

    if has_share:
        return True

    has_transaction = (
        db.query(models.FinancialTransaction)
        .filter(
            models.FinancialTransaction.trip_id == trip.id,
            or_(
                and_(
                models.FinancialTransaction.from_user_id != trip.owner_id,
                models.FinancialTransaction.from_user_id.is_not(None)
                ),
                and_(
                    models.FinancialTransaction.to_user_id != trip.owner_id,
                    models.FinancialTransaction.to_user_id.is_not(None)
                )
            )
        )
        .first()
        is not None
    )

    return has_contribution or has_expense or has_share or has_transaction

def _get_effective_transactions(
    transactions: list[models.FinancialTransaction]
) -> list[models.FinancialTransaction]:
    reversed_ids = {t.reversal_of_id for t in transactions if t.type == "reversal"}
    return [t for t in transactions if t.id not in reversed_ids and t.type in ("repayment", "bank_payout")]

def compute_balances(db: Session, trip: models.Trip) -> schemas.BudgetOverviewResponse:
    contributions = db.query(models.Contribution).filter(models.Contribution.trip_id == trip.id).all()
    expenses = (
        db.query(models.Expense)
        .options(selectinload(models.Expense.shares))
        .filter(models.Expense.trip_id == trip.id)
        .all()
    )
    transactions = (
        db.query(models.FinancialTransaction)
        .filter(models.FinancialTransaction.trip_id == trip.id)
        .all()
    )

    active_user_ids = {u.id for u in trip.participants if not u.is_deleted}

    if trip.owner_id is not None and not trip.owner.is_deleted:
        active_user_ids.add(trip.owner_id)

    financial_user_ids = active_user_ids.copy()
    if trip.owner_id is not None:
        financial_user_ids.add(trip.owner_id)

    for c in contributions:
        financial_user_ids.add(c.user_id)

    for e in expenses:
        if not e.paid_from_pool and e.paid_by_user_id is not None:
            financial_user_ids.add(e.paid_by_user_id)
        for s in e.shares:
            financial_user_ids.add(s.user_id)

    for t in transactions:
        if t.from_user_id is not None:
            financial_user_ids.add(t.from_user_id)

        if t.to_user_id is not None:
            financial_user_ids.add(t.to_user_id)

    financial_users = db.query(models.User).filter(models.User.id.in_(financial_user_ids)).order_by(models.User.id).all()
    effective_transactions = _get_effective_transactions(transactions)

    balances = {
        u.id: {
            "user": u,
            "contributed": Decimal("0"),
            "paid_by_self": Decimal("0"),
            "share_costs": Decimal("0"),
            "bank_payouts": Decimal("0"),
            "repayments_sent": Decimal("0"),
            "repayments_received": Decimal("0"),
            "is_former": u.id not in active_user_ids,
            "is_deleted": u.is_deleted
        }
        for u in financial_users
    }

    total_contributions = total_pool_expense = total_expenses = total_bank_payouts = Decimal("0")

    for c in contributions:
        total_contributions += c.amount
        balances[c.user_id]["contributed"] += c.amount

    for e in expenses:
        total_expenses += e.amount
        if e.paid_from_pool:
            total_pool_expense += e.amount
        elif e.paid_by_user_id is not None:
            balances[e.paid_by_user_id]["paid_by_self"] += e.amount

        for share in e.shares:
            balances[share.user_id]["share_costs"] += share.amount

    for t in effective_transactions:
        if t.type == "bank_payout":
            total_bank_payouts += t.amount
            balances[t.to_user_id]["bank_payouts"] += t.amount
        elif t.type == "repayment":
            balances[t.from_user_id]["repayments_sent"] += t.amount
            balances[t.to_user_id]["repayments_received"] += t.amount

    participants = [
        schemas.ParticipantBalance(
            user=d["user"],
            contributed=d["contributed"],
            paid_by_self=d["paid_by_self"],
            share_costs=d["share_costs"],
            bank_payouts=d["bank_payouts"],
            repayments_sent=d["repayments_sent"],
            repayments_received=d["repayments_received"],
            net=(
                d["contributed"]
                + d["paid_by_self"]
                - d["share_costs"]
                - d["bank_payouts"]
                + d["repayments_sent"]
                - d["repayments_received"]
            ),
            is_former=d["is_former"],
            is_deleted=d["is_deleted"]
        )
        for d in balances.values()
    ]

    return schemas.BudgetOverviewResponse(
        bank_balance=total_contributions - total_pool_expense - total_bank_payouts,
        total_contributions=total_contributions,
        total_expenses=total_expenses,
        total_bank_payouts=total_bank_payouts,
        participants=participants
    )