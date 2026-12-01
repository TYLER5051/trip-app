from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.exc import IntegrityError
from sqlalchemy import func, or_, and_
from database import get_db
from deps import get_current_user, lock_user
from rate_limit import limiter
from datetime import datetime, timezone
from finance import lock_trip, bump_finance_version, compute_balances
import auth, models, schemas
import secrets

router = APIRouter(prefix="/users")

def _anonymize_user(user: models.User) -> None:
    user.username = F"deleted_{str(user.id)}_{secrets.token_urlsafe(8)}"
    user.hashed_password = None
    user.avatar_color = None
    user.is_deleted = True
    user.deleted_at = datetime.now(timezone.utc)
    user.token_version += 1

def _has_other_active_participants(trip: models.Trip) -> bool:
    return any(u.id != trip.owner_id for u in trip.participants if not u.is_deleted)

def _has_other_financial_history(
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

def _get_affected_trip_ids(
    db: Session,
    user_id: int
) -> list[int]:
    trips = db.query(models.Trip.id).filter(models.Trip.owner_id == user_id).all()
    trip_ids = {t.id for t in trips}

    trip_users = db.query(models.trip_users.c.trip_id).filter(models.trip_users.c.user_id == user_id).all()
    trip_ids.update({t.trip_id for t in trip_users})

    contributions = db.query(models.Contribution.trip_id).filter(models.Contribution.user_id == user_id).all()
    trip_ids.update({t.trip_id for t in contributions})

    expenses = db.query(models.Expense.trip_id).filter(models.Expense.paid_from_pool.is_(False), models.Expense.paid_by_user_id == user_id).all()
    trip_ids.update({t.trip_id for t in expenses})

    shares = db.query(models.Expense.trip_id).join(models.ExpenseShare, models.ExpenseShare.expense_id == models.Expense.id).filter(models.ExpenseShare.user_id == user_id).all()
    trip_ids.update({t.trip_id for t in shares})

    transactions = db.query(models.FinancialTransaction.trip_id).filter(or_(
        models.FinancialTransaction.to_user_id == user_id,
        models.FinancialTransaction.from_user_id == user_id
    )).all()
    trip_ids.update({t.trip_id for t in transactions})

    return sorted(trip_ids)

@router.get("/me", response_model=schemas.UserMeResponse)
@limiter.limit("10/minute")
def get_user(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    owned_trips_count = (
        db.query(func.count(models.Trip.id))
        .filter(models.Trip.owner_id == current_user.id)
        .scalar()
    )
    participating_trips_count = (
        db.query(func.count(models.trip_users.c.trip_id))
        .filter(models.trip_users.c.user_id == current_user.id)
        .scalar()
    )
    assigned_items_count = (
        db.query(func.count(models.item_assignments.c.item_id))
        .filter(models.item_assignments.c.user_id == current_user.id)
        .scalar()
    )

    packing_row = (
        db.query(
            func.count(func.distinct(models.Item.id)).label("total_items"),
            func.count(func.distinct(models.item_assignments.c.item_id)).label("packed_items"),
        )
        .outerjoin(models.item_assignments, models.item_assignments.c.item_id == models.Item.id)
        .filter(
            models.Item.trip.has(
                (models.Trip.owner_id == current_user.id)
                | models.Trip.participants.any(models.User.id == current_user.id)
            )
        )
        .one()
    )

    return {
        "id": current_user.id,
        "username": current_user.username,
        "avatar_color": current_user.avatar_color,
        "owned_trips_count": owned_trips_count or 0,
        "participating_trips_count": participating_trips_count or 0,
        "assigned_items_count": assigned_items_count or 0,
        "total_items_count": packing_row.total_items or 0,
        "packed_items_count": packing_row.packed_items or 0
    }

@router.get("/me/assigned-items", response_model=schemas.AssignedItemsListResponse)
@limiter.limit("10/minute")
def get_assigned_items(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user)
):
    items = (
        db.query(models.Item)
        .options(
            selectinload(models.Item.trip),
            selectinload(models.Item.category),
            selectinload(models.Item.assignments).selectinload(models.ItemAssignment.user),
        )
        .join(models.item_assignments, models.Item.id == models.item_assignments.c.item_id)
        .filter(models.item_assignments.c.user_id == current_user.id)
        .order_by(models.Item.trip_id, models.Item.id)
        .all()
    )

    return {"items": items, "total": len(items)}

@router.get("/me/account-status", response_model=schemas.AccountStatusResponse)
@limiter.limit("10/minute")
def get_account_stats(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user)
):
    affected_trip_ids = _get_affected_trip_ids(db, current_user.id)
    trips_requiring_transfer, trips_to_delete, trips_to_archive, unsettled_balances = [], [], [], []
    trips = (
        db.query(models.Trip)
        .options(
            selectinload(models.Trip.owner),
            selectinload(models.Trip.participants)
        )
        .filter(models.Trip.id.in_(affected_trip_ids))
        .order_by(models.Trip.id)
        .all()
    )

    for trip in trips:
        if current_user.id == trip.owner_id:
            if _has_other_active_participants(trip):
                trips_requiring_transfer.append(schemas.AccountStatusTrip(
                    title=trip.title,
                    trip_id=trip.id
                ))
            elif _has_other_financial_history(db, trip):
                trips_to_archive.append(schemas.AccountStatusTrip(
                    title=trip.title,
                    trip_id=trip.id
                ))
            else:
                trips_to_delete.append(schemas.AccountStatusTrip(
                    title=trip.title,
                    trip_id=trip.id
                ))

        overview = compute_balances(db, trip)
        for participant in overview.participants:
            if participant.user.id == current_user.id and participant.net != 0:
                unsettled_balances.append(schemas.AccountStatusBalance(
                    title=trip.title,
                    trip_id=trip.id,
                    net=participant.net
                ))
                break

    return schemas.AccountStatusResponse(
        can_delete=not trips_requiring_transfer,
        trips_requiring_transfer=trips_requiring_transfer,
        trips_to_delete=trips_to_delete,
        trips_to_archive=trips_to_archive,
        unsettled_balances=unsettled_balances
    )

@router.patch("/me")
@limiter.limit("10/minute")
def change_profile(
    request: Request,
    update_user: schemas.UserUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user)
):
    user = lock_user(db, current_user)
    if update_user.username is not None and update_user.username != user.username:
        if not update_user.current_password:
            raise HTTPException(status_code=400, detail="Введіть поточний пароль")
        if not user.hashed_password or not auth.verify_password(update_user.current_password, user.hashed_password):
            raise HTTPException(status_code=400, detail="Невірний поточний пароль")
        user.username = update_user.username
    if update_user.avatar_color is not None:
        user.avatar_color = update_user.avatar_color

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Користувач із таким ім'ям вже існує")

    access_token = auth.create_access_token(
        data={"sub": str(user.id), "ver": user.token_version, "username": user.username}
    )
    return {"username": user.username, "avatar_color": user.avatar_color, "access_token": access_token, "token_type": "bearer"}

@router.patch("/me/password")
@limiter.limit("10/minute")
def change_password(
    request: Request,
    pwd_request: schemas.PasswordChangeRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user)
):
    current_user = lock_user(db, current_user)
    if not current_user.hashed_password or not auth.verify_password(pwd_request.old_password, current_user.hashed_password):
        raise HTTPException(status_code=400, detail="Неправильний пароль")

    current_user.hashed_password = auth.get_password_hash(pwd_request.new_password)
    current_user.token_version += 1

    db.commit()

    access_token = auth.create_access_token(
            data={"sub": str(current_user.id), "ver": current_user.token_version, "username": current_user.username}
        )
    return {"username": current_user.username, "access_token": access_token, "token_type": "bearer"}

@router.delete("/me")
@limiter.limit("10/minute")
def delete_account(
    request: Request,
    delete_request: schemas.DeleteAccountRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user)
):
    current_user = lock_user(db, current_user)

    if not current_user.hashed_password or not auth.verify_password(delete_request.current_password, current_user.hashed_password):
        raise HTTPException(status_code=400, detail="Неправильний пароль")

    trip_ids = _get_affected_trip_ids(db, current_user.id)

    trips = (
        db.query(models.Trip)
        .filter(models.Trip.id.in_(trip_ids))
        .order_by(models.Trip.id)
        .all()
    )

    for trip in trips:
        lock_trip(db, trip)

    affected_trips = trips
    owned_trips = [t for t in affected_trips if t.owner_id == current_user.id]

    for t in owned_trips:
        if _has_other_active_participants(t):
            raise HTTPException(status_code=409, detail="Спочатку передайте права організатора")
    try:
        for t in affected_trips:
            if t.owner_id == current_user.id:
                if _has_other_financial_history(db, t):
                    t.is_archived = True
                    bump_finance_version(t)
                else:
                    db.delete(t)
            else:
                bump_finance_version(t)

        db.query(models.ItemAssignment).filter(
            models.ItemAssignment.user_id == current_user.id
        ).delete(synchronize_session=False)

        query = models.trip_users.delete().where(models.trip_users.c.user_id == current_user.id)
        db.execute(query)

        _anonymize_user(current_user)

        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Дані змінилися, спробуйте ще раз")

    return {"message": "Акаунт успішно видалено"}