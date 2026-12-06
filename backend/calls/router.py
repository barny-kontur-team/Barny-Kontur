"""Эндпоинты звонков: взятие в работу, событие звонка, история, ответственный.

Спринт 4: пользователь и роль берутся из авторизованной сессии, а не из
тела запроса. Оператор работает только с общим пулом и переданными
клиентами; пользователи (логины, роли) — только для администратора (T-08).
"""
from __future__ import annotations

from typing import NoReturn

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

import access
from auth.deps import get_current_user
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
from models import AppUser

router = APIRouter(tags=["calls"])


def get_db():
    with SessionLocal() as db:
        yield db


def _http_error(exc: service.CallsError) -> NoReturn:
    if isinstance(exc, service.ClientNotFound):
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
    if isinstance(exc, service.AlreadyTaken):
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    if isinstance(exc, service.NotOwner):
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    if isinstance(exc, service.NoActiveCycle):
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc))
    # OperatorNotFound и прочие ошибки входа данных
    raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))


def _forbidden() -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=access.FORBIDDEN)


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
def take_client(client_id: int, payload: TakeRequest,
                db: Session = Depends(get_db),
                user: AppUser = Depends(get_current_user)) -> TakeOut:
    """Взять клиента в работу от имени текущего пользователя.

    Повторно — идемпотентно; у коллеги — только осознанный перехват
    отдельным действием (`takeover=True`, остаётся доступен, H-09/T-05).
    """
    try:
        access.ensure_client_visible(db, user, client_id)
        cycle, takeover = service.take_client(
            db, client_id, user.id, takeover=payload.takeover,
        )
    except PermissionError as exc:
        raise _forbidden() from exc
    except service.CallsError as exc:
        _http_error(exc)
    work = _work_out(client_id, cycle, service.operator_name(db, cycle.operator_id))
    return TakeOut(**work.model_dump(), takeover=takeover)


@router.post("/clients/{client_id}/calls", response_model=CallOut,
             status_code=status.HTTP_201_CREATED)
def add_call(client_id: int, payload: CallRequest,
             db: Session = Depends(get_db),
             user: AppUser = Depends(get_current_user)) -> CallOut:
    """Записать звонок от имени текущего пользователя.

    Срок клиента обязателен; звонок пишет только тот, кто ведёт клиента.
    """
    try:
        access.ensure_client_visible(db, user, client_id)
        communication = service.add_call(
            db, client_id, user.id, payload.promised_date,
            result=payload.result,
            comment=payload.comment,
            contact_type=payload.contact_type,
            called_at=payload.called_at,
            stage=payload.stage,
        )
    except PermissionError as exc:
        raise _forbidden() from exc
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
def list_calls(client_id: int, db: Session = Depends(get_db),
               user: AppUser = Depends(get_current_user)) -> CallsOut:
    """История коммуникаций по клиенту, новые сверху."""
    try:
        access.ensure_client_visible(db, user, client_id)
        rows = service.list_calls(db, client_id)
    except PermissionError as exc:
        raise _forbidden() from exc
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
def get_work(client_id: int, db: Session = Depends(get_db),
             user: AppUser = Depends(get_current_user)) -> WorkOut:
    """Кто ведёт клиента сейчас и на каком этапе."""
    try:
        access.ensure_client_visible(db, user, client_id)
        cycle, operator_name = service.get_work(db, client_id)
    except PermissionError as exc:
        raise _forbidden() from exc
    except service.CallsError as exc:
        _http_error(exc)
    return _work_out(client_id, cycle, operator_name)


@router.get("/work", response_model=WorkListOut)
def list_work(db: Session = Depends(get_db),
              user: AppUser = Depends(get_current_user)) -> WorkListOut:
    """Активные циклы: ответственный, этап, последний звонок.

    Оператору — только клиенты его зоны видимости (пул и переданные).
    """
    work = service.list_work(db)
    visible = access.visible_client_ids(db, user)
    if visible is not None:
        work = [item for item in work if item["client_id"] in visible]
    return WorkListOut(work=work)


@router.get("/users", response_model=UsersOut)
def list_users(db: Session = Depends(get_db),
               user: AppUser = Depends(get_current_user)) -> UsersOut:
    """Пользователи для назначения ответственного — только администратору."""
    if user.role != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Доступно только администратору",
        )
    return UsersOut(users=[
        UserOut(id=member.id, full_name=member.full_name, login=member.login, role=member.role)
        for member in service.list_users(db)
    ])
