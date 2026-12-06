"""Эндпоинты звонков, истории и ответственных."""
from __future__ import annotations

from typing import NoReturn

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from auth import Admin, Operator, SignedIn
from call_access import require_client_access, scoped_list
from calls import service
from calls.schemas import (
    CallOut,
    CallRequest,
    CallsOut,
    TakeOut,
    TakeRequest,
    UserOut,
    UsersOut,
    WorkItemOut,
    WorkListOut,
    WorkOut,
)
from db import SessionLocal

router = APIRouter(tags=["calls"])


def get_db():
    with SessionLocal() as db:
        yield db


def _http_error(exc: service.CallsError) -> NoReturn:
    if isinstance(exc, service.ClientNotFound):
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
    if isinstance(exc, service.AlreadyTaken):
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    if isinstance(exc, (service.NotOwner, service.OwnershipChanged)):
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    if isinstance(exc, service.NoActiveCycle):
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    # OperatorNotFound и прочие ошибки входа данных
    raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))


def _work_out(client_id: int, cycle, operator_name: str | None) -> WorkOut:
    if cycle is None:
        return WorkOut(client_id=client_id)
    return WorkOut(
        client_id=client_id,
        cycle_id=cycle.id,
        operator_id=cycle.operator_id,
        operator_name=operator_name,
        stage=cycle.stage,
        started_at=cycle.started_at,
    )


@router.post("/clients/{client_id}/take", response_model=TakeOut)
def take_client(client_id: int, payload: TakeRequest, user: Operator,
                call_list_id: int | None = None, db: Session = Depends(get_db)) -> TakeOut:
    """Взять клиента в работу. Повторно — идемпотентно; у коллеги — с takeover."""
    require_client_access(db, user, client_id, call_list_id, lock=True)
    try:
        cycle, takeover = service.take_client(
            db, client_id, user.id, takeover=payload.takeover,
            expected_operator_id=payload.expected_operator_id,
        )
    except service.CallsError as exc:
        _http_error(exc)
    work = _work_out(client_id, cycle, service.operator_name(db, cycle.operator_id))
    return TakeOut(**work.model_dump(), takeover=takeover)


@router.post("/clients/{client_id}/calls", response_model=CallOut,
             status_code=status.HTTP_201_CREATED)
def add_call(client_id: int, payload: CallRequest, user: Operator,
             call_list_id: int | None = None, db: Session = Depends(get_db)) -> CallOut:
    """Записать звонок: результат, комментарий и обязательный срок клиента."""
    require_client_access(db, user, client_id, call_list_id, lock=True)
    try:
        communication = service.add_call(
            db, client_id, user.id, payload.promised_date,
            result=payload.result,
            comment=payload.comment,
            contact_type=payload.contact_type,
            called_at=payload.called_at,
            stage=payload.stage,
        )
    except service.CallsError as exc:
        _http_error(exc)
    return CallOut(
        id=communication.id,
        client_id=communication.client_id,
        cycle_id=communication.cycle_id,
        operator_id=communication.user_id,
        operator_name=service.operator_name(db, communication.user_id) or "",
        contact_type=communication.contact_type,
        result=communication.result,
        comment=communication.comment,
        promised_date=communication.promised_date,
        created_at=communication.created_at,
    )


@router.get("/clients/{client_id}/calls", response_model=CallsOut)
def list_calls(client_id: int, user: SignedIn, call_list_id: int | None = None,
               db: Session = Depends(get_db)) -> CallsOut:
    """История коммуникаций по клиенту, новые сверху."""
    require_client_access(db, user, client_id, call_list_id)
    try:
        rows = service.list_calls(db, client_id)
    except service.CallsError as exc:
        _http_error(exc)
    return CallsOut(
        client_id=client_id,
        calls=[
            CallOut(
                id=communication.id,
                client_id=communication.client_id,
                cycle_id=communication.cycle_id,
                operator_id=communication.user_id,
                operator_name=name,
                contact_type=communication.contact_type,
                result=communication.result,
                comment=communication.comment,
                promised_date=communication.promised_date,
                created_at=communication.created_at,
            )
            for communication, name in rows
        ],
    )


@router.get("/clients/{client_id}/work", response_model=WorkOut)
def get_work(client_id: int, user: SignedIn, db: Session = Depends(get_db)) -> WorkOut:
    """Кто ведёт клиента сейчас и на каком этапе."""
    require_client_access(db, user, client_id)
    try:
        cycle, operator_name = service.get_work(db, client_id)
    except service.CallsError as exc:
        _http_error(exc)
    return _work_out(client_id, cycle, operator_name)


@router.get("/work", response_model=WorkListOut)
def list_work(user: SignedIn, call_list_id: int | None = None, db: Session = Depends(get_db)) -> WorkListOut:
    """Активные циклы, доступные текущему пользователю."""
    scope = scoped_list(db, user, call_list_id)
    if scope is None and user.role == "OPERATOR":
        return WorkListOut(work=[])
    return WorkListOut(work=service.list_work(db, scope))


@router.get("/users", response_model=UsersOut)
def list_users(_admin: Admin, db: Session = Depends(get_db)) -> UsersOut:
    """Список действующих пользователей для администратора."""
    return UsersOut(users=[
        UserOut(id=user.id, full_name=user.full_name, login=user.login, role=user.role)
        for user in service.list_users(db)
    ])

