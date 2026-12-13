from datetime import date, datetime

import pytest

from models import AppUser, Claim, Client, WorkCycle
from tests.credentials import fixture_password_hash, sign_in
from tests.test_imports import api

URL = "/api/clients/search"


@pytest.mark.parametrize("query", [
    "Дай статус по всем клиентам, которых взяли в работу в конце июля 2026 года",
    "Кого приняли в работу в июле?",
    "Кого в работу взяли в конце месяца?",
])
def test_cycle_dates_and_closed_history(api, query):
    client, sessions = api
    with sessions.begin() as db:
        a = Client(kcr_code="A", inn="0000000001", organization_name="А")
        b = Client(kcr_code="B", inn="0000000002", organization_name="Б",
                   connection_date=date(2026, 7, 29))
        db.add_all([a, b])
        db.flush()
        db.add_all([
            WorkCycle(client_id=a.id, started_at=datetime(2026, 7, 25),
                      closed_at=datetime(2026, 7, 26), stage="Работа завершена"),
            WorkCycle(client_id=a.id, started_at=datetime(2026, 7, 31, 23, 59, 59, 999999),
                      stage="Первый звонок"),
            WorkCycle(client_id=b.id, started_at=datetime(2026, 8, 1), stage="Претензия"),
        ])
    assert client.post(URL, json={"query": query}).json()["choose_dates"]
    payload = dict(query=query, started_from="2026-07-25", started_to="2026-07-31")
    result = client.post(URL, json=payload).json()
    assert result["codes"] == ["A"]
    assert len(result["details"]["A"]) == 2
    assert "Первый звонок" in result["details"]["A"][0]
    assert "Работа завершена" in result["details"]["A"][1]
    payload["started_from"] = "2026-08-01"
    assert client.post(URL, json=payload).json()["choose_dates"]


@pytest.mark.parametrize("query", ["Выдай список клиентов по которым претензии не закрыты",
                                   "У кого есть незакрытые претензии?", "Покажи закрытые претензии"])
def test_claim_status_is_distinct_from_stage(api, query):
    client, sessions = api
    assert "нет сохранённых" in client.post(URL, json={"query": query}).json()["message"]
    with sessions.begin() as db:
        a = Client(kcr_code="A", inn="0000000001", organization_name="А")
        b = Client(kcr_code="B", inn="0000000002", organization_name="Б")
        db.add_all([a, b])
        db.flush()
        db.add_all([Claim(client_id=a.id, status="Направлена"),
                    Claim(client_id=b.id, status="Получена клиентом"),
                    WorkCycle(client_id=b.id, started_at=datetime(2026, 7, 1), stage="Претензия")])
    result = client.post(URL, json={"query": query}).json()
    assert result["codes"] == []
    assert result["claim_statuses"] == ["Направлена", "Получена клиентом"]
    assert client.post(URL, json=dict(query=query, claim_status="Направлена")).json()["codes"] == ["A"]


def test_operator_cannot_read_criteria(api):
    client, sessions = api
    with sessions.begin() as db:
        db.add(AppUser(login="op", full_name="Тест", role="OPERATOR",
                       password_hash=fixture_password_hash(), is_active=True))
    sign_in(client, "op")
    for query in ("Кого взяли в работу?", "Незакрытые претензии"):
        assert client.post(URL, json={"query": query}).status_code == 403
