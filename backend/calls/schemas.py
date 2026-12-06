"""Схемы запросов и ответов модуля звонков."""
from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class TakeRequest(BaseModel):
    """Взятие в работу от имени оператора из серверной сессии."""

    model_config = ConfigDict(extra='forbid')
    takeover: bool = False
    expected_operator_id: int | None = Field(default=None, gt=0)


class CallRequest(BaseModel):
    """Событие звонка. Срок клиента (`promised_date`) обязателен."""

    model_config = ConfigDict(extra='forbid')
    promised_date: date
    result: str | None = Field(default=None, max_length=100)
    comment: str | None = None
    contact_type: str = "звонок"
    called_at: datetime | None = None
    stage: str | None = None


class WorkOut(BaseModel):
    client_id: int
    cycle_id: int | None = None
    operator_id: int | None = None
    operator_name: str | None = None
    stage: str | None = None
    started_at: datetime | None = None


class TakeOut(WorkOut):
    takeover: bool = False


class CallOut(BaseModel):
    id: int
    client_id: int
    cycle_id: int | None = None
    operator_id: int
    operator_name: str
    contact_type: str
    result: str | None = None
    comment: str | None = None
    promised_date: date | None = None
    created_at: datetime


class CallsOut(BaseModel):
    client_id: int
    calls: list[CallOut]


class LastCallOut(BaseModel):
    date: date
    promised_date: date | None = None
    result: str | None = None


class WorkItemOut(WorkOut):
    last_call: LastCallOut | None = None


class WorkListOut(BaseModel):
    work: list[WorkItemOut]


class UserOut(BaseModel):
    id: int
    full_name: str
    login: str
    role: str


class UsersOut(BaseModel):
    users: list[UserOut]
