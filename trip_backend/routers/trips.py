from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_, case
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.exc import IntegrityError
from datetime import datetime, timezone, timedelta
from database import get_db
from deps import get_current_user, get_accessible_trip, get_owned_trip, user_is_member, ensure_active_trip, lock_user, ensure_trip_access, _ITEM_LOAD_OPTIONS
from rate_limit import limiter
from typing import List, Optional
from activity_log import log_activity
from finance import bump_finance_version, lock_trip, has_other_financial_history, has_other_active_participants
import models, schemas
import secrets

router = APIRouter(prefix="/trips")

def _stats_for_trip(db: Session, trip_id: int):
    """Підраховує total_items/packed_items кількома простими запитами
    total = сума quantity (одиниць), packed = кількість взятих одиниць (записів item_assignments)."""
    total_items = (
        db.query(func.sum(models.Item.quantity))
        .filter(models.Item.trip_id == trip_id)
        .scalar() or 0
    )
    packed_items = (
        db.query(func.coalesce(func.sum(models.item_assignments.c.quantity), 0))
        .select_from(models.Item)
        .join(models.item_assignments, models.item_assignments.c.item_id == models.Item.id)
        .filter(models.Item.trip_id == trip_id)
        .scalar()
    )
    return total_items, packed_items or 0

@router.post("/", response_model=schemas.TripDetailResponse)
@limiter.limit("30/minute")
def create_trip(
    request: Request,
    trip: schemas.TripCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user)
):
    current_user = lock_user(db, current_user)

    db_trip = models.Trip(
        title=trip.title,
        owner_id=current_user.id,
        invite_token=secrets.token_urlsafe(32),
        invite_expires_at=datetime.now(timezone.utc) + timedelta(days=30),
        start_date=trip.start_date,
        end_date=trip.end_date,
    )

    db.add(db_trip)
    db.flush()
    log_activity(db, db_trip.id, current_user.id, "trip_created", {"title": db_trip.title})

    created = (
        db.query(models.Trip)
        .options(
            selectinload(models.Trip.owner),
            selectinload(models.Trip.participants),
        )
        .filter(models.Trip.id == db_trip.id)
        .first()
    )
    created.total_items, created.packed_items = _stats_for_trip(db, db_trip.id)

    response = schemas.TripDetailResponse.model_validate(created)
    db.commit()

    return response

@router.get("/", response_model=schemas.TripListResponse)
@limiter.limit("100/minute")
def get_trips(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
    q: Optional[schemas.SafeText] = Query(default=None, max_length=100),
    role: Optional[str] = Query(default=None, pattern="^(owned|joined|archived)$"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0)
):
    query_text = q.strip() if q else ""
    base = db.query(models.Trip).filter(
        or_(
            models.Trip.owner_id == current_user.id,
            models.Trip.participants.any(models.User.id == current_user.id),
        )
    )

    if role == "owned":
        base = base.filter(
            models.Trip.owner_id == current_user.id,
            models.Trip.is_archived.is_(False),
        )
    elif role == "joined":
        base = base.filter(
            models.Trip.owner_id != current_user.id,
            models.Trip.participants.any(models.User.id == current_user.id),
            models.Trip.is_archived.is_(False),
        )
    elif role == "archived":
        base = base.filter(models.Trip.is_archived.is_(True))
    else:
        base = base.filter(models.Trip.is_archived.is_(False))

    if query_text:
        escaped = query_text.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
        base = base.filter(models.Trip.title.ilike(f"%{escaped}%", escape="\\"))

    total = base.count()

    trips = (
        base.options(
            selectinload(models.Trip.owner),
        )
        .order_by(
            case((models.Trip.owner_id == current_user.id, 0), else_=1),
            models.Trip.id,
        )
        .offset(offset)
        .limit(limit)
        .all()
    )

    trip_ids = [t.id for t in trips]

    total_rows = (
        db.query(
            models.Item.trip_id,
            func.coalesce(func.sum(models.Item.quantity), 0).label("total_items"),
        )
        .filter(models.Item.trip_id.in_(trip_ids))
        .group_by(models.Item.trip_id)
        .all()
    )

    packed_rows = (
        db.query(
            models.Item.trip_id,
            func.coalesce(func.sum(models.item_assignments.c.quantity), 0).label("packed_items"),
        )
        .join(models.item_assignments, models.item_assignments.c.item_id == models.Item.id)
        .filter(models.Item.trip_id.in_(trip_ids))
        .group_by(models.Item.trip_id)
        .all()
    )
    participant_rows = (
        db.query(
            models.trip_users.c.trip_id,
            func.count(models.trip_users.c.user_id),
        )
        .filter(models.trip_users.c.trip_id.in_(trip_ids))
        .group_by(models.trip_users.c.trip_id)
        .all()
    )

    total_map = {trip_id: total for trip_id, total in total_rows}
    packed_map = {trip_id: packed for trip_id, packed in packed_rows}
    participant_counts = {trip_id: count for trip_id, count in participant_rows}

    for trip in trips:
        trip.total_items = total_map.get(trip.id, 0)
        trip.packed_items = packed_map.get(trip.id, 0)
        trip.participants_count = participant_counts.get(trip.id, 0)

    return {"items": trips, "total": total, "limit": limit, "offset": offset}

@router.get("/{trip_id}", response_model=schemas.TripDetailResponse)
@limiter.limit("100/minute")
def get_trip(
    request: Request,
    trip_id: int,
    db: Session = Depends(get_db),
    trip: models.Trip = Depends(get_accessible_trip),
):
    trip.total_items, trip.packed_items = _stats_for_trip(db, trip_id)
    return trip

@router.post("/{trip_id}/categories/", response_model=schemas.CategoryResponse)
@limiter.limit("30/minute")
def create_category_for_trip(
    request: Request,
    trip_id: int,
    category: schemas.CategoryCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
    trip: models.Trip = Depends(get_accessible_trip)
):
    lock_trip(db, trip)
    ensure_trip_access(db, trip, current_user)
    ensure_active_trip(trip)
    existing_cat = db.query(models.Category).filter(
        models.Category.name == category.name,
        models.Category.trip_id == trip_id
    ).first()
    if existing_cat:
        raise HTTPException(status_code=400, detail="Така категорія вже існує в цій поїздці")

    new_cat = models.Category(name=category.name, trip_id=trip_id, created_by_id=current_user.id)
    db.add(new_cat)
    try:
        db.flush()
        response = schemas.CategoryResponse.model_validate(new_cat)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Така категорія вже існує в цій поїздці")

    return response

@router.patch("/{trip_id}", response_model=schemas.TripDetailResponse)
@limiter.limit("30/minute")
def update_trip(
    request: Request,
    trip_id: int,
    trip_update: schemas.TripUpdate,
    db: Session = Depends(get_db),
    trip: models.Trip = Depends(get_owned_trip),
    current_user: models.User = Depends(get_current_user)
):
    lock_trip(db, trip)
    ensure_trip_access(db, trip, current_user)

    if trip.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Тільки організатор може редагувати поїздку")

    ensure_active_trip(trip)
    new_start = trip_update.start_date if "start_date" in trip_update.model_fields_set else trip.start_date
    new_end = trip_update.end_date if "end_date" in trip_update.model_fields_set else trip.end_date
    if new_start is not None and new_end is not None and new_start > new_end:
        raise HTTPException(status_code=422, detail="Дата початку не може бути пізнішою за дату завершення")

    if trip_update.title is not None:
        trip.title = trip_update.title

    if "start_date" in trip_update.model_fields_set:
        trip.start_date = trip_update.start_date

    if "end_date" in trip_update.model_fields_set:
        trip.end_date = trip_update.end_date

    db.flush()

    trip.total_items, trip.packed_items = _stats_for_trip(db, trip_id)
    response = schemas.TripDetailResponse.model_validate(trip)

    db.commit()
    return response

@router.post("/{trip_id}/copy-items", response_model=schemas.CopyItemResponse)
@limiter.limit("30/minute")
def copy_trip(
    request: Request,
    trip_id: int,
    copy_request: schemas.CopyItemRequest,
    trip: models.Trip = Depends(get_accessible_trip),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user)
):
    if copy_request.source_trip_id == trip_id:
        raise HTTPException(status_code=400, detail="Не можна копіювати речі з цієї ж поїздки")

    source_trip = get_accessible_trip(copy_request.source_trip_id, db, current_user)

    trips = sorted([trip, source_trip], key=lambda x: x.id)
    for t in trips:
        lock_trip(db, t)

    ensure_trip_access(db, trip, current_user)
    ensure_trip_access(db, source_trip, current_user)

    ensure_active_trip(trip)

    source_trip = (
        db.query(models.Trip)
        .options(
            selectinload(models.Trip.items).selectinload(models.Item.category),
            selectinload(models.Trip.categories)
        )
        .filter(models.Trip.id == copy_request.source_trip_id)
        .populate_existing()
        .first()
    )

    db.refresh(trip, attribute_names=["items", "categories"])

    current_categories = {cat.name: cat.id for cat in trip.categories}
    current_items = set(item.name for item in trip.items)

    for cat in source_trip.categories:
        if cat.name not in current_categories:
            new_category = models.Category(name=cat.name, trip_id=trip.id, created_by_id=current_user.id)
            db.add(new_category)
            db.flush()
            current_categories[new_category.name] = new_category.id

    copied, skipped = 0, 0
    for item in source_trip.items:
        if item.name not in current_items:
            category_id = current_categories.get(item.category.name) if item.category else None
            new_item = models.Item(
                name=item.name,
                quantity=item.quantity,
                note=item.note,
                is_critical=item.is_critical,
                trip_id=trip.id,
                category_id=category_id,
                created_by_id=current_user.id
            )

            db.add(new_item)
            current_items.add(item.name)
            copied += 1
        else:
            skipped += 1

    db.commit()

    return {"copied_items": copied, "skipped_items": skipped, "message": "Копіювання пройшло успішно"}

@router.get("/{trip_id}/categories/", response_model=List[schemas.CategoryResponse])
@limiter.limit("100/minute")
def get_categories_for_trip(
    request: Request,
    trip_id: int,
    db: Session = Depends(get_db),
    trip: models.Trip = Depends(get_accessible_trip)
):
    return db.query(models.Category).options(selectinload(models.Category.created_by)).filter(models.Category.trip_id == trip.id).all()

@router.get("/{trip_id}/items/", response_model=schemas.ItemListResponse)
@limiter.limit("100/minute")
def get_trip_items(
    request: Request,
    trip_id: int,
    db: Session = Depends(get_db),
    trip: models.Trip = Depends(get_accessible_trip),
    q: Optional[schemas.SafeText] = Query(default=None, max_length=100),
    category_id: Optional[int] = Query(default=None),
    assignee_id: Optional[int] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    query_text = q.strip() if q else ""
    base = db.query(models.Item).filter(models.Item.trip_id == trip_id)

    if query_text:
        escaped = query_text.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
        base = base.filter(models.Item.name.ilike(f"%{escaped}%", escape="\\"))

    if category_id is not None:
        base = base.filter(models.Item.category_id == category_id)

    if assignee_id is not None:
        base = base.filter(
            models.Item.assignments.any(models.ItemAssignment.user_id == assignee_id)
        )

    total = base.count()

    items = (
        base.options(*_ITEM_LOAD_OPTIONS)
        .order_by(case((models.Item.is_critical, 0), else_=1), models.Item.id)
        .offset(offset)
        .limit(limit)
        .all()
    )

    return {"items": items, "total": total, "limit": limit, "offset": offset}

@router.patch("/{trip_id}/categories/{category_id}", response_model=schemas.CategoryResponse)
@limiter.limit("30/minute")
def update_categories_for_trip(
    request: Request,
    trip_id: int,
    category_id: int,
    category_update: schemas.CategoryUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user)
):
    trip = get_accessible_trip(trip_id, db, current_user)
    lock_trip(db, trip)
    ensure_trip_access(db, trip, current_user)

    category = db.get(models.Category, category_id)
    if category is None:
        raise HTTPException(status_code=404, detail="Категорію не знайдено")

    if trip.owner_id != current_user.id and category.created_by_id != current_user.id:
        raise HTTPException(status_code=403, detail="Ви можете змінювати лише власні категорії (створені вами)")

    ensure_active_trip(trip)

    if category.trip_id != trip_id:
        raise HTTPException(status_code=400, detail="Ця категорія не належить вказаній поїздці")

    category_exist = db.query(models.Category).filter(
        models.Category.name == category_update.name,
        models.Category.trip_id == trip_id,
        models.Category.id != category_id
    ).first()
    if category_exist:
        raise HTTPException(status_code=400, detail="Така категорія вже існує в цій поїздці")

    category.name = category_update.name
    try:
        db.flush()
        response = schemas.CategoryResponse.model_validate(category)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Така категорія вже існує в цій поїздці")

    return response

@router.patch("/{trip_id}/transfer-owner", response_model=schemas.TripDetailResponse)
@limiter.limit("30/minute")
def transfer_owner(
    request: Request,
    trip_id: int,
    transfer_request: schemas.TransferOwnerRequest,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user)
):
    transfer_user = db.get(models.User, transfer_request.new_owner_id)
    users = [current_user]

    if transfer_user is not None and transfer_user.id != current_user.id:
        users.append(transfer_user)

    users.sort(key=lambda x: x.id)

    for u in users:
        if u.id == current_user.id:
            current_user = lock_user(db, u)
        else:
            try:
                transfer_user = lock_user(db, u, status_code=404, check_token_version=False)
            except HTTPException as exc:
                if exc.status_code != 404:
                    raise exc
                transfer_user = None
    trip = (
        db.query(models.Trip)
        .options(
            selectinload(models.Trip.owner),
            selectinload(models.Trip.participants)
        )
        .filter(models.Trip.id == trip_id)
        .populate_existing()
        .with_for_update()
        .first()
    )
    if not trip:
        raise HTTPException(status_code=404, detail="Поїздку не знайдено")

    if current_user.id != trip.owner_id:
        raise HTTPException(status_code=403, detail="Тільки організатор може передавати права")

    ensure_active_trip(trip)

    if transfer_request.new_owner_id == current_user.id:
        raise HTTPException(status_code=400, detail="Ви вже є організатором")

    if transfer_user is None:
        raise HTTPException(status_code=404, detail="Користувача не знайдено")

    if transfer_user not in trip.participants:
        raise HTTPException(status_code=400, detail="Користувач не є учасником цієї поїздки")

    trip.owner_id = transfer_user.id
    trip.participants.remove(transfer_user)

    if current_user not in trip.participants:
        trip.participants.append(current_user)

    bump_finance_version(trip)
    db.flush()
    trip = (
        db.query(models.Trip)
        .options(
            selectinload(models.Trip.owner),
            selectinload(models.Trip.participants)
        )
        .populate_existing()
        .filter(models.Trip.id == trip_id)
        .first()
        )
    trip.total_items, trip.packed_items = _stats_for_trip(db, trip_id)

    response = schemas.TripDetailResponse.model_validate(trip)
    db.commit()

    return response

@router.post("/{trip_id}/archive", response_model=schemas.TripDetailResponse)
@limiter.limit("30/minute")
def archive_trip(
    request: Request,
    trip: models.Trip = Depends(get_owned_trip),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user)
):
    lock_trip(db, trip)
    ensure_trip_access(db, trip, current_user)

    if trip.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Тільки організатор може архівувати поїздку")

    trip.is_archived = True

    db.flush()
    trip.total_items, trip.packed_items = _stats_for_trip(db, trip.id)
    response = schemas.TripDetailResponse.model_validate(trip)
    db.commit()

    return response

@router.post("/{trip_id}/unarchive", response_model=schemas.TripDetailResponse)
@limiter.limit("30/minute")
def unarchive_trip(
    request: Request,
    trip: models.Trip = Depends(get_owned_trip),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user)
):
    lock_trip(db, trip)
    ensure_trip_access(db, trip, current_user)

    if trip.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Тільки організатор може розархівувати поїздку")

    trip.is_archived = False

    db.flush()
    trip.total_items, trip.packed_items = _stats_for_trip(db, trip.id)
    response = schemas.TripDetailResponse.model_validate(trip)
    db.commit()

    return response

@router.delete("/{trip_id}/categories/{category_id}")
@limiter.limit("30/minute")
def delete_category(
    request: Request,
    trip_id: int,
    category_id: int,
    move_to: Optional[int] = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user)
):
    trip = get_accessible_trip(trip_id, db, current_user)
    lock_trip(db, trip)
    ensure_trip_access(db, trip, current_user)

    category = db.get(models.Category, category_id)
    if category is None:
        raise HTTPException(status_code=404, detail="Категорію не знайдено")

    if trip.owner_id != current_user.id and category.created_by_id != current_user.id:
        raise HTTPException(status_code=403, detail="Ви можете видаляти лише власні категорії (створені вами)")

    ensure_active_trip(trip)

    if category.trip_id != trip_id:
        raise HTTPException(status_code=400, detail="Ця категорія не належить вказаній поїздці")

    target_category = None
    if move_to is not None:
        if move_to == category_id:
            raise HTTPException(status_code=400, detail="Не можна перенести речі в категорію, яку зараз видаляєш")

        target_category = (
            db.query(models.Category)
            .filter(
                models.Category.id == move_to,
                models.Category.trip_id == trip.id
            )
            .first()
        )

        if not target_category:
            raise HTTPException(status_code=400, detail="Категорію не знайдено")

    category_name = category.name
    items_moved = db.query(models.Item).filter(models.Item.category_id == category.id).count()

    try:
        db.query(models.Item).filter(models.Item.category_id == category.id).update(
            {models.Item.category_id: move_to},
            synchronize_session=False
        )

        db.delete(category)
        log_activity(db, trip_id, current_user.id, "category_deleted", {"name": category_name, "items_moved": items_moved}, category_id=category.id)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Категорію неможливо видалити, спробуйте ще раз")

    if items_moved and target_category is not None:
        return {"message": f"Категорію '{category_name}' видалено. Речей перенесено до «{target_category.name}»: {items_moved}"}
    elif items_moved:
        return {"message": f"Категорію '{category_name}' видалено. Речей перенесено до «Інше»: {items_moved}"}
    return {"message": f"Категорію '{category_name}' видалено"}

@router.delete("/{trip_id}")
@limiter.limit("30/minute")
def delete_trip(
    request: Request,
    trip_id: int,
    db: Session = Depends(get_db),
    trip: models.Trip = Depends(get_owned_trip),
    current_user: models.User = Depends(get_current_user)
):
    lock_trip(db, trip)
    ensure_trip_access(db, trip, current_user)

    if trip.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Тільки організатор може видалити поїздку")

    if has_other_active_participants(trip):
        raise HTTPException(status_code=409, detail="Неможливо видалити поїздку, поки в ній є інші учасники")

    if has_other_financial_history(db, trip):
        raise HTTPException(status_code=409, detail="Неможливо видалити поїздку з фінансовою історією інших учасників. Архівуйте поїздку")

    try:
        db.delete(trip)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Не вдалося видалити поїздку через конфлікт даних")

    return {"message": "Поїздку успішно видалено"}
