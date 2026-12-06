"""Общие помощники тестов: пользователи с паролями и серверный вход по HTTP."""
from __future__ import annotations

from auth.service import hash_password
from models import AppUser


def make_user(db, login: str, role: str, full_name: str,
              password: str = "test1234", is_active: bool = True) -> AppUser:
    """Создать пользователя с настоящим хэшем пароля."""
    user = AppUser(
        full_name=full_name, login=login, role=role, is_active=is_active,
        password_hash=hash_password(password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def bearer(token: str) -> dict:
    """Заголовок Authorization для запросов TestClient."""
    return {"Authorization": f"Bearer {token}"}


def login_token(client, login: str, password: str = "test1234") -> str:
    """Пройти серверный вход и вернуть токен сессии."""
    response = client.post("/api/auth/login", json={"login": login, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["token"]
