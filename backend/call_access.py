"""Keep operator access restricted to the currently published list."""
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from auth import Principal
from models import CallList, CallListEntry


def scoped_list(db: Session, user: Principal, requested: int | None) -> int | None:
    if user.role == "ADMIN":
        return requested
    current = db.scalar(select(CallList.id).where(CallList.is_current.is_(True)))
    if requested is not None and current != requested:
        raise HTTPException(409, "Список на обзвон обновился. Откройте текущий список.")
    return current


def require_client_access(db: Session, user: Principal, client_id: int,
                          requested: int | None = None, *, lock: bool = False) -> None:
    if user.role == "ADMIN":
        return
    query = select(CallList.id).where(CallList.is_current.is_(True))
    if lock:
        query = query.with_for_update(read=True, of=CallList)
    current = db.scalar(query)
    if requested is not None and current != requested:
        raise HTTPException(409, "Список на обзвон обновился. Откройте текущий список.")
    if current is None or db.get(CallListEntry, (current, client_id)) is None:
        raise HTTPException(403, "Клиент недоступен в текущем списке на обзвон.")
