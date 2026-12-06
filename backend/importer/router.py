"""HTTP adapter for previewing and confirming client and snapshot imports."""
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from db import SessionLocal
from models import ImportBatch, ImportReport
from reporting_periods import period_forms
from .service import plan_import, save_import
from .validation import ImportValidationError, read_workbook

MAX_FILE_SIZE = 10 * 1024 * 1024
MOSCOW_TIME = timezone(timedelta(hours=3))


def get_db():
    with SessionLocal() as db:
        yield db


def rejected(message: str, *, row: int | None = None, sheets: tuple[str, ...] = ()) -> dict:
    return {
        "status": "REJECTED", "count": 0, "created": 0, "updated": 0, "unchanged": 0,
        "error_count": 0, "changes": [], "message": message, "sheets": list(sheets),
        "errors": [{"row": row, "kcr_code": None, "reason": message}] if row else [],
    }


def create_router(recalculate, present_snapshot) -> APIRouter:
    router = APIRouter(tags=["importer"])

    def process(content, filename, kind, preview, sheet_name, db, period=None, snapshot_date=None):
        try:
            if len(content) > MAX_FILE_SIZE:
                raise ImportValidationError("Размер Excel-файла превышает 10 МБ.")
            if period is not None and not period_forms(period):
                raise ImportValidationError("Неизвестный формат отчётного периода.")
            if snapshot_date is not None and snapshot_date > datetime.now(MOSCOW_TIME).date():
                raise ImportValidationError("Дата среза не может быть позже сегодняшней.")
            rows = read_workbook(content, kind, sheet_name)
        except ImportValidationError as exc:
            report = rejected(str(exc), row=exc.row, sheets=exc.sheets)
            if preview:
                return report
            raise HTTPException(422, detail=report) from exc

        plan = plan_import(db, rows, lock=not preview, period=period, snapshot_date=snapshot_date)
        if plan.message:
            report = plan.report("REJECTED")
            if preview:
                return report
            raise HTTPException(409 if plan.conflict else 422, detail=report)
        if preview:
            return plan.report("PREVIEW")

        metadata = {
            "name": filename[:255], "kind": kind, "sheet": sheet_name,
            "period": period or "", "date": snapshot_date.isoformat() if snapshot_date else "",
        }
        try:
            return save_import(db, plan, kind=kind, filename=filename,
                               recalculate=recalculate, present_snapshot=present_snapshot, metadata=metadata)
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(409, detail="Данные изменились во время импорта. Повторите предпросмотр.") from exc

    @router.get("/imports")
    def list_imports(db: Session = Depends(get_db)) -> dict:
        rows = db.execute(
            select(ImportBatch, ImportReport.metadata_json)
            .outerjoin(ImportReport, ImportReport.batch_id == ImportBatch.id)
            .order_by(ImportBatch.imported_at.desc(), ImportBatch.id.desc())
        )
        return {"batches": [{
            "id": batch.id, "name": batch.file_name, "status": batch.status,
            "imported_at": batch.imported_at, "error_count": batch.error_count,
            "period": metadata["period"] if metadata else "",
            "has_report": metadata is not None,
        } for batch, metadata in rows]}

    @router.get("/imports/{batch_id}")
    def import_details(batch_id: int, db: Session = Depends(get_db)) -> dict:
        saved = db.get(ImportReport, batch_id)
        if saved is None:
            raise HTTPException(404, "Подробный отчёт по этой загрузке недоступен.")
        return {"meta": saved.metadata_json, "report": saved.report_json}

    @router.post("/imports/clients")
    async def import_clients(file: UploadFile = File(...), preview: bool = Form(False),
                             sheet_name: str | None = Form(None), db: Session = Depends(get_db)) -> dict:
        content = await file.read(MAX_FILE_SIZE + 1)
        return await run_in_threadpool(process, content, file.filename or "clients.xlsx",
                                       "clients", preview, sheet_name, db)

    @router.post("/imports/snapshots")
    async def import_snapshots(file: UploadFile = File(...), reporting_period: str = Form(...),
                               snapshot_date: date = Form(...), preview: bool = Form(False),
                               sheet_name: str | None = Form(None), db: Session = Depends(get_db)) -> dict:
        content = await file.read(MAX_FILE_SIZE + 1)
        return await run_in_threadpool(process, content, file.filename or "snapshot.xlsx",
                                       "snapshots", preview, sheet_name, db,
                                       reporting_period.strip(), snapshot_date)

    return router
