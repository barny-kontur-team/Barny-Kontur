import pytest

from ai import router
from tests.test_imports import CLIENT_HEADER, SNAPSHOT_HEADER, api, upload, xlsx


class Model:
    def chat(self, *args, **kwargs):
        return '{"filter":{"had_missing_ever":true,"share_last_gt":0.1}}'


@pytest.mark.parametrize("query", [
    "Найди клиентов, у кого были не отправлены документы и сейчас процент больше 10%",
    "Раньше были непереданные документы, а теперь доля выше 10 процентов",
    "У кого ранее был остаток и на последнем срезе больше 10,0%?",
])
def test_history_and_current_share(api, monkeypatch, query):
    client, _ = api
    monkeypatch.setattr(router, "local_provider", Model)
    codes = ["HIST", "FIRST", "BOUND", "NO-PAST", "ZERO"]
    assert upload(client, "clients", xlsx(CLIENT_HEADER, *[
        (code, "0000000001", code) for code in codes
    ])).status_code == 200
    assert upload(client, "snapshots", xlsx(
        SNAPSHOT_HEADER, ("HIST", 100, 1), ("FIRST", 100, 0), ("BOUND", 100, 20),
        ("ZERO", 100, 30),
    )).status_code == 200
    assert upload(client, "snapshots", xlsx(
        SNAPSHOT_HEADER, ("HIST", 100, 11), ("FIRST", 100, 11), ("BOUND", 100, 10),
        ("NO-PAST", 100, 30), ("ZERO", 100, 0),
    ), day="2026-05-20").status_code == 200
    response = client.post("/api/clients/search", json={"query": query}).json()
    assert response["codes"] == ["HIST"]
    assert len(response["conditions"]) == 2
    assert "10%" in response["conditions"][0]
    assert "до последнего" in response["conditions"][1]


@pytest.mark.parametrize("query", [
    "Раньше не было остатка, а сейчас больше 10%",
    "В прошлом квартале был остаток и сейчас больше 10%",
    "Раньше был остаток больше 25%, а сейчас больше 10%",
    "Раньше был остаток и сейчас не больше 10%",
])
def test_no_silent_substitution(api, monkeypatch, query):
    client, _ = api
    monkeypatch.setattr(router, "local_provider", Model)
    result = client.post("/api/clients/search", json={"query": query}).json()
    assert result["codes"] == [] and result["message"]
