"""Проверки состояния API, настройки помощника и создания таблиц."""
from fastapi.testclient import TestClient

from tests.test_imports import api

from main import app

def test_health_ok():
    with TestClient(app) as client:
        resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["db"] in ("ok", "down")  # без Docker база может быть не поднята


def test_ai_reports_when_local_model_is_unconfigured(api, monkeypatch):
    client, _ = api
    monkeypatch.delenv("BARNY_OLLAMA_MODEL", raising=False)
    response = client.post("/api/clients/search", json={"query": "Остаток больше 25%"})
    assert response.status_code == 503
    assert response.json()["detail"] == "Локальная модель не настроена."


def test_tables_created():
    """Запуск приложения создаёт схему из models.py (9 таблиц)."""
    from db import Base, engine
    with TestClient(app):
        pass
    tables = set(Base.metadata.tables)
    expected = {"client", "document_snapshot", "app_user", "work_cycle",
                "communication", "task", "claim", "sanction", "import_batch"}
    assert expected <= tables
    engine.dispose()
