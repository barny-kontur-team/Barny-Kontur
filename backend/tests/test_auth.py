"""Серверный вход: сессии, пароли, отзыв, срок действия (спринт 4).

Тесты не ходят в сеть и не трогают рабочую базу: своя sqlite в памяти.
"""
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from auth import service
from calls.router import get_db as calls_db
from db import Base, get_db as default_db
from models import AppSession, AppUser
from tests.helpers import bearer, login_token, make_user


@pytest.fixture()
def env():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Local = sessionmaker(engine, expire_on_commit=False)

    def override():
        with Local() as db:
            yield db

    from main import app
    app.dependency_overrides[calls_db] = override
    app.dependency_overrides[default_db] = override
    try:
        with TestClient(app) as client:
            with Local() as db:
                make_user(db, "admin", "ADMIN", "Администратор")
                make_user(db, "op1", "OPERATOR", "Оператор Один")
                make_user(db, "op2", "OPERATOR", "Оператор Два")
        yield client, Local
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_login_returns_session_with_role(env):
    client, _ = env
    response = client.post("/api/auth/login", json={"login": "admin", "password": "test1234"})
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["role"] == "ADMIN"
    assert body["token"]
    assert body["expires_at"] > datetime.now().isoformat()


def test_login_sets_session_cookie(env):
    client, _ = env
    response = client.post("/api/auth/login", json={"login": "op1", "password": "test1234"})
    assert response.status_code == 200
    # cookie даёт сессию без заголовка (обычный вход в браузере)
    assert client.get("/api/auth/me").status_code == 200


def test_login_wrong_password_and_unknown_login(env):
    client, _ = env
    wrong_password = client.post("/api/auth/login", json={"login": "op1", "password": "нет"})
    assert wrong_password.status_code == 401
    unknown = client.post("/api/auth/login", json={"login": "nobody", "password": "test1234"})
    assert unknown.status_code == 401


def test_login_disabled_user_forbidden(env):
    client, Local = env
    with Local() as db:
        make_user(db, "off", "OPERATOR", "Отключённый", is_active=False)
    response = client.post("/api/auth/login", json={"login": "off", "password": "test1234"})
    assert response.status_code == 403


def test_me_identifies_user_from_session(env):
    client, _ = env
    token = login_token(client, "op1")
    response = client.get("/api/auth/me", headers=bearer(token))
    assert response.status_code == 200
    assert response.json()["user"]["login"] == "op1"
    assert response.json()["user"]["role"] == "OPERATOR"


def test_me_without_session_unauthorized(env):
    client, _ = env
    assert client.get("/api/auth/me").status_code == 401


def test_me_with_invalid_token_unauthorized(env):
    client, _ = env
    response = client.get("/api/auth/me", headers=bearer("fake-token"))
    assert response.status_code == 401


def test_expired_session_rejected(env):
    client, Local = env
    with Local() as db:
        user = db.query(AppUser).filter(AppUser.login == "op1").one()
        db.add(AppSession(
            token_hash=service._token_hash("expired-token"),
            user_id=user.id,
            expires_at=datetime.now() - timedelta(minutes=1),
        ))
        db.commit()
    response = client.get("/api/auth/me", headers=bearer("expired-token"))
    assert response.status_code == 401


def test_logout_revokes_session(env):
    client, _ = env
    token = login_token(client, "op1")
    assert client.post("/api/auth/logout", headers=bearer(token)).status_code == 200
    assert client.get("/api/auth/me", headers=bearer(token)).status_code == 401


def test_deactivated_user_session_rejected(env):
    """Права проверяются по базе: отключение пользователя убивает его сессии."""
    client, Local = env
    token = login_token(client, "op2")
    assert client.get("/api/auth/me", headers=bearer(token)).status_code == 200
    with Local() as db:
        user = db.query(AppUser).filter(AppUser.login == "op2").one()
        user.is_active = False
        db.commit()
    assert client.get("/api/auth/me", headers=bearer(token)).status_code == 401


def test_password_hash_and_verify():
    stored = service.hash_password("demo1234")
    assert stored.startswith("scrypt$")
    assert service.verify_password("demo1234", stored)
    assert not service.verify_password("demo1235", stored)
    assert not service.verify_password("demo1234", "мусор")
    # соль уникальна: два хэша одного пароля не совпадают
    assert service.hash_password("demo1234") != service.hash_password("demo1234")
