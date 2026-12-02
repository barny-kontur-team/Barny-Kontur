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

from db import Base
from dynamics.router import get_db as dynamics_db
from importer.router import get_db
from main import app
from models import Client, DocumentSnapshot, ImportBatch, WorkCycle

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

    def override():
        with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = override
    app.dependency_overrides[dynamics_db] = override
    try:
        with TestClient(app) as client:
            yield client, sessions
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(dynamics_db, None)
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
    assert result["client_types"] == ["VIP", "Новичок", "Хронический"]
    assert result["dynamics_code"] == "DECREASING"

    entry = client.get("/api/clients").json()["clients"][0]
    assert entry["client_types"] == result["client_types"]
    assert entry["last"]["dynamics_name"] == "Уменьшается"
    assert entry["last"]["period"] == "2026-Q2"

    zero = xlsx(SNAPSHOT_HEADER, ("1000001", None, 0))
    assert upload(client, "snapshots", zero, day="2026-08-20", period="2026-Q2").status_code == 200
    history = client.get(f'/api/clients/{entry["id"]}/dynamics').json()
    assert history["client_types"] == ["VIP"]
    latest = history["history"][-1]
    assert latest["is_novice"] is True
    assert latest["show_novice_badge"] is False
    assert latest["dynamics_code"] == "ALL_TRANSFERRED"
