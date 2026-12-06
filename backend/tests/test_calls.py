"""Звонки: взятие в работу, перехват, событие звонка, история.

Тесты не ходят в сеть и не трогают рабочую базу: своя sqlite в памяти.
HTTP-тесты проходят серверный вход: пользователь берётся из сессии (T-08).
"""
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

import models  # noqa: F401 — регистрирует таблицы в Base.metadata
from auth.service import hash_password
from calls import service
from calls.router import get_db
from db import Base, get_db as db_get_db
from dynamics.router import get_db as dynamics_db
from main import app
from models import AppUser, Client, DocumentSnapshot, WorkCycle
from tests import helpers


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = Session(engine)
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture()
def seed(db):
    """Клиент в пуле обзвона (доля непереданных 25%) + три пользователя."""
    client = Client(
        kcr_code="1000001", inn="7701000001", organization_name="ООО «Тест»",
    )
    db.add(client)
    db.flush()
    db.add(DocumentSnapshot(
        client_id=client.id, import_batch_id=1, reporting_period="I кв. 2026",
        snapshot_date=date(2026, 4, 20), total_documents=20, missing_documents=5,
        missing_percent=25.0, dynamics_code="NO_COMPARISON",
    ))
    admin = helpers.make_user(db, "admin", "ADMIN", "Администратор Один")
    first = AppUser(
        full_name="Оператор Один", login="op1", role="OPERATOR",
        password_hash=hash_password("test1234"),
    )
    second = AppUser(
        full_name="Оператор Два", login="op2", role="OPERATOR",
        password_hash=hash_password("test1234"),
    )
    db.add_all([first, second])
    db.commit()
    return {"client": client.id, "admin": admin.id, "op1": first.id, "op2": second.id}


def test_take_sets_owner_and_first_call_stage(db, seed):
    cycle, takeover = service.take_client(db, seed["client"], seed["op1"])
    assert cycle.operator_id == seed["op1"]
    assert cycle.stage == service.STAGE_FIRST_CALL
    assert takeover is False


def test_take_is_idempotent_for_same_operator(db, seed):
    first, _ = service.take_client(db, seed["client"], seed["op1"])
    second, takeover = service.take_client(db, seed["client"], seed["op1"])
    assert first.id == second.id
    assert takeover is False


def test_take_by_other_operator_requires_takeover(db, seed):
    service.take_client(db, seed["client"], seed["op1"])
    with pytest.raises(service.AlreadyTaken) as info:
        service.take_client(db, seed["client"], seed["op2"])
    assert info.value.operator_name == "Оператор Один"


def test_takeover_changes_operator(db, seed):
    service.take_client(db, seed["client"], seed["op1"])
    cycle, takeover = service.take_client(
        db, seed["client"], seed["op2"], takeover=True,
    )
    assert takeover is True
    assert cycle.operator_id == seed["op2"]


def test_only_one_active_cycle_per_client(db):
    """WC-01: уникальный индекс не даёт открыть два активных цикла."""
    client = Client(kcr_code="1000002", inn="7701000002", organization_name="ООО «Тест-2»")
    db.add(client)
    db.commit()
    db.add_all([
        WorkCycle(client_id=client.id, stage="Первый звонок", started_at=datetime.now()),
        WorkCycle(client_id=client.id, stage="Первый звонок", started_at=datetime.now()),
    ])
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_call_requires_active_cycle(db, seed):
    with pytest.raises(service.NoActiveCycle):
        service.add_call(db, seed["client"], seed["op1"], date(2026, 6, 1))


def test_call_only_by_owner(db, seed):
    service.take_client(db, seed["client"], seed["op1"])
    with pytest.raises(service.NotOwner):
        service.add_call(db, seed["client"], seed["op2"], date(2026, 6, 1))


def test_call_saves_promised_date_and_history(db, seed):
    service.take_client(db, seed["client"], seed["op1"])
    communication = service.add_call(
        db, seed["client"], seed["op1"], date(2026, 6, 1),
        result="Дозвонились", comment="Обещал привезти",
    )
    assert communication.promised_date == date(2026, 6, 1)

    history = service.list_calls(db, seed["client"])
    assert len(history) == 1
    assert history[0][0].id == communication.id
    assert history[0][1] == "Оператор Один"


def test_history_newest_first(db, seed):
    service.take_client(db, seed["client"], seed["op1"])
    older = service.add_call(
        db, seed["client"], seed["op1"], date(2026, 6, 1),
        called_at=datetime(2026, 5, 1, 10, 0),
    )
    newer = service.add_call(
        db, seed["client"], seed["op1"], date(2026, 7, 1),
        called_at=datetime(2026, 6, 1, 10, 0),
    )
    ids = [communication.id for communication, _ in service.list_calls(db, seed["client"])]
    assert ids == [newer.id, older.id]


def test_backdated_call_keeps_called_at(db, seed):
    service.take_client(db, seed["client"], seed["op1"])
    communication = service.add_call(
        db, seed["client"], seed["op1"], date(2026, 6, 1),
        called_at=datetime(2026, 4, 10, 9, 30),
    )
    assert communication.created_at == datetime(2026, 4, 10, 9, 30)


def test_unknown_client_and_operator(db, seed):
    with pytest.raises(service.ClientNotFound):
        service.take_client(db, 999_999, seed["op1"])
    with pytest.raises(service.OperatorNotFound):
        service.take_client(db, seed["client"], 999_999)


# --- HTTP-слой -------------------------------------------------------------

@pytest.fixture()
def http(db):
    def override():
        yield db

    app.dependency_overrides[get_db] = override
    app.dependency_overrides[dynamics_db] = override
    # вход (auth.deps) тоже работает с тестовой сессией
    app.dependency_overrides[db_get_db] = override
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


def test_http_take_call_and_history(http, seed):
    url = f"/api/clients/{seed['client']}"
    operator = helpers.bearer(helpers.login_token(http, "op1"))

    response = http.post(f"{url}/take", json={}, headers=operator)
    assert response.status_code == 200
    assert response.json()["stage"] == "Первый звонок"
    assert response.json()["operator_id"] == seed["op1"]  # из сессии, не из тела

    response = http.post(f"{url}/calls", json={
        "promised_date": "2026-06-01",
        "result": "Дозвонились",
    }, headers=operator)
    assert response.status_code == 201
    assert response.json()["operator_id"] == seed["op1"]

    response = http.get(f"{url}/calls", headers=operator)
    assert response.status_code == 200
    assert response.json()["calls"][0]["promised_date"] == "2026-06-01"

    response = http.get(f"{url}/work", headers=operator)
    assert response.status_code == 200
    assert response.json()["operator_id"] == seed["op1"]


def test_http_take_conflict_and_takeover(http, seed):
    url = f"/api/clients/{seed['client']}"
    first = helpers.bearer(helpers.login_token(http, "op1"))
    second = helpers.bearer(helpers.login_token(http, "op2"))
    assert http.post(f"{url}/take", json={}, headers=first).status_code == 200

    response = http.post(f"{url}/take", json={}, headers=second)
    assert response.status_code == 409

    # Осознанный перехват — отдельным действием с takeover=True
    response = http.post(f"{url}/take", json={"takeover": True}, headers=second)
    assert response.status_code == 200
    assert response.json()["takeover"] is True


def test_http_call_requires_promised_date(http, seed):
    url = f"/api/clients/{seed['client']}"
    operator = helpers.bearer(helpers.login_token(http, "op1"))
    assert http.post(f"{url}/take", json={}, headers=operator).status_code == 200
    response = http.post(f"{url}/calls", json={}, headers=operator)
    assert response.status_code == 422


def test_http_call_without_take_returns_409(http, seed):
    operator = helpers.bearer(helpers.login_token(http, "op1"))
    response = http.post(f"/api/clients/{seed['client']}/calls", json={
        "promised_date": "2026-06-01",
    }, headers=operator)
    assert response.status_code == 409


def test_http_work_and_users(http, seed):
    url = f"/api/clients/{seed['client']}"
    operator = helpers.bearer(helpers.login_token(http, "op1"))
    admin = helpers.bearer(helpers.login_token(http, "admin"))
    assert http.post(f"{url}/take", json={}, headers=operator).status_code == 200
    assert http.post(f"{url}/calls", json={
        "promised_date": "2026-06-01", "result": "Дозвонились",
    }, headers=operator).status_code == 201

    work = http.get("/api/work", headers=operator).json()["work"]
    assert len(work) == 1
    assert work[0]["client_id"] == seed["client"]
    assert work[0]["operator_name"] == "Оператор Один"
    assert work[0]["last_call"]["promised_date"] == "2026-06-01"

    users = http.get("/api/users", headers=admin).json()["users"]
    assert {"op1", "op2"} <= {user["login"] for user in users}
    # Оператору список пользователей с логинами недоступен (T-08)
    assert http.get("/api/users", headers=operator).status_code == 403
    http.cookies.clear()  # без сессии (заголовка и cookie) — вход обязателен
    assert http.get("/api/users").status_code == 401


def test_call_can_close_cycle(http, seed):
    url = f"/api/clients/{seed['client']}"
    operator = helpers.bearer(helpers.login_token(http, "op1"))
    assert http.post(f"{url}/take", json={}, headers=operator).status_code == 200
    response = http.post(f"{url}/calls", json={
        "promised_date": "2026-06-01",
        "stage": "Работа завершена",
    }, headers=operator)
    assert response.status_code == 201
    assert http.get(f"{url}/work", headers=operator).json()["cycle_id"] is None


def test_clients_list_requires_auth(http, seed):
    assert http.get("/api/clients").status_code == 401


def test_clients_list_returns_db_id_and_reference_total(http, seed, db):
    headers = helpers.bearer(helpers.login_token(http, "admin"))
    db.add_all([
        DocumentSnapshot(
            client_id=seed["client"], import_batch_id=1, reporting_period="I кв. 2026",
            snapshot_date=date(2026, 4, 21), total_documents=20, missing_documents=5,
            missing_percent=25.0, dynamics_code="NO_COMPARISON",
        ),
        DocumentSnapshot(
            client_id=seed["client"], import_batch_id=1, reporting_period="I кв. 2026",
            snapshot_date=date(2026, 5, 18), total_documents=None, missing_documents=3,
            missing_percent=15.0, dynamics_code="DECREASING",
        ),
    ])
    db.commit()

    response = http.get("/api/clients", headers=headers)
    assert response.status_code == 200
    client = response.json()["clients"][0]
    assert client["id"] == seed["client"]
    assert client["kcr_code"] == "1000001"
    assert client["last"]["total"] == 20  # опорный total восстановлен из процента
    assert client["last"]["missing"] == 3
    assert client["last"]["in_pool"] is True
    assert client["previous"]["in_pool"] is True
