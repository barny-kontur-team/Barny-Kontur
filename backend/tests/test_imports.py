"""API acceptance for preview, confirmation and per-client import results."""
from datetime import datetime
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from auth import get_db as auth_db
from tests.credentials import add_admin, fixture_password_hash, sign_in
from call_lists import get_db as call_lists_db
from calls.router import get_db as calls_db
from db import Base
from dynamics.router import get_db as dynamics_db
from importer.router import get_db
from main import app
from models import AppUser, Client, DocumentSnapshot, ImportBatch, WorkCycle

FIXTURES = Path(__file__).resolve().parents[2] / "data/test/h02"
GOOD = FIXTURES / "01_Корректные_импорты"
BAD = FIXTURES / "02_Ошибочные_импорты"
CLIENT_HEADER = ("Код КЦР", "ИНН", "Название организации")
SNAPSHOT_HEADER = ("Код КЦР", "Документов всего", "Не передано документов")


@pytest.fixture
def api():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as db:
        add_admin(db)

    def override():
        with sessions() as db:
            yield db

    dependencies = (get_db, dynamics_db, call_lists_db, calls_db, auth_db)
    app.dependency_overrides.update(dict.fromkeys(dependencies, override))
    try:
        with TestClient(app) as client:
            sign_in(client, "admin")
            yield client, sessions
    finally:
        for dependency in dependencies:
            app.dependency_overrides.pop(dependency, None)
        engine.dispose()


def xlsx(*rows):
    workbook = Workbook()
    for row in rows:
        workbook.active.append(row)
    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()
    return buffer.getvalue()


def upload(client, kind, source, *, preview=False, day="2026-04-20", period="2026-Q1", sheet=None):
    filename, content = (source.name, source.read_bytes()) if isinstance(source, Path) else ("test.xlsx", source)
    form = {"preview": str(preview).lower()}
    if kind == "snapshots":
        form.update(reporting_period=period, snapshot_date=day)
    if sheet:
        form["sheet_name"] = sheet
    return client.post("/api/imports/" + kind, data=form, files={"file": (filename, content)})


@pytest.mark.parametrize(("number", "reason", "rows"), [
    (1, "Повтор кода КЦР", [2, 3]),
    (2, "Пустой код КЦР", [2]),
    (3, "ИНН", [2]),
    (4, "Название организации", [2]),
    (5, "не найден", [2]),
    (6, "Повтор кода КЦР", [2, 3]),
    (7, "Документов всего", [2]),
    (8, "неотрицательное число", [2]),
    (9, "больше общего количества", [2]),
    (10, "неотрицательное число", [2]),
    (11, "неотрицательное число", [2]),
    (12, "Отсутствуют обязательные столбцы", [1]),
])
def test_h02_error_reports(api, number, reason, rows):
    client, sessions = api
    path = next(BAD.glob(f"E{number:02d}_*.xlsx"))
    kind = "clients" if number <= 4 else "snapshots"
    if kind == "snapshots":
        assert upload(client, "clients", next(GOOD.glob("00_*.xlsx"))).status_code == 200

    response = upload(client, kind, path, preview=True)
    assert response.status_code == 200
    report = response.json()
    assert report["status"] == "REJECTED"
    assert report["created"] == report["updated"] == 0
    assert [error["row"] for error in report["errors"]] == rows
    assert all(reason in error["reason"] for error in report["errors"])
    if number in (1, 6):
        assert [error["kcr_code"] for error in report["errors"]] == ["1000001", "1000001"]
    if number == 5:
        assert report["errors"][0]["kcr_code"] == "9999999"
    rejected = upload(client, kind, path)
    assert rejected.status_code == 422
    assert rejected.json()["detail"] == report
    with sessions() as db:
        assert db.scalar(select(func.count(DocumentSnapshot.id))) == 0
        assert db.scalar(select(func.count(ImportBatch.id))) == (1 if kind == "snapshots" else 0)


@pytest.mark.parametrize(("day", "total", "missing"), [
    ("2026-05-20", 200, 120),
    ("2026-03-20", 10, 3),
    ("2026-03-20", 200, 3),
])
def test_snapshot_cannot_break_fixed_quarter_total(api, day, total, missing):
    client, sessions = api
    code = "1000001"
    upload(client, "clients", xlsx(CLIENT_HEADER, (code, "7707083893", "Клиент")))
    assert upload(client, "snapshots", xlsx(SNAPSHOT_HEADER, (code, 100, 50))).status_code == 200
    before = client.get("/api/clients").json()
    source = xlsx(SNAPSHOT_HEADER, (code, total, missing))
    for preview in (True, False):
        response = upload(client, "snapshots", source, day=day, period="I кв. 2026", preview=preview)
        assert response.status_code == (200 if preview else 422)
        report = response.json() if preview else response.json()["detail"]
        assert report["status"] == "REJECTED"
        assert report["errors"][0]["row"] == 2
    assert client.get("/api/clients").json() == before
    with sessions() as db:
        assert db.scalar(select(func.count(DocumentSnapshot.id))) == 1


def test_quarter_total_with_valid_backfill_and_mixed_rows(api):
    client, _ = api
    first, second = "1000001", "1000002"
    upload(client, "clients", xlsx(CLIENT_HEADER, (first, "7707083893", "А"), (second, "7707083893", "Б")))
    upload(client, "snapshots", xlsx(SNAPSHOT_HEADER, (first, 100, 50), (second, 100, 20)))
    assert upload(client, "snapshots", xlsx(SNAPSHOT_HEADER, (first, 100, 60)), day="2026-03-20").status_code == 200
    source = xlsx(SNAPSHOT_HEADER, (first, 200, 120), (second, 200, 100))
    report = upload(client, "snapshots", source, day="2026-05-20").json()
    assert report["status"] == "PARTIAL"
    assert report["error_count"] == 1
    latest = {c["kcr_code"]: c["last"] for c in client.get("/api/clients").json()["clients"]}
    assert latest[first]["percent"] == 50
    assert latest[second]["percent"] == 100


def test_future_snapshot_is_rejected_before_writing(api):
    client, sessions = api
    assert upload(client, "clients", xlsx(CLIENT_HEADER, ("1000001", "7707083893", "Клиент"))).status_code == 200
    source = xlsx(SNAPSHOT_HEADER, ("1000001", 30, 10))
    future = {"day": "7777-06-07"}

    preview = upload(client, "snapshots", source, preview=True, **future)
    assert preview.status_code == 200
    assert preview.json()["status"] == "REJECTED"
    assert preview.json()["message"] == "Дата среза не может быть позже сегодняшней."

    confirmation = upload(client, "snapshots", source, **future)
    assert confirmation.status_code == 422
    assert confirmation.json()["detail"] == preview.json()
    with sessions() as db:
        assert db.scalar(select(func.count(DocumentSnapshot.id))) == 0
        assert db.scalar(select(func.count(ImportBatch.id))) == 1

    assert upload(client, "snapshots", source).status_code == 200
    with sessions() as db:
        assert db.scalar(select(func.count(DocumentSnapshot.id))) == 1


def test_two_anonymized_snapshots_preserve_history_and_reject_repeat(api):
    client, sessions = api
    clients = next(GOOD.glob("00_*.xlsx"))
    first = next(GOOD.glob("S001_*.xlsx"))
    second = next(GOOD.glob("S002_*.xlsx"))
    assert upload(client, "clients", clients).status_code == 200

    preview = upload(client, "snapshots", first, preview=True).json()
    assert (preview["created"], preview["updated"], preview["error_count"]) == (14, 0, 0)
    with sessions() as db:
        assert db.scalar(select(func.count(DocumentSnapshot.id))) == 0
        assert db.scalar(select(func.count(ImportBatch.id))) == 1

    saved_first = upload(client, "snapshots", first, period="I кв. 2026")
    assert saved_first.status_code == 200
    changes = {row["kcr_code"]: row for row in saved_first.json()["changes"]}
    assert changes["1000001"]["before_missing_documents"] is None
    assert changes["1000001"]["dynamics_code"] == "NO_COMPARISON"
    with sessions() as db:
        original = db.execute(select(
            DocumentSnapshot.id, DocumentSnapshot.total_documents, DocumentSnapshot.missing_documents,
        ).order_by(DocumentSnapshot.id)).all()

    preview = upload(client, "snapshots", second, preview=True, day="2026-05-18").json()
    assert (preview["created"], preview["updated"], preview["error_count"]) == (0, 14, 0)
    saved_second = upload(client, "snapshots", second, day="2026-05-18")
    assert saved_second.status_code == 200
    for row in saved_second.json()["changes"]:
        assert row["before_missing_documents"] == changes[row["kcr_code"]]["after_missing_documents"]
        assert row["previous_snapshot_date"] == "2026-04-20"
        assert row["dynamics_code"] != "NO_COMPARISON"

    repeated = upload(client, "snapshots", second, period="I кв. 2026", day="2026-05-18")
    assert repeated.status_code == 409
    assert repeated.json()["detail"]["error_count"] == 14
    assert repeated.json()["detail"]["errors"][0]["row"] == 2
    with sessions() as db:
        snapshots = db.scalars(select(DocumentSnapshot).order_by(DocumentSnapshot.id)).all()
        assert len(snapshots) == 28
        assert [(s.id, s.total_documents, s.missing_documents) for s in snapshots[:14]] == original
        for baseline, later in zip(snapshots[:14], snapshots[14:]):
            assert baseline.client_id == later.client_id
            assert later.total_documents is None
            if baseline.total_documents:
                assert later.missing_percent == pytest.approx(
                    100 * later.missing_documents / baseline.total_documents, abs=1e-6,
                )
            else:
                assert later.missing_percent is None
        assert db.scalar(select(func.count(ImportBatch.id))) == 3


def test_generated_clients_update_by_code_and_report_skipped_row(api):
    client, sessions = api
    first = xlsx(CLIENT_HEADER, ("1000001", "0012345678", "Тест 1"))
    assert upload(client, "clients", first).json()["created"] == 1
    second = xlsx(CLIENT_HEADER, ("1000001", "0012345678", "Тест 2"),
                  (), ("1000002", "0012345678", "Тест 3"), ("1000003", None, "Тест 4"))
    preview = upload(client, "clients", second, preview=True).json()
    assert (preview["created"], preview["updated"], preview["error_count"]) == (1, 1, 1)
    assert preview["changes"][0]["fields"] == [
        {"field": "Название организации", "before": "Тест 1", "after": "Тест 2"},
    ]
    assert preview["errors"] == [{"row": 5, "kcr_code": "1000003", "reason": "Пустое поле «ИНН»"}]
    with sessions() as db:
        assert db.scalar(select(Client.organization_name)) == "Тест 1"

    saved = upload(client, "clients", second).json()
    assert saved["status"] == "PARTIAL"
    assert saved["changes"] == preview["changes"]
    repeated = upload(client, "clients", xlsx(CLIENT_HEADER, ("1000001", "0012345678", "Тест 2")))
    assert repeated.json()["status"] == "UNCHANGED"
    assert repeated.json()["unchanged"] == 1
    with sessions() as db:
        assert db.scalar(select(func.count(Client.id))) == 2
        assert db.scalar(select(func.count(ImportBatch.id))) == 2


def test_generated_mixed_snapshot_and_missing_total_column(api):
    client, sessions = api
    clients = xlsx(CLIENT_HEADER, ("1000001", "0012345678", "Тест 1"), ("1000002", "0012345678", "Тест 2"))
    assert upload(client, "clients", clients).status_code == 200
    baseline = xlsx(SNAPSHOT_HEADER, ("1000001", 20, 10), (), ("9999999", 30, 2))
    response = upload(client, "snapshots", baseline)
    assert response.status_code == 200
    report = response.json()
    assert report["status"] == "PARTIAL"
    assert report["created"] == 1
    assert report["errors"] == [
        {"row": 4, "kcr_code": "9999999", "reason": "Клиент с таким кодом КЦР не найден"},
    ]

    repeat = xlsx(("Код КЦР", "Не передано документов"), ("1000001", 4), ("1000002", 2))
    response = upload(client, "snapshots", repeat, day="2026-05-18")
    assert response.status_code == 200
    report = response.json()
    assert (report["created"], report["updated"], report["error_count"]) == (0, 1, 1)
    assert report["errors"][0]["kcr_code"] == "1000002"
    assert report["changes"][0]["dynamics_code"] == "DECREASING"

    duplicate = xlsx(SNAPSHOT_HEADER, ("1000001", 20, 4), ("1000001", 20, 3), ("1000002", 10, 2))
    assert upload(client, "snapshots", duplicate, day="2026-05-19").status_code == 422
    with sessions() as db:
        assert db.execute(select(DocumentSnapshot.total_documents, DocumentSnapshot.missing_documents,
                                 DocumentSnapshot.missing_percent).order_by(DocumentSnapshot.id)).all() == [
            (20, 10, 50.0), (None, 4, 20.0),
        ]


def test_multisheet_file_requires_explicit_selection(api):
    client, _ = api
    workbook = Workbook()
    workbook.active.title = "Первый"
    second = workbook.create_sheet("Второй")
    for sheet, code in [(workbook.active, "1000001"), (second, "1000002")]:
        sheet.append(CLIENT_HEADER)
        sheet.append((code, "0012345678", "Тест"))
    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()
    response = upload(client, "clients", buffer.getvalue(), preview=True)
    assert response.json()["sheets"] == ["Первый", "Второй"]
    selected = upload(client, "clients", buffer.getvalue(), sheet="Второй")
    assert selected.status_code == 200
    assert [row["kcr_code"] for row in selected.json()["changes"]] == ["1000002"]


def test_imported_vip_and_calculated_types_coexist_with_snapshot_dynamics(api):
    client, sessions = api
    directory = xlsx(
        (*CLIENT_HEADER, "Тип клиента", "Дата подключения"),
        ("1000001", "0012345678", "Тест VIP", "VIP", "2026-04-01"),
    )
    assert upload(client, "clients", directory).status_code == 200
    entry = client.get("/api/clients").json()["clients"][0]
    assert entry["client_type"] == "VIP"
    assert entry["client_types"] == ["VIP"]
    assert entry["last"] is None

    first = xlsx(SNAPSHOT_HEADER, ("1000001", 20, 10))
    assert upload(client, "snapshots", first).status_code == 200
    with sessions.begin() as db:
        db.add(WorkCycle(client_id=entry["id"], stage="Первый звонок", started_at=datetime(2026, 4, 21)))

    second = xlsx(SNAPSHOT_HEADER, ("1000001", 20, 4))
    response = upload(client, "snapshots", second, day="2026-07-20", period="2026-Q2")
    assert response.status_code == 200
    result = response.json()["changes"][0]
    assert result["client_types"] == ["VIP", "Новичок"]
    with sessions.begin() as db:
        stored = db.get(DocumentSnapshot, result["snapshot_id"])
        assert stored.is_novice is True and stored.is_chronic is False
        stored.is_chronic = True  # legacy snapshot persisted before the rule change
    assert result["dynamics_code"] == "DECREASING"

    entry = client.get("/api/clients").json()["clients"][0]
    assert entry["client_types"] == result["client_types"]
    assert entry["last"]["dynamics_name"] == "Уменьшается"
    assert entry["last"]["period"] == "2026-Q2"
    assert entry["last"]["is_chronic"] is False

    zero = xlsx(SNAPSHOT_HEADER, ("1000001", None, 0))
    assert upload(client, "snapshots", zero, day="2026-08-20", period="2026-Q2").status_code == 200
    history = client.get(f'/api/clients/{entry["id"]}/dynamics').json()
    assert history["client_types"] == ["VIP"]
    latest = history["history"][-1]
    assert latest["is_novice"] is True
    assert latest["show_novice_badge"] is False
    assert latest["dynamics_code"] == "ALL_TRANSFERRED"


def test_review_workflow_persists_import_and_shared_call_lists(api):
    client, sessions = api
    with sessions.begin() as db:
        db.add_all(AppUser( full_name=f"Оператор {number}", login=f"operator{number}",
                          password_hash=fixture_password_hash(), role="OPERATOR", is_active=True)
                   for number in (1, 2, 3))

    assert upload(client, "clients", xlsx(
        CLIENT_HEADER,
        ("1000001", "0012345678", "Тест 1"),
        ("1000002", "0012345679", "Тест 2"),
    )).status_code == 200
    snapshot = upload(client, "snapshots", xlsx(
        SNAPSHOT_HEADER, ("1000001", 20, 4), ("1000002", 40, 4), ("9999999", 10, 5),
    )).json()
    assert snapshot["status"] == "PARTIAL"
    assert snapshot["error_count"] == 1
    batch_id = snapshot["batch_id"]
    assert client.get("/api/imports").json()["batches"][0]["id"] == batch_id
    saved = client.get(f"/api/imports/{batch_id}").json()
    assert saved["report"] == snapshot
    assert saved["meta"]["period"] == "2026-Q1"

    one, two = snapshot["changes"]
    assert client.get("/api/call-lists/current").json() == {"list": None}
    first = client.post("/api/call-lists", json={"period": "2026-Q1", "snapshot_ids": [one["snapshot_id"]]})
    assert first.status_code == 201, first.text
    first_id = first.json()["id"]
    scoped = f"?call_list_id={first_id}"
    customers = client.get("/api/clients" + scoped).json()["clients"]
    assert [item["kcr_code"] for item in customers] == ["1000001"]
    customer_id = customers[0]["id"]
    take_path = f"/api/clients/{customer_id}/take"
    operator_ids = {row["login"]: row["id"] for row in client.get("/api/users").json()["users"]}
    sign_in(client, "operator1")
    assert client.post(take_path + scoped, json={}).status_code == 200
    sign_in(client, "operator2")
    assert client.post(take_path + scoped, json={}).status_code == 409
    takeover = {"takeover": True, "expected_operator_id": operator_ids["operator1"]}
    assert client.post(take_path + scoped, json=takeover).status_code == 200
    sign_in(client, "operator3")
    assert client.post(take_path + scoped, json=takeover).status_code == 409
    assert client.get("/api/work" + scoped).json()["work"][0]["operator_id"] == operator_ids["operator2"]

    sign_in(client, "operator2")
    calls = f"/api/clients/{customer_id}/calls"
    assert client.post(calls + scoped, json={
        "promised_date": "2026-04-25", "called_at": "2026-04-21T12:00:00",
    }).status_code == 201
    sign_in(client, "admin")
    assert client.post("/api/call-lists", json={
        "period": "2026-Q1", "snapshot_ids": [one["snapshot_id"]],
    }).status_code == 422
    second = client.post("/api/call-lists", json={"period": "2026-Q1", "snapshot_ids": [two["snapshot_id"]]})
    assert second.status_code == 201, second.text
    second_id = second.json()["id"]
    assert client.get("/api/call-lists/current").json()["list"]["id"] == second_id
    publications = client.get("/api/call-lists").json()["lists"]
    assert [(item["id"], item["count"], item["current"]) for item in publications] == [
        (second_id, 1, True), (first_id, 1, False),
    ]
    archived = client.get(f"/api/call-lists/{first_id}").json()
    assert archived["current"] is False
    assert [item["kcr_code"] for item in archived["members"]] == ["1000001"]
    sign_in(client, "operator2")
    assert client.get("/api/clients" + scoped).status_code == 409
    assert client.get(calls + scoped).status_code == 409
    assert client.get(calls).status_code == 403
    sign_in(client, "admin")
    assert client.get(calls).json()["calls"][0]["promised_date"] == "2026-04-25"
    assert client.get(take_path.replace("/take", "/work")).json()["operator_id"] == operator_ids["operator2"]

    next_snapshot = upload(client, "snapshots", xlsx(
        SNAPSHOT_HEADER, ("1000001", None, 2),
    ), day="2026-05-20", period="I кв. 2026").json()
    saved_change = next_snapshot["changes"][0]
    assert client.post("/api/call-lists", json={
        "period": "2026-Q1", "snapshot_ids": [saved_change["snapshot_id"]],
    }).status_code == 201
    updated = client.get("/api/clients").json()["clients"][0]
    assert (updated["last"]["missing"], updated["last"]["total"], updated["last"]["percent"]) == (2, 20, 10.0)


def test_repeat_call_publication_uses_call_date_promised_date_and_remaining_documents(api):
    client, sessions = api
    with sessions.begin() as db:
        db.add(AppUser(full_name="Оператор", login="operator", password_hash=fixture_password_hash(),
                       role="OPERATOR", is_active=True))

    code = "DEMO-S6"
    assert upload(client, "clients", xlsx(CLIENT_HEADER, (code, "0012345678", "Тест"))).status_code == 200

    def publish_snapshot(day, remaining, period="2026-Q1"):
        snapshot = upload(client, "snapshots", xlsx(SNAPSHOT_HEADER, (code, 20, remaining)),
                          day=day, period=period)
        assert snapshot.status_code == 200, snapshot.text
        snapshot_id = snapshot.json()["changes"][0]["snapshot_id"]
        return client.post("/api/call-lists", json={"period": period, "snapshot_ids": [snapshot_id]})

    first = publish_snapshot("2026-04-20", 4)
    assert first.status_code == 201
    list_id = first.json()["id"]
    client_id = client.get(f"/api/call-lists/{list_id}").json()["members"][0]["client_id"]
    sign_in(client, "operator")
    client_path = f"/api/clients/{client_id}"
    assert client.post(f"{client_path}/take?call_list_id={list_id}", json={}).status_code == 200
    assert client.post(f"{client_path}/calls?call_list_id={list_id}", json={
        "promised_date": "2026-04-25", "called_at": "2026-04-22T12:00:00",
    }).status_code == 201
    sign_in(client, "admin")

    for day in ("2026-04-22", "2026-04-24"):
        rejected = publish_snapshot(day, 4)
        assert rejected.status_code == 422
        assert "после звонка и не раньше обещанного срока" in rejected.json()["detail"]
        assert client.get("/api/call-lists/current").json()["list"]["id"] == list_id

    assert publish_snapshot("2026-04-25", 4).status_code == 201
    cleared = publish_snapshot("2026-05-01", 0)
    assert cleared.status_code == 422
    assert "не подходит для обзвона" in cleared.json()["detail"]
    assert publish_snapshot("2026-07-20", 2, "2026-Q2").status_code == 201
    assert len(client.get(f"{client_path}/calls").json()["calls"]) == 1
