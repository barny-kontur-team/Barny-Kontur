"""Сервис входа: пароли (scrypt) и серверные сессии (спринт 4).

Заменяет демонстрационный вход фронтенда: сервер сам определяет
пользователя и роль из авторизованной сессии (T-08). Токен выдаётся
при входе, в базе хранится только его SHA-256 хэш.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from config import settings
from models import AppSession, AppUser

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
DKLEN = 32
_MAXMEM = 64 * 1024 * 1024  # scrypt при r=8 требует больше памяти, чем умолчание


class AuthError(Exception):
    """Базовая ошибка входа."""


class InvalidCredentials(AuthError):
    def __init__(self) -> None:
        super().__init__("Неверная почта или пароль")


class UserDisabled(AuthError):
    def __init__(self) -> None:
        super().__init__("Учётная запись отключена")


def hash_password(password: str) -> str:
    """Хэш пароля scrypt: scrypt$N$r$p$соль$хэш."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P,
        dklen=DKLEN, maxmem=_MAXMEM,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Проверка пароля по сохранённому хэшу (постоянное время сравнения)."""
    try:
        algorithm, n, r, p, salt_hex, digest_hex = stored.split("$")
    except (ValueError, AttributeError):
        return False
    if algorithm != "scrypt":
        return False
    try:
        digest = hashlib.scrypt(
            password.encode("utf-8"), salt=bytes.fromhex(salt_hex),
            n=int(n), r=int(r), p=int(p), dklen=len(bytes.fromhex(digest_hex)),
            maxmem=_MAXMEM,
        )
    except ValueError:
        return False
    return hmac.compare_digest(digest, bytes.fromhex(digest_hex))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _ttl() -> timedelta:
    return timedelta(hours=settings.session_ttl_hours)


def create_session(db: Session, user_id: int) -> tuple[str, datetime]:
    """Выдать токен сессии. Возвращает (токен, срок действия)."""
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now() + _ttl()
    db.add(AppSession(token_hash=_token_hash(token), user_id=user_id, expires_at=expires_at))
    db.commit()
    return token, expires_at


def resolve_session(db: Session, token: str | None) -> AppUser | None:
    """Пользователь по токену сессии или None.

    Сессия недействительна, если истекла, отозвана или пользователь
    отключён — права всегда проверяются по актуальному состоянию базы.
    """
    if not token:
        return None
    session = db.scalar(
        select(AppSession).where(
            AppSession.token_hash == _token_hash(token),
            AppSession.revoked_at.is_(None),
            AppSession.expires_at > datetime.now(),
        )
    )
    if session is None:
        return None
    user = db.get(AppUser, session.user_id)
    if user is None or not user.is_active:
        return None
    return user


def revoke_session(db: Session, token: str | None) -> bool:
    """Отозвать сессию (выход). Возвращает True, если сессия была."""
    if not token:
        return False
    session = db.scalar(select(AppSession).where(AppSession.token_hash == _token_hash(token)))
    if session is None or session.revoked_at is not None:
        return False
    session.revoked_at = datetime.now()
    db.commit()
    return True


def revoke_user_sessions(db: Session, user_id: int) -> None:
    """Отозвать все сессии пользователя (например, при отключении учётной записи)."""
    for session in db.scalars(
        select(AppSession).where(
            AppSession.user_id == user_id, AppSession.revoked_at.is_(None),
        )
    ):
        session.revoked_at = datetime.now()
    db.commit()


def login(db: Session, login_value: str, password: str) -> tuple[AppUser, str, datetime]:
    """Вход по логину и паролю. Возвращает (пользователь, токен, срок)."""
    normalized = (login_value or "").strip().lower()
    user = db.scalar(select(AppUser).where(AppUser.login == normalized))
    if user is None:
        raise InvalidCredentials()
    if not verify_password(password or "", user.password_hash):
        raise InvalidCredentials()
    if not user.is_active:
        raise UserDisabled()
    token, expires_at = create_session(db, user.id)
    return user, token, expires_at
