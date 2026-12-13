"""Точка входа FastAPI и подключение модулей сервиса."""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from auth import require_admin, router as auth_router
from calls.router import router as calls_router
from ai.router import create_router as create_ai_router
from call_lists import router as call_lists_router
from config import settings
from db import check_db, init_db
from dynamics.router import router as dynamics_router
from dynamics.service import present, present_imported_snapshot, recalculate_client
from importer.router import create_router as create_importer_router


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()  # создаёт таблицы, если их нет
    yield


app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)

app.include_router(auth_router, prefix="/api")
app.include_router(create_importer_router(recalculate_client, present_imported_snapshot),
                   prefix="/api", dependencies=[Depends(require_admin)])
app.include_router(dynamics_router, prefix="/api")
app.include_router(calls_router, prefix="/api")
app.include_router(call_lists_router, prefix="/api")
app.include_router(create_ai_router(present), prefix="/api")


@app.get("/health")
def health() -> dict:
    """Проверка «сервер жив» + пинг базы."""
    return {"status": "ok", "db": check_db()}
