"""Права доступа к клиентам (спринт 4, T-08).

Администратор видит всю базу. Оператор — общий пул обзвона и клиентов
с активным циклом работы («переданные клиенты»), остальная база ему
не нужна (spec.md). Один источник правил для всех модулей.
"""
from __future__ import annotations

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from models import AppUser, Client, DocumentSnapshot, WorkCycle

FORBIDDEN = "Доступ запрещён: клиент вне общего пула обзвона"


def in_pool(client: Client, snapshot: DocumentSnapshot) -> bool:
    """Пул обзвона: есть непереданные, известен total, доля ≥ 5% или новичок."""
    if client.is_do_not_work or snapshot.missing_documents <= 0:
        return False
    if snapshot.missing_percent is None:
        return False
    share_ok = snapshot.missing_percent >= 5
    novice_ok = bool(snapshot.is_novice)
    return share_ok or novice_ok


def _latest_snapshots(db: Session) -> dict[int, DocumentSnapshot]:
    """Последний срез каждого клиента (порядок срезов: дата, затем id)."""
    max_dates = dict(db.execute(
        select(DocumentSnapshot.client_id, func.max(DocumentSnapshot.snapshot_date))
        .group_by(DocumentSnapshot.client_id)
    ).all())
    result: dict[int, DocumentSnapshot] = {}
    if not max_dates:
        return result
    rows = db.scalars(
        select(DocumentSnapshot).where(tuple_(
            DocumentSnapshot.client_id, DocumentSnapshot.snapshot_date,
        ).in_(list(max_dates.items())))
    ).all()
    for snapshot in rows:
        current = result.get(snapshot.client_id)
        if current is None or snapshot.id > current.id:
            result[snapshot.client_id] = snapshot
    return result


def operator_visible_client_ids(db: Session, user_id: int) -> set[int]:
    """ID клиентов, видимых оператору: пул обзвона + переданные в работу."""
    visible: set[int] = set()
    clients = {client.id: client for client in db.scalars(select(Client))}
    for client_id, snapshot in _latest_snapshots(db).items():
        client = clients.get(client_id)
        if client is not None and in_pool(client, snapshot):
            visible.add(client_id)
    for cycle in db.scalars(
        select(WorkCycle).where(WorkCycle.closed_at.is_(None))
    ):
        if cycle.operator_id == user_id or cycle.client_id in visible:
            visible.add(cycle.client_id)
    return visible


def visible_client_ids(db: Session, user: AppUser) -> set[int] | None:
    """None — доступна вся база (администратор), иначе множество ID."""
    if user.role == "ADMIN":
        return None
    return operator_visible_client_ids(db, user.id)


def ensure_client_visible(db: Session, user: AppUser, client_id: int) -> None:
    """Проверка доступа к карточке клиента; для оператора — 403 вне пула."""
    if user.role == "ADMIN":
        return
    if client_id not in operator_visible_client_ids(db, user.id):
        raise PermissionError(FORBIDDEN)
