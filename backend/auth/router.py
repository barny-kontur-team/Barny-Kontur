"""Эндпоинты входа: /auth/login, /auth/logout, /auth/me (спринт 4).

Демонстрационный вход фронтенда заменён серверным: пароль проверяется
на сервере, роль определяется из сессии, а не выбирается на экране.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth import service
from auth.deps import get_current_user, _token_from_request
from config import settings
from db import get_db
from models import AppUser

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    login: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=200)


class UserOut(BaseModel):
    id: int
    full_name: str
    login: str
    role: str


class SessionOut(BaseModel):
    token: str
    expires_at: datetime
    user: UserOut


class MeOut(BaseModel):
    user: UserOut


def _user_out(user: AppUser) -> UserOut:
    return UserOut(id=user.id, full_name=user.full_name, login=user.login, role=user.role)


def _set_cookie(response: Response, token: str, expires_at: datetime) -> None:
    max_age = max(0, int((expires_at - datetime.now()).total_seconds()))
    response.set_cookie(
        settings.session_cookie,
        token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        path="/",
    )


@router.post("/login", response_model=SessionOut)
def auth_login(payload: LoginRequest, response: Response,
               db: Session = Depends(get_db)) -> SessionOut:
    """Вход: сервер проверяет пароль и выдаёт сессию с ролью."""
    try:
        user, token, expires_at = service.login(db, payload.login, payload.password)
    except service.InvalidCredentials as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    except service.UserDisabled as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    _set_cookie(response, token, expires_at)
    return SessionOut(token=token, expires_at=expires_at, user=_user_out(user))


@router.post("/logout")
def auth_logout(request: Request, response: Response,
                db: Session = Depends(get_db),
                user: AppUser = Depends(get_current_user)) -> dict:
    """Выход: отзыв текущей сессии."""
    service.revoke_session(db, _token_from_request(request))
    response.delete_cookie(settings.session_cookie, path="/")
    return {"status": "ok"}


@router.get("/me", response_model=MeOut)
def auth_me(user: AppUser = Depends(get_current_user)) -> MeOut:
    """Кто вошёл: пользователь и роль из сессии."""
    return MeOut(user=_user_out(user))
