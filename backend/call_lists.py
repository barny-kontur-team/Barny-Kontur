"""Publication and retrieval of the administrator's call lists."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from auth import Admin, SignedIn
from call_context import last_calls
from db import SessionLocal
from models import CallList, CallListEntry, Client, DocumentSnapshot, WorkCycle
from reporting_periods import period_forms

router = APIRouter(prefix="/call-lists", tags=["call lists"])


def get_db():
    with SessionLocal() as db:
        yield db


class Publication(BaseModel):
    period: str = Field(pattern=r"^\d{4}-Q[1-4]$")
    snapshot_ids: list[int] = Field(min_length=1)
    threshold: float = Field(default=5, ge=0, le=100)


def summary(item: CallList, count: int) -> dict:
    return {"id": item.id, "period": item.reporting_period, "published_at": item.published_at,
            "current": item.is_current, "count": count}


def details(db: Session, item: CallList) -> dict:
    rows = db.execute(
        select(Client, DocumentSnapshot)
        .select_from(CallListEntry)
        .join(Client, Client.id == CallListEntry.client_id)
        .join(DocumentSnapshot, DocumentSnapshot.id == CallListEntry.snapshot_id)
        .where(CallListEntry.list_id == item.id)
        .order_by(Client.kcr_code)
    ).all()
    return {**summary(item, len(rows)), "members": [{
        "client_id": client.id, "kcr_code": client.kcr_code, "name": client.organization_name,
        "snapshot_id": snapshot.id, "date": snapshot.snapshot_date, "missing": snapshot.missing_documents,
        "percent": snapshot.missing_percent,
    } for client, snapshot in rows]}


@router.get("")
def list_publications(_admin: Admin, db: Session = Depends(get_db)) -> dict:
    rows = db.execute(
        select(CallList, func.count(CallListEntry.client_id))
        .outerjoin(CallListEntry).group_by(CallList.id).order_by(CallList.id.desc())
    )
    return {"lists": [summary(item, count) for item, count in rows]}


@router.get("/current")
def current_publication(_user: SignedIn, db: Session = Depends(get_db)) -> dict:
    item = db.scalar(select(CallList).where(CallList.is_current.is_(True)))
    return {"list": details(db, item) if item else None}


@router.get("/{list_id}")
def publication(list_id: int, _admin: Admin, db: Session = Depends(get_db)) -> dict:
    item = db.get(CallList, list_id)
    if item is None:
        raise HTTPException(404, "Список на обзвон не найден.")
    return details(db, item)


@router.post("", status_code=201)
def publish(payload: Publication, _admin: Admin, db: Session = Depends(get_db)) -> dict:
    selected = set(payload.snapshot_ids)
    snapshots = db.execute(
        select(DocumentSnapshot, Client)
        .join(Client)
        .where(DocumentSnapshot.id.in_(selected))
    ).all()
    client_ids = {client.id for _, client in snapshots}
    if len(client_ids) != len(selected) or len(snapshots) != len(payload.snapshot_ids):
        raise HTTPException(422, "Выберите по одному срезу для каждого клиента.")

    latest = {}
    for snapshot in db.scalars(
        select(DocumentSnapshot)
        .where(DocumentSnapshot.client_id.in_(client_ids),
               DocumentSnapshot.reporting_period.in_(period_forms(payload.period)))
        .order_by(DocumentSnapshot.snapshot_date, DocumentSnapshot.id)
    ):
        latest[snapshot.client_id] = snapshot.id
    claims = set(db.scalars(
        select(WorkCycle.client_id).where(
            WorkCycle.client_id.in_(client_ids),
            WorkCycle.closed_at.is_(None), WorkCycle.stage == "Претензия",
        )
    ))
    calls = last_calls(db, client_ids)
    for snapshot, client in snapshots:
        if latest.get(client.id) != snapshot.id:
            raise HTTPException(409, "Срезы изменились. Обновите список перед публикацией.")
        last_call = calls.get(client.id)
        due = last_call["promised_date"] if last_call else None
        if due and (snapshot.snapshot_date < due or snapshot.snapshot_date <= last_call["date"]):
            raise HTTPException(422, f"Для клиента {client.kcr_code} нужен срез после звонка и не раньше обещанного срока.")
        if (client.is_do_not_work or client.id in claims or snapshot.missing_documents <= 0
                or snapshot.missing_percent is None
                or (not snapshot.is_novice and snapshot.missing_percent < payload.threshold)):
            raise HTTPException(422, f"Клиент {client.kcr_code} не подходит для обзвона. Проверьте выборку.")

    try:
        db.execute(update(CallList).where(CallList.is_current.is_(True)).values(is_current=False))
        item = CallList(reporting_period=payload.period, is_current=True)
        db.add(item)
        db.flush()
        db.add_all(CallListEntry(list_id=item.id, client_id=client.id, snapshot_id=snapshot.id)
                   for snapshot, client in snapshots)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "Другой список уже опубликован. Обновите данные и повторите.") from exc
    return summary(item, len(snapshots))
