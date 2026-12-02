"""HTTP adapter for previewing and confirming client and snapshot imports."""
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from db import SessionLocal
from .service import period_forms, plan_import, save_import
from .validation import ImportValidationError, read_workbook

MAX_FILE_SIZE = 10 * 1024 * 1024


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

        try:
            return save_import(db, plan, kind=kind, filename=filename,
                               recalculate=recalculate, present_snapshot=present_snapshot)
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(409, detail="Данные изменились во время импорта. Повторите предпросмотр.") from exc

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
