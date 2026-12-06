"""Динамика: история клиента и список клиентов для экранов.

Модель Б хранится по срезам; здесь она отдаётся наружу в готовом виде.
Список клиентов нужен фронтенду: без него экран не знает ID базы.
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from auth import SignedIn
from call_access import require_client_access, scoped_list
from call_context import last_calls
from db import SessionLocal
from models import CallList, CallListEntry, Client, DocumentSnapshot, WorkCycle
from reporting_periods import period_forms

from .service import client_types, present

router = APIRouter(tags=["dynamics"])


def get_db():
    with SessionLocal() as db:
        yield db


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _in_pool(client: Client, snapshot: DocumentSnapshot) -> bool:
    """Пул обзвона: есть непереданные, известен total, доля ≥ 5% или новичок."""
    if client.is_do_not_work or snapshot.missing_documents <= 0:
        return False
    if snapshot.missing_percent is None:
        return False
    share_ok = snapshot.missing_percent >= 5
    novice_ok = bool(snapshot.is_novice)
    return share_ok or novice_ok


def _history(client: Client, rows: list[DocumentSnapshot]) -> list[dict]:
    history: list[dict] = []
    totals: dict[str, int] = {}
    for snapshot in rows:
        forms = period_forms(snapshot.reporting_period)
        period = forms[0] if forms else snapshot.reporting_period
        if snapshot.total_documents is not None:
            totals.setdefault(period, snapshot.total_documents)
        total = totals.get(period)
        item = present(snapshot)
        history.append({
            "snapshot_id": item["snapshot_id"],
            "date": item["snapshot_date"],
            "period": item["reporting_period"],
            "missing": item["missing_documents"],
            "total": total,
            "percent": item["missing_percent"],
            "dynamics_code": item["dynamics_code"],
            "dynamics_name": item["dynamics_name"],
            "category": item["category"],
            "is_novice": item["is_novice"],
            "is_chronic": item["is_chronic"],
            "in_pool": _in_pool(client, snapshot),
        })
    return history


@router.get("/clients")
def list_clients(user: SignedIn, call_list_id: int | None = None, db: Session = Depends(get_db)) -> dict:
    """Клиенты с историей, доступные текущему пользователю."""
    call_list_id = scoped_list(db, user, call_list_id)
    if call_list_id is None and user.role == "OPERATOR":
        return {"clients": []}
    query = select(Client).order_by(Client.kcr_code)
    if call_list_id is not None:
        query = query.join(CallListEntry).join(CallList).where(
            CallListEntry.list_id == call_list_id, CallList.is_current.is_(True),
        )
    clients = db.scalars(query).all()
    calls = last_calls(db, [client.id for client in clients] if call_list_id is not None else None)
    snapshots_query = select(DocumentSnapshot).order_by(
        DocumentSnapshot.client_id, DocumentSnapshot.snapshot_date, DocumentSnapshot.id,
    )
    if call_list_id is not None:
        snapshots_query = snapshots_query.where(DocumentSnapshot.client_id.in_([client.id for client in clients]))
    rows = db.scalars(snapshots_query).all()
    by_client: dict[int, list[DocumentSnapshot]] = {}
    for snapshot in rows:
        by_client.setdefault(snapshot.client_id, []).append(snapshot)

    closed_stages = dict(reversed(db.execute(
        select(WorkCycle.client_id, WorkCycle.stage)
        .where(WorkCycle.closed_at.is_not(None))
        .order_by(WorkCycle.closed_at.desc(), WorkCycle.id.desc())
    ).all()))

    result = []
    for client in clients:
        snapshots = by_client.get(client.id, [])
        history = _history(client, snapshots)
        result.append({
            "id": client.id,
            "kcr_code": client.kcr_code,
            "inn": client.inn,
            "kpp": client.kpp,
            "name": client.organization_name,
            "client_type": client.client_type,
            "client_types": client_types(client, snapshots[-1] if snapshots else None),
            "connected_at": _iso(client.connection_date),
            "do_not_call": bool(client.is_do_not_work),
            "last_closed_stage": closed_stages.get(client.id),
            "first_appearance_date": _iso(client.first_appearance_date),
            "last_call": calls.get(client.id),
            "history": history,
            "last": history[-1] if history else None,
            "previous": history[-2] if len(history) > 1 else None,
        })
    return {"clients": result}


@router.get("/clients/{client_id}/dynamics")
def client_dynamics(client_id: int, user: SignedIn, db: Session = Depends(get_db)) -> dict:
    require_client_access(db, user, client_id)
    client = db.get(Client, client_id)
    if client is None:
        raise HTTPException(status_code=404, detail="Клиент не найден")
    rows = db.scalars(
        select(DocumentSnapshot)
        .where(DocumentSnapshot.client_id == client_id)
        .order_by(DocumentSnapshot.snapshot_date, DocumentSnapshot.id)
    ).all()
    return {
        "client_id": client.id,
        "kcr_code": client.kcr_code,
        "client_types": client_types(client, rows[-1] if rows else None),
        "first_appearance_date": _iso(client.first_appearance_date),
        "history": [present(snapshot) for snapshot in rows],
    }
