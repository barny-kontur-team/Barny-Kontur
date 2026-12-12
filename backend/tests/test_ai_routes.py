import json

from ai import router as assistant
from models import AppUser, Client, DocumentSnapshot
from sqlalchemy import func, select
from tests.credentials import fixture_password_hash, sign_in
from tests.test_imports import CLIENT_HEADER, SNAPSHOT_HEADER, api, upload, xlsx


def test_local_assistant_reads_authorized_facts_and_filters_without_writing(api, monkeypatch):
    client, sessions = api

    class Model:
        def chat(self, messages, *, json_mode=False, **kwargs):
            if json_mode:
                assert "DEMO-01" not in messages[-1]["content"]
                return '{"filter":{"share_last_gt":25}}'
            content = messages[-1]["content"]
            facts = json.loads(content.split("Факты в JSON:\n", 1)[1].split("\n\nВопрос:", 1)[0])
            assert "DEMO-01" not in content
            assert not {"kcr_code", "organization", "inn", "kpp"} & facts["client"].keys()
            assert facts["current"]["missing"] == 6 and facts["current"]["total"] == 20
            assert facts["snapshots"][0]["period"] == "2026-Q1"
            return "Не передано 6 из 20 документов."

    monkeypatch.setattr(assistant, "local_provider", Model)
    with sessions.begin() as db:
        db.add(AppUser(login="operator", full_name="Тест", role="OPERATOR", is_active=True,
                       password_hash=fixture_password_hash()))
    assert upload(client, "clients", xlsx(
        CLIENT_HEADER, ("DEMO-01", "0000000001", "Тест 1"), ("DEMO-02", "0000000002", "Тест 2")
    )).status_code == 200
    report = upload(client, "snapshots", xlsx(
        SNAPSHOT_HEADER, ("DEMO-01", 20, 6), ("DEMO-02", 20, 1)
    )).json()
    response = client.post("/api/clients/search", json={"query": "Остаток больше 25%"})
    assert response.status_code == 200
    assert response.json()["codes"] == ["DEMO-01"]
    assert client.post("/api/call-lists", json={
        "period": "2026-Q1", "snapshot_ids": [report["changes"][0]["snapshot_id"]],
    }).status_code == 201
    with sessions() as db:
        inside, outside = db.scalars(select(Client.id).order_by(Client.kcr_code)).all()
    sign_in(client, "operator")
    response = client.post(f"/api/clients/{inside}/summary", json={"period": "2026-Q1"})
    assert response.status_code == 200
    assert response.json()["answer"] == "Не передано 6 из 20 документов."
    assert client.post(f"/api/clients/{outside}/summary").status_code == 403
    assert client.post("/api/clients/search", json={"query": "Все клиенты"}).status_code == 403
    with sessions() as db:
        assert db.scalar(select(func.count()).select_from(DocumentSnapshot)) == 2


def test_application_rejects_public_model_address(api, monkeypatch):
    client, _ = api
    monkeypatch.setenv("BARNY_OLLAMA_MODEL", "test-local")
    monkeypatch.setenv("OLLAMA_BASE_URL", "https://203.0.113.12")
    response = client.post("/api/clients/search", json={"query": "Остаток больше 25%"})
    assert response.status_code == 503
    assert "внутренний IP-адрес" in response.json()["detail"]
