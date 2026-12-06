"""Зависимости FastAPI: текущий пользователь и роль из авторизованной сессии.

Токен берётся из заголовка Authorization: Bearer <токен>; если заголовка нет —
из cookie (после обычного входа в браузере). Без сессии — 401; роль не та — 403.
"""
from __future__ import annotations

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from auth import service
from db import get_db
from models import AppUser

UNAUTHORIZED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Требуется вход в сервис",
    headers={"WWW-Authenticate": "Bearer"},
)


def _token_from_request(request: Request) -> str | None:
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        return header.removeprefix("Bearer ").strip()
    return request.cookies.get("kcr_session")


def get_current_user(
    request: Request, db: Session = Depends(get_db),
) -> AppUser:
    """Пользователь и роль — только из авторизованной сессии на сервере."""
    user = service.resolve_session(db, _token_from_request(request))
    if user is None:
        raise UNAUTHORIZED
    return user


def require_admin(user: AppUser = Depends(get_current_user)) -> AppUser:
    """Действия администратора: импорт, пользователи, назначение списка."""
    if user.role != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Доступно только администратору",
        )
    return user
