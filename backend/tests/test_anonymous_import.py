import pytest
from sqlalchemy import select

from models import Client, DocumentSnapshot
from tests.test_imports import CLIENT_HEADER, SNAPSHOT_HEADER, api, upload, xlsx


def snapshot(identifier="001", total=100, missing=6, header="Идентификатор"):
    return xlsx((header, *SNAPSHOT_HEADER[1:]), (identifier, total, missing))


@pytest.mark.parametrize("header", [
    "Идентификатор", "Обезличенный идентификатор", "ID клиента",
    "Уникальный идентификатор", "Уникальный обезличенный идентификатор",
])
def test_first_snapshot_without_directory(api, header):
    client, sessions = api
    file = snapshot(header=header)
    assert upload(client, "snapshots", file, preview=True).json()["created"] == 1
    with sessions() as db:
        assert db.scalar(select(Client)) is None
    report = upload(client, "snapshots", file).json()
    assert report["created"] == 1
    assert upload(client, "snapshots", file).status_code == 409
    second = upload(client, "snapshots", snapshot(total=None, missing=3), day="2026-05-20").json()
    assert second["changes"][0]["before_missing_documents"] == 6
    selection = {"period": "2026-Q1", "snapshot_ids": [second["changes"][0]["snapshot_id"]]}
    assert client.post("/api/call-lists", json=selection).status_code == 422
    assert client.post("/api/call-lists", json={**selection, "threshold": 2}).status_code == 201
    with sessions() as db:
        person = db.scalars(select(Client)).one()
        assert person.kcr_code == "ID:001" and person.inn == ""
        assert sorted(s.missing_percent for s in person.snapshots) == [3, 6]


def test_separate_real_and_anonymous_history(api):
    client, sessions = api
    assert upload(client, "clients", xlsx(CLIENT_HEADER, ("001", "0000000001", "Тест"))).status_code == 200
    assert upload(client, "snapshots", snapshot(header="Код КЦР", missing=9)).status_code == 200
    assert upload(client, "snapshots", snapshot()).status_code == 200
    assert upload(client, "clients", xlsx(CLIENT_HEADER, ("ID:001", "0000000002", "Тест"))).status_code == 422
    with sessions() as db:
        assert {c.kcr_code: c.snapshots[0].missing_documents for c in db.scalars(select(Client))} == {
            "001": 9, "ID:001": 6,
        }


def test_invalid_files_leave_no_cards(api):
    client, sessions = api
    header = ("Идентификатор", *SNAPSHOT_HEADER[1:])
    for file in (
        snapshot(""), snapshot("a" * 62), snapshot(total=None), snapshot(missing=101),
        xlsx(header, ("A", 10, 2), ("A", 10, 3)),
        xlsx((*header, "Код КЦР"), ("A", 10, 2, "B")),
        xlsx((*header, "ИНН"), ("A", 10, 2, "0000000001")),
    ):
        assert upload(client, "snapshots", file).status_code == 422
    with sessions() as db:
        assert db.scalar(select(Client)) is None
        assert db.scalar(select(DocumentSnapshot)) is None


def test_mixed_rows_only_create_valid_cards(api):
    client, sessions = api
    file = xlsx(("Идентификатор", *SNAPSHOT_HEADER[1:]), ("A", 10, 2), ("B", 10, 12))
    result = upload(client, "snapshots", file).json()
    assert result["status"] == "PARTIAL" and result["error_count"] == 1
    with sessions() as db:
        assert db.scalars(select(Client.kcr_code)).all() == ["ID:A"]


def test_existing_real_prefix_is_protected(api):
    client, sessions = api
    real = xlsx(CLIENT_HEADER, ("ID:001", "0000000001", "Тест"))
    assert upload(client, "clients", real).status_code == 200
    assert upload(client, "snapshots", snapshot()).status_code == 422
    with sessions() as db:
        assert db.scalar(select(DocumentSnapshot)) is None


@pytest.mark.parametrize("with_list", [False, True])
def test_anonymous_export_with_optional_list(api, with_list):
    client, sessions = api
    if with_list:
        assert upload(client, "clients", xlsx((None,), ("A",), ("B",))).json()["created"] == 2
    header = ("Уникальны обезличинный идентификатор", "код СЦ", "Наименование организации",
              "документов всего", "Всего не отправлено документов")
    file = xlsx(header, ("A", None, None, 20, 2))
    assert upload(client, "snapshots", file).json()["created"] == 1
    assert upload(client, "snapshots", xlsx(header, ("C", None, "Тест", 20, 2))).status_code == 422
    with sessions() as db:
        assert len(db.scalars(select(Client)).all()) == (2 if with_list else 1)
        assert db.scalars(select(DocumentSnapshot)).one().client.kcr_code == "ID:A"
