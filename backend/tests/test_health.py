"""Тесты скелета: /health живёт, модули-заглушки отвечают 501, таблицы создаются."""
from fastapi.testclient import TestClient

from main import app

# Остались только заглушки ИИ: calls реализован, импорт и динамика тоже.
STUB_POST_ENDPOINTS = (
    "/api/clients/1/summary",
    "/api/clients/search",
)


def test_health_ok():
    with TestClient(app) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["db"] in ("ok", "down")  # без Docker база может быть не поднята


def test_stub_modules_return_501():
    """Заглушки ИИ закрыты входом: анониму 401, администратору 501 (T-08)."""
    from tests.helpers import bearer, login_token, make_user
    from db import SessionLocal

    with TestClient(app) as client:
        for path in STUB_POST_ENDPOINTS:
            assert client.post(path).status_code == 401, path
        with SessionLocal() as db:
            make_user(db, "stub-admin", "ADMIN", "Администратор Заглушек")
        admin = bearer(login_token(client, "stub-admin"))
        for path in STUB_POST_ENDPOINTS:
            resp = client.post(path, headers=admin)
            assert resp.status_code == 501, path


def test_tables_created():
    """Запуск приложения создаёт схему из models.py (9 таблиц + сессии)."""
    from db import Base, engine
    with TestClient(app):
        pass
    tables = set(Base.metadata.tables)
    expected = {"client", "document_snapshot", "app_user", "app_session", "work_cycle",
                "communication", "task", "claim", "sanction", "import_batch"}
    assert expected <= tables
    engine.dispose()
