"""Persist model B per snapshot; existing snapshot rows are never deleted/replaced."""
from datetime import date
from sqlalchemy import select
from sqlalchemy.orm import Session
from models import Client as DbClient, DocumentSnapshot, WorkCycle
from .features import Client, FeatureCalculator, RawSlice, NO_PREVIOUS, ALL_PASSED, FIRST_TIME, DECREASING, NOT_DECREASING, RECURRED, NOVICE, CHRONIC

TO_CODE = {NO_PREVIOUS:"NO_COMPARISON", ALL_PASSED:"ALL_TRANSFERRED", FIRST_TIME:"FIRST_APPEARED", DECREASING:"DECREASING", NOT_DECREASING:"FLAT_OR_GROWING", RECURRED:"REAPPEARED"}
TO_NAME = {v:k for k,v in TO_CODE.items()}

def period_for_model(p: str) -> str:
    if "-Q" in p:
        year, q = p.split("-Q")
        return f"{('I','II','III','IV')[int(q)-1]} кв. {year}"
    return p

def recalculate_client(db: Session, client_id: int) -> int:
    client = db.get(DbClient, client_id)
    if client is None:
        raise ValueError(f"Клиент {client_id} не найден")
    snapshots = list(db.scalars(select(DocumentSnapshot).where(DocumentSnapshot.client_id == client_id).order_by(DocumentSnapshot.snapshot_date, DocumentSnapshot.id)))
    cycle = db.scalar(select(WorkCycle).where(WorkCycle.client_id == client_id, WorkCycle.closed_at.is_(None)).order_by(WorkCycle.id.desc()))
    stage = cycle.stage if cycle else None
    model_client = Client(code=client.kcr_code, connect_date=client.connection_date, do_not_call=bool(client.is_do_not_work), stage=stage)
    calculator = FeatureCalculator({client.kcr_code: model_client})
    raw = []
    for s in snapshots:
        raw.append(RawSlice(slice_id=str(s.id), period=period_for_model(s.reporting_period), slice_date=s.snapshot_date, code=client.kcr_code, total=s.total_documents, not_transferred=s.missing_documents, stage=stage))
    result = calculator.process(raw)
    for s, r in zip(snapshots, result):
        s.dynamics_code = TO_CODE[r.change]
        s.is_novice = r.is_novice  # independent client attribute; UI badge when missing > 0
        s.is_chronic = r.is_chronic
        s.missing_percent = round(100 * r.not_transferred / r.total_ref, 6) if r.total_ref else None
    client.first_appearance_date = snapshots[0].snapshot_date if snapshots else None
    db.flush()
    return len(result)

def show_novice_badge(snapshot: DocumentSnapshot) -> bool:
    return bool(snapshot.is_novice and snapshot.missing_documents > 0)


def _effective_chronic(snapshot: DocumentSnapshot) -> bool:
    # Old snapshots may still have both flags stored.
    return bool(snapshot.is_chronic and not snapshot.is_novice)


def client_types(client: DbClient, snapshot: DocumentSnapshot | None) -> list[str]:
    types = []
    if (client.client_type or "").strip().casefold() == "vip":
        types.append("VIP")
    if snapshot is not None:
        if show_novice_badge(snapshot):
            types.append(NOVICE)
        elif _effective_chronic(snapshot):
            types.append(CHRONIC)
    return types


def present(s: DocumentSnapshot) -> dict:
    name = TO_NAME.get(s.dynamics_code, NO_PREVIOUS)
    novice_badge = show_novice_badge(s)
    chronic = _effective_chronic(s)
    # Legacy category for consumers of the original H-02 response.
    if s.dynamics_code == "NO_COMPARISON": category = "Нет сравнения"
    elif s.missing_percent is None: category = "Нет данных"
    elif chronic: category = CHRONIC
    elif novice_badge: category = NOVICE
    else: category = name
    return {
        "snapshot_id": s.id, "reporting_period": s.reporting_period,
        "snapshot_date": s.snapshot_date.isoformat(), "total_documents": s.total_documents,
        "missing_documents": s.missing_documents, "missing_percent": s.missing_percent,
        "dynamics_code": s.dynamics_code, "dynamics_name": name, "is_novice": s.is_novice,
        "show_novice_badge": novice_badge, "is_chronic": chronic, "category": category,
    }


def present_imported_snapshot(snapshot: DocumentSnapshot, client: DbClient) -> dict:
    details = present(snapshot)
    return {
        "snapshot_id": details["snapshot_id"],
        "dynamics_code": details["dynamics_code"],
        "dynamics_name": details["dynamics_name"],
        "category": details["category"],
        "client_types": client_types(client, snapshot),
    }
