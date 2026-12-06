"""T-05 (H-09): одновременное взятие свободного клиента — назначается один оператор.

50 раундов: 10 операторов одновременно берут одного свободного клиента.
Ожидание спринта 4: в 50 из 50 раундов клиент закрепляется ровно за одним
оператором (остальные получают 409 «уже взято»); осознанный перехват
отдельным действием (takeover=True) остаётся доступен.

Тест поднимает настоящий сервер uvicorn на файловой sqlite (WAL),
как в реальном запуске без Docker.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import httpx
import pytest
import uvicorn
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

import access
from auth.service import hash_password
from calls.router import get_db as calls_db
from db import Base, get_db as default_db
from dynamics.router import get_db as dynamics_db
from importer.router import get_db as importer_db
from main import app
from models import AppUser, Client, DocumentSnapshot, WorkCycle
from tests.helpers import bearer, login_token

OPERATORS = 10
ROUNDS = 50
RACE_PASSWORD = "race-test"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """Настоящий uvicorn в отдельном потоке + файловая sqlite (WAL)."""
    workdir = tmp_path_factory.mktemp("t05")
    engine = create_engine(
        f"sqlite:///{workdir / 'race.db'}",
        connect_args={"timeout": 30},
        pool_size=20, max_overflow=10,
    )

    @event.listens_for(engine, "connect")
    def _pragma(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

    Base.metadata.create_all(engine)
    Local = sessionmaker(engine, expire_on_commit=False, autoflush=False)

    def override():
        with Local() as db:
            yield db

    app.dependency_overrides[calls_db] = override
    app.dependency_overrides[dynamics_db] = override
    app.dependency_overrides[importer_db] = override
    app.dependency_overrides[default_db] = override

    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    server_instance = uvicorn.Server(config)
    thread = threading.Thread(target=server_instance.run, daemon=True)
    thread.start()
    deadline = time.time() + 30
    while not server_instance.started and time.time() < deadline:
        time.sleep(0.05)
    assert server_instance.started, "Сервер для T-05 не поднялся"
    port = server_instance.servers[0].sockets[0].getsockname()[1]
    try:
        yield Local, f"http://127.0.0.1:{port}"
    finally:
        server_instance.should_exit = True
        thread.join(timeout=10)
        app.dependency_overrides.clear()
        engine.dispose()


@pytest.fixture(scope="module")
def operator_tokens(server):
    """OPERATORS операторов с серверными сессиями: [(id, токен), ...]."""
    Local, base_url = server
    logins = [f"race-op{index}" for index in range(1, OPERATORS + 1)]
    with Local() as db:
        for login in logins:
            db.add(AppUser(full_name=f"Оператор {login}", login=login, role="OPERATOR",
                           is_active=True, password_hash=hash_password(RACE_PASSWORD)))
        db.commit()
    tokens = []
    with httpx.Client(base_url=base_url, timeout=30) as client:
        for login in logins:
            token = login_token(client, login, RACE_PASSWORD)
            user_id = client.get("/api/auth/me", headers=bearer(token)).json()["user"]["id"]
            tokens.append((user_id, token))
    return tokens


def _pool_client(db, index: int) -> int:
    """Свободный клиент в пуле обзвона (доля непереданных 25%)."""
    client = Client(kcr_code=f"2000{index:04d}", inn=f"8800{index:08d}",
                    organization_name=f"ООО «Гонка {index}»")
    db.add(client)
    db.flush()
    db.add(DocumentSnapshot(client_id=client.id, import_batch_id=1,
                            reporting_period="I кв. 2026",
                            snapshot_date=date(2026, 4, 20), total_documents=20,
                            missing_documents=5, missing_percent=25.0))
    db.commit()
    db.refresh(client)
    return client.id


def test_t05_fifty_rounds_one_operator_wins(server, operator_tokens):
    """В 50 из 50 раундов одновременного взятия клиент уходит одному оператору."""
    Local, base_url = server
    rounds_won = 0
    anomalies = []

    with httpx.Client(base_url=base_url, timeout=30) as client:
        for round_index in range(1, ROUNDS + 1):
            with Local() as db:
                client_id = _pool_client(db, round_index)

            with ThreadPoolExecutor(max_workers=OPERATORS) as pool:
                results = list(pool.map(
                    lambda entry: client.post(f"/api/clients/{client_id}/take",
                                              json={}, headers=bearer(entry[1])),
                    operator_tokens))

            won = [r.json()["operator_id"] for r in results if r.status_code == 200]
            conflicts = [r for r in results if r.status_code == 409]
            other = [r.status_code for r in results if r.status_code not in (200, 409)]

            with Local() as db:
                cycles = db.scalars(
                    select(WorkCycle).where(WorkCycle.client_id == client_id)).all()
                assert len(cycles) == 1, f"Раунд {round_index}: активных циклов {len(cycles)}"
                owner = cycles[0].operator_id

            if len(won) == 1 and won[0] == owner \
                    and len(conflicts) == OPERATORS - 1 and not other:
                rounds_won += 1
            else:
                anomalies.append({"round": round_index, "client_id": client_id,
                                  "codes": [r.status_code for r in results],
                                  "won": won, "owner": owner})

            # осознанный перехват остаётся отдельным действием: без флага — 409,
            # с takeover=True — владение меняется. Проверяет оператор,
            # проигравший гонку (победителю его клиент принадлежит и так).
            if round_index == 1:
                loser_token = next(token for uid, token in operator_tokens if uid != won[0])
                another = bearer(loser_token)
                assert client.post(f"/api/clients/{client_id}/take",
                                   json={}, headers=another).status_code == 409
                response = client.post(f"/api/clients/{client_id}/take",
                                       json={"takeover": True}, headers=another)
                assert response.status_code == 200
                assert response.json()["takeover"] is True

    assert anomalies == [], f"Аномалии в раундах: {anomalies[:3]}"
    assert rounds_won == ROUNDS, f"Успешных раундов: {rounds_won} из {ROUNDS}"


def test_t05_winner_visible_to_operators(server, operator_tokens):
    """Клиент, взятый в работу, остаётся в зоне видимости оператора."""
    Local, base_url = server
    with Local() as db:
        client_id = _pool_client(db, 9001)
        user_id = db.scalar(select(AppUser).where(AppUser.login == "race-op1")).id
        visible = access.operator_visible_client_ids(db, user_id)
    assert client_id in visible
    token = next(token for uid, token in operator_tokens if uid == user_id)
    with httpx.Client(base_url=base_url, timeout=30) as client:
        response = client.get("/api/clients", headers=bearer(token))
        assert response.status_code == 200
        assert client_id in {item["id"] for item in response.json()["clients"]}
