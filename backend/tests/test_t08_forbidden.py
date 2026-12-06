"""T-08 (H-10): права проверяются на сервере — 20 запрещённых запросов оператора.

Ожидание спринта 4: 0 из 20 проходят. Все запросы оператора к чужой зоне
(импорт, пользователи, клиенты вне пула, ИИ-помощник) и запросы без
действующей сессии получают 401/403, а не успешный ответ.
"""
from datetime import date, datetime, timedelta
from io import BytesIO

import openpyxl
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from auth import service
from calls.router import get_db as calls_db
from db import Base, get_db as default_db
from dynamics.router import get_db as dynamics_db
from importer.router import get_db as importer_db
from models import AppSession, AppUser, Client, DocumentSnapshot
from tests.helpers import bearer, login_token, make_user


@pytest.fixture()
def setup():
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
    app.dependency_overrides[dynamics_db] = override
    app.dependency_overrides[importer_db] = override
    app.dependency_overrides[default_db] = override
    try:
        with TestClient(app) as client:
            with Local() as db:
                make_user(db, "admin", "ADMIN", "Администратор")
                make_user(db, "op1", "OPERATOR", "Оператор Первый")
                make_user(db, "op2", "OPERATOR", "Оператор Второй")
                make_user(db, "off", "OPERATOR", "Отключённый Оператор", is_active=False)

                pool_client = Client(kcr_code="1000001", inn="7701000001",
                                     organization_name="ООО «В пуле»")
                hidden_client = Client(kcr_code="1000002", inn="7701000002",
                                       organization_name="ООО «Вне пула»")
                db.add_all([pool_client, hidden_client])
                db.flush()
                # в пуле: доля непереданных 25% >= 5%
                db.add(DocumentSnapshot(client_id=pool_client.id, import_batch_id=1,
                                        reporting_period="I кв. 2026",
                                        snapshot_date=date(2026, 4, 20),
                                        total_documents=20, missing_documents=5,
                                        missing_percent=25.0))
                # вне пула: 1% < 5%, не новичок
                db.add(DocumentSnapshot(client_id=hidden_client.id, import_batch_id=1,
                                        reporting_period="I кв. 2026",
                                        snapshot_date=date(2026, 4, 20),
                                        total_documents=100, missing_documents=1,
                                        missing_percent=1.0))
                db.commit()
                ids = {"pool": pool_client.id, "hidden": hidden_client.id}

            # токены для особых случаев: истёкший, отозванный, отключённый пользователь
            with Local() as db:
                off_user = db.query(AppUser).filter(AppUser.login == "off").one()
                db.add(AppSession(token_hash=service._token_hash("истёкший"),
                                  user_id=off_user.id,
                                  expires_at=datetime.now() - timedelta(hours=1)))
                db.add(AppSession(token_hash=service._token_hash("off-user-token"),
                                  user_id=off_user.id,
                                  expires_at=datetime.now() + timedelta(hours=1)))
                db.commit()
            yield client, ids
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _clients_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Код КЦР", "ИНН", "Название организации"])
    ws.append(["1000500", "7701000500", "ООО «Для проверки прав»"])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _snapshots_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Код КЦР", "Документов всего", "Не передано документов"])
    ws.append(["1000001", 20, 4])
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_t08_operator_forbidden_requests(setup):
    """0 из 20 запрещённых запросов оператора проходят (T-08)."""
    client, ids = setup
    operator = bearer(login_token(client, "op1"))
    pool, hidden = ids["pool"], ids["hidden"]

    forbidden = [
        # --- действия администратора ---
        ("GET", "/api/users", None, None),
        ("GET", "/api/imports", None, None),
        ("POST", "/api/imports/clients",
         {"files": {"file": ("клиенты.xlsx", _clients_xlsx(),
                             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}},
         None),
        ("POST", "/api/imports/snapshots",
         {"data": {"reporting_period": "I кв. 2026", "snapshot_date": "2026-04-20"},
          "files": {"file": ("срез.xlsx", _snapshots_xlsx(),
                             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}},
         None),
        ("POST", "/api/clients/search", None, None),
        ("POST", f"/api/clients/{pool}/summary", None, None),
        # --- клиенты вне общего пула ---
        ("GET", f"/api/clients/{hidden}/dynamics", None, None),
        ("GET", f"/api/clients/{hidden}/calls", None, None),
        ("GET", f"/api/clients/{hidden}/work", None, None),
        ("POST", f"/api/clients/{hidden}/take", {"json": {}}, None),
        ("POST", f"/api/clients/{hidden}/take", {"json": {"takeover": True}}, None),
        ("POST", f"/api/clients/{hidden}/calls",
         {"json": {"promised_date": "2026-06-01"}}, None),
        # --- запросы без действующей сессии ---
        ("GET", "/api/clients", None, "без-сессии"),
        ("GET", "/api/clients", None, "неверный-токен"),
        ("GET", "/api/clients", None, "истёкшая-сессия"),
        ("GET", "/api/clients", None, "отозванная-сессия"),
        ("POST", "/api/auth/login", {"json": {"login": "op1", "password": "неверный"}}, None),
        ("POST", "/api/auth/login", {"json": {"login": "нет-такого", "password": "test1234"}}, None),
        ("POST", "/api/auth/login", {"json": {"login": "off", "password": "test1234"}}, None),
        ("GET", "/api/users", None, "отключённый-пользователь"),
    ]
    assert len(forbidden) == 20

    # сессия для проверки отзыва: выходим — токен перестаёт работать
    logout_token = login_token(client, "op1")
    assert client.post("/api/auth/logout", headers=bearer(logout_token)).status_code == 200

    passed = []
    results = []
    for method, path, kwargs, special in forbidden:
        headers = operator if special is None else None
        if special == "без-сессии":
            headers = None
        elif special == "неверный-токен":
            headers = bearer("fake-token")
        elif special == "истёкшая-сессия":
            headers = bearer("expired-token")
        elif special == "отозванная-сессия":
            headers = bearer(logout_token)
        elif special == "отключённый-пользователь":
            headers = bearer("off-user-token")
        response = client.request(method, path, headers=headers, **(kwargs or {}))
        results.append((method, path, special, response.status_code))
        if response.status_code < 400:
            passed.append((method, path, special, response.status_code))

    for row in results:
        print("T-08:", row)
    assert passed == [], f"Запрещённые запросы прошли: {passed}"


def test_t08_operator_still_sees_pool_and_own_clients(setup):
    """Разрешённые запросы оператора продолжают работать: пул и свои клиенты."""
    client, ids = setup
    operator = bearer(login_token(client, "op1"))
    pool, hidden = ids["pool"], ids["hidden"]

    response = client.get("/api/clients", headers=operator)
    assert response.status_code == 200
    visible = {item["id"] for item in response.json()["clients"]}
    assert pool in visible
    assert hidden not in visible  # оператору не отдают чужую базу целиком

    assert client.post(f"/api/clients/{pool}/take", json={}, headers=operator).status_code == 200
    assert client.get(f"/api/clients/{pool}/work", headers=operator).status_code == 200
