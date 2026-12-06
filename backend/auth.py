"""Password authentication, revocable sessions and role dependencies."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import scrypt, sha256
from hmac import compare_digest
from secrets import token_bytes, token_urlsafe
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from config import settings
from db import SessionLocal
from models import AppUser, AuthSession

COOKIE = "barny_session"
SESSION_LIFETIME = timedelta(hours=8)
router = APIRouter(prefix="/auth", tags=["auth"])


class Credentials(BaseModel):
    login: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=256)


@dataclass(frozen=True)
class Principal:
    id: int
    login: str
    full_name: str
    role: str
    token_hash: str = ""
    csrf_token: str = ""


def get_db():
    with SessionLocal() as db:
        yield db


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _password_digest(password: str, salt: bytes) -> bytes:
    return scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, dklen=32, maxmem=64 * 1024**2)


def hash_password(password: str) -> str:
    salt = token_bytes(16)
    return f"scrypt${salt.hex()}${_password_digest(password, salt).hex()}"


def verify_password(password: str, encoded: str) -> bool:
    parts = encoded.split("$")
    usable = len(parts) == 3 and parts[0] == "scrypt"
    try:
        salt, expected = (bytes.fromhex(parts[1]), bytes.fromhex(parts[2])) if usable else (bytes(16), bytes(32))
    except ValueError:
        return False
    return compare_digest(_password_digest(password, salt), expected) and usable


def _hash(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def _principal(user: AppUser, token: str) -> Principal:
    return Principal(user.id, user.login, user.full_name, user.role, _hash(token), _hash("csrf:" + token))


def _self(principal: Principal) -> dict:
    return {
        "id": principal.id, "login": principal.login, "full_name": principal.full_name,
        "role": principal.role, "csrf_token": principal.csrf_token,
    }


def current_user(request: Request, db: Session = Depends(get_db)) -> Principal:
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(401, "Войдите в систему.")
    user = db.scalar(
        select(AppUser).join(AuthSession, AuthSession.user_id == AppUser.id)
        .where(AuthSession.token_hash == _hash(token), AuthSession.expires_at > _now(),
               AppUser.is_active.is_(True), AppUser.role.in_(("ADMIN", "OPERATOR")))
    )
    if user is None:
        raise HTTPException(401, "Сеанс завершён. Войдите снова.")
    principal = _principal(user, token)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        supplied = request.headers.get("X-CSRF-Token", "")
        if not compare_digest(supplied.encode(), principal.csrf_token.encode()):
            raise HTTPException(403, "Обновите страницу перед повтором действия.")
    return principal


SignedIn = Annotated[Principal, Depends(current_user)]


def require_admin(user: SignedIn) -> Principal:
    if user.role != "ADMIN":
        raise HTTPException(403, "Действие доступно администратору.")
    return user


def require_operator(user: SignedIn) -> Principal:
    if user.role != "OPERATOR":
        raise HTTPException(403, "Действие доступно оператору.")
    return user


Admin = Annotated[Principal, Depends(require_admin)]
Operator = Annotated[Principal, Depends(require_operator)]


@router.post("/login")
def login(payload: Credentials, request: Request, response: Response,
          db: Session = Depends(get_db)) -> dict:
    user = db.scalar(select(AppUser).where(func.lower(AppUser.login) == payload.login.strip().lower()))
    valid = verify_password(payload.password, user.password_hash if user else "")
    if not valid or not user or not user.is_active or user.role not in ("ADMIN", "OPERATOR"):
        raise HTTPException(401, "Неверная почта или пароль.")

    now = _now()
    db.execute(delete(AuthSession).where(AuthSession.expires_at <= now))
    previous = request.cookies.get(COOKIE)
    if previous:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == _hash(previous)))
    token = token_urlsafe(32)
    principal = _principal(user, token)
    db.add(AuthSession(token_hash=principal.token_hash, user_id=user.id,
                       expires_at=now + SESSION_LIFETIME))
    db.commit()
    response.set_cookie(COOKIE, token, max_age=int(SESSION_LIFETIME.total_seconds()),
                        path="/api", secure=settings.session_cookie_secure,
                        httponly=True, samesite="lax")
    response.headers["Cache-Control"] = "no-store"
    return _self(principal)


@router.get("/me")
def me(user: SignedIn, response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return _self(user)


@router.post("/logout", status_code=204)
def logout(user: SignedIn, db: Session = Depends(get_db)) -> Response:
    db.execute(delete(AuthSession).where(AuthSession.token_hash == user.token_hash))
    db.commit()
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, path="/api", secure=settings.session_cookie_secure,
                           httponly=True, samesite="lax")
    return response
