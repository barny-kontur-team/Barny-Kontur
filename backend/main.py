"""Точка входа API: FastAPI, /health, модули importer, dynamics, calls, ai, auth.

Спринт 4: вход стал серверным — пользователь и роль определяются из
авторизованной сессии; права проверяются на сервере (T-08).
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from auth.router import router as auth_router
from calls.router import router as calls_router
from ai.router import router as ai_router
from config import settings
from db import check_db, init_db
from dynamics.router import router as dynamics_router
from importer.router import router as importer_router

VERSION = "0.4.0-sprint4"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()  # создаёт таблицы, если их нет
    yield


app = FastAPI(title=settings.app_name, version=VERSION, lifespan=lifespan)

app.include_router(auth_router, prefix="/api")
app.include_router(importer_router, prefix="/api")
app.include_router(dynamics_router, prefix="/api")
app.include_router(calls_router, prefix="/api")
app.include_router(ai_router, prefix="/api")


@app.get("/health")
def health() -> dict:
    """Проверка «сервер жив» + пинг базы."""
    return {"status": "ok", "db": check_db(), "version": VERSION}
