"""Plan and save validated import rows, independent of the Excel reader."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Client, DocumentSnapshot, ImportBatch, ImportReport
from reporting_periods import period_forms
from .validation import ANON_PREFIX, ImportRow, anonymous_values, client_values, flag_duplicates, snapshot_values

CLIENT_LABELS = {
    "inn": "ИНН",
    "kpp": "КПП",
    "organization_name": "Название организации",
    "client_type": "Тип клиента",
    "connection_date": "Дата подключения",
    "is_do_not_work": "Не включать в работу",
}


@dataclass
class PendingRow:
    change: dict
    record: Client | DocumentSnapshot
    updates: dict = field(default_factory=dict)
    snapshot_client: Client | None = None


@dataclass
class ImportPlan:
    rows: list[ImportRow]
    pending: list[PendingRow] = field(default_factory=list)
    unchanged: int = 0
    message: str | None = None
    conflict: bool = False

    def report(self, status: str) -> dict:
        changes = [row.change for row in self.pending]
        created = sum(change["action"] == "created" for change in changes)
        errors = [row.error_detail() for row in self.rows if row.errors]
        return {
            "status": status,
            "count": len(self.rows),
            "created": created,
            "updated": len(changes) - created,
            "unchanged": self.unchanged,
            "error_count": len(errors),
            "errors": errors,
            "changes": changes,
            "message": self.message,
        }


def plan_import(db: Session, rows: list[ImportRow], *, lock: bool,
                period: str | None = None, snapshot_date: date | None = None) -> ImportPlan:
    duplicate = flag_duplicates(rows)
    plan = ImportPlan(rows)
    codes = {row.code for row in rows if row.code}
    query = select(Client).where(Client.kcr_code.in_(codes)).order_by(Client.id)
    if lock:
        query = query.with_for_update()
    clients = {client.kcr_code: client for client in db.scalars(query)}

    for row in rows:
        existing = clients.get(row.code)
        if existing and existing.kcr_code.startswith(ANON_PREFIX) and row.anonymous != (existing.inn == ""):
            row.errors.append("Код уже используется в другом формате. Проверьте столбец идентификатора.")
    if period is None:
        plan_clients(plan, clients)
    else:
        plan_snapshots(db, plan, clients, period, snapshot_date)

    if duplicate:
        key = "идентификатор" if rows[0].anonymous else "код КЦР"
        plan.message = f"В файле повторяется {key}. Исправьте дубли и загрузите файл повторно."
        plan.conflict = False
    if plan.message:
        plan.pending.clear()
        plan.unchanged = 0
    elif not plan.pending and any(row.errors for row in rows):
        plan.message = "В файле нет строк, которые можно сохранить."
    return plan


def plan_clients(plan: ImportPlan, clients: dict[str, Client]) -> None:
    for row in plan.rows:
        values = client_values(row)
        if row.errors:
            continue
        client = clients.get(row.code)
        updates = {key: value for key, value in values.items()
                   if client is None or getattr(client, key) != value}
        if client is not None and not updates:
            plan.unchanged += 1
            continue
        change = {
            "row": row.number,
            "kcr_code": row.code,
            "client": values["organization_name"],
            "action": "created" if client is None else "updated",
            "fields": [
                {"field": CLIENT_LABELS[key], "before": getattr(client, key, None), "after": value}
                for key, value in updates.items()
            ],
        }
        if client is None:
            plan.pending.append(PendingRow(change, Client(kcr_code=row.code, **values)))
        else:
            plan.pending.append(PendingRow(change, client, updates))


def plan_snapshots(db: Session, plan: ImportPlan, clients: dict[str, Client],
                   period: str, snapshot_date: date) -> None:
    periods = period_forms(period)
    history = defaultdict(list)
    snapshots = db.scalars(
        select(DocumentSnapshot)
        .where(DocumentSnapshot.client_id.in_([client.id for client in clients.values()]),
               (DocumentSnapshot.snapshot_date <= snapshot_date)
               | DocumentSnapshot.reporting_period.in_(periods))
        .order_by(DocumentSnapshot.snapshot_date, DocumentSnapshot.id)
    )
    for snapshot in snapshots:
        history[snapshot.client_id].append(snapshot)

    for row in plan.rows:
        client = clients.get(row.code)
        saved = history[client.id] if client else ()
        previous = next((item for item in reversed(saved) if item.snapshot_date <= snapshot_date), None)
        baseline = next((item for item in saved if item.reporting_period in periods), None)
        repeated = any(item.reporting_period in periods and item.snapshot_date == snapshot_date
                       for item in saved)
        total, missing = snapshot_values(row, known=client is not None or row.anonymous,
                                        has_total=(baseline is not None
                                                   and baseline.snapshot_date < snapshot_date
                                                   and baseline.total_documents is not None))
        if repeated:
            row.errors.append("Срез для этого клиента, периода и даты уже сохранён")
            plan.conflict = True
        if not row.errors and baseline is not None and baseline.total_documents is not None:
            if snapshot_date < baseline.snapshot_date and total != baseline.total_documents:
                row.errors.append("Для более раннего среза укажите закреплённое количество "
                                  f"документов за период: {baseline.total_documents}")
            elif missing is not None and missing > baseline.total_documents:
                row.errors.append("Непереданных документов больше общего количества за период")
        if row.errors:
            continue

        if client is None:
            client = Client(kcr_code=row.code, **anonymous_values(row.code))
        change = {
            "row": row.number,
            "kcr_code": row.code,
            "client": client.organization_name,
            "action": "created" if previous is None else "updated",
            "previous_snapshot_date": previous.snapshot_date if previous else None,
            "before_missing_documents": previous.missing_documents if previous else None,
            "after_missing_documents": missing,
        }
        snapshot = DocumentSnapshot(
            client_id=client.id, reporting_period=period, snapshot_date=snapshot_date,
            total_documents=total, missing_documents=missing,
        )
        if client.id is None:
            snapshot.client = client
        plan.pending.append(PendingRow(change, snapshot, snapshot_client=client))

    if plan.conflict:
        plan.message = "Срез на эту дату уже сохранён. Проверьте период и дату."


def save_import(db: Session, plan: ImportPlan, *, kind: str, filename: str,
                recalculate, present_snapshot, metadata: dict) -> dict:
    if not plan.pending:
        return plan.report("UNCHANGED")
    batch = ImportBatch(
        file_name=filename[:255], import_type=kind.upper(),
        status="PARTIAL" if any(row.errors for row in plan.rows) else "OK",
        created_count=(len(plan.pending) if kind == "snapshots" else
                       sum(row.change["action"] == "created" for row in plan.pending)),
        error_count=sum(bool(row.errors) for row in plan.rows),
    )
    db.add(batch)
    db.flush()
    for pending in plan.pending:
        if kind == "snapshots":
            pending.record.import_batch_id = batch.id
        for key, value in pending.updates.items():
            setattr(pending.record, key, value)
        db.add(pending.record)
    db.flush()

    recalculated = 0
    if kind == "snapshots":
        for pending in plan.pending:
            recalculate(db, pending.record.client_id)
            pending.change.update(present_snapshot(pending.record, pending.snapshot_client))
            recalculated += 1
    else:
        for pending in plan.pending:
            if "connection_date" in pending.updates:
                recalculate(db, pending.record.id)

    report = plan.report(batch.status)
    report["batch_id"] = batch.id
    if kind == "snapshots":
        report["recalculated_clients"] = recalculated
    db.add(ImportReport(batch_id=batch.id, metadata_json=metadata, report_json=jsonable_encoder(report)))
    db.commit()
    return report
