"""Read-only assistant over an explicitly configured local model."""
import os
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from ipaddress import ip_address, ip_network
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from auth import Admin, SignedIn, get_db
from call_access import require_client_access
from call_context import last_calls
from models import CallList, CallListEntry, Client, DocumentSnapshot, WorkCycle
from reporting_periods import period_forms

from .criteria import explicit_search
from .providers import OllamaProvider, ProviderError
from .schemas import FILTER_FIELDS, ClientView, SnapshotView, apply_filter
from .search import parse_search
from .summary import build_facts, summarize_client

_LOCAL_NETWORKS = tuple(map(ip_network, (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7",
)))


class Question(BaseModel):
    query: str = Field(min_length=1, max_length=400)
    started_from: date | None = None
    started_to: date | None = None
    claim_status: str | None = Field(default=None, max_length=60)


class SummaryRequest(BaseModel):
    period: str | None = Field(default=None, pattern=r"^\d{4}-Q[1-4]$")


def local_provider():
    model = os.getenv("BARNY_OLLAMA_MODEL", "").strip()
    url = os.getenv("OLLAMA_BASE_URL", "").strip()
    if not model or model.lower().endswith("-cloud") or ":cloud" in model.lower():
        raise HTTPException(503, "Локальная модель не настроена.")
    try:
        target = urlsplit(url)
        address = ip_address("127.0.0.1" if target.hostname == "localhost" else target.hostname)
        if (target.scheme not in ("http", "https") or target.username is not None
                or target.path not in ("", "/") or target.query or target.fragment
                or not any(address in network for network in _LOCAL_NETWORKS)):
            raise ValueError("Ollama address must be inside the local network")
        host = f"[{address}]" if address.version == 6 else str(address)
        port = f":{target.port}" if target.port is not None else ""
    except ValueError as exc:
        raise HTTPException(503, "Укажите внутренний IP-адрес локальной модели.") from exc
    return OllamaProvider(model=model, base_url=f"{target.scheme}://{host}{port}", timeout=12,
                          local_only=True)


def client_views(db, clients, present_snapshot):
    if not clients:
        return []
    ids = [client.id for client in clients]
    calls = last_calls(db, ids)
    stages = dict(db.execute(select(WorkCycle.client_id, WorkCycle.stage).where(
        WorkCycle.client_id.in_(ids), WorkCycle.closed_at.is_(None)
    )).all())
    current = set(db.scalars(select(CallListEntry.snapshot_id).join(CallList).where(
        CallList.is_current.is_(True), CallListEntry.client_id.in_(ids)
    )))
    totals = {}
    snapshots = defaultdict(list)
    rows = db.scalars(select(DocumentSnapshot).where(DocumentSnapshot.client_id.in_(ids))
                      .order_by(DocumentSnapshot.snapshot_date, DocumentSnapshot.id))
    for row in rows:
        names = period_forms(row.reporting_period)
        period = names[0] if names else row.reporting_period
        key = (row.client_id, period)
        if row.total_documents is not None:
            totals.setdefault(key, row.total_documents)
        shown = present_snapshot(row)
        snapshots[row.client_id].append(SnapshotView(
            str(row.id), period, row.snapshot_date, row.missing_documents, totals.get(key),
            shown["dynamics_name"], bool(row.is_novice), shown["is_chronic"],
            shown["category"], row.id in current,
        ))
    return [ClientView(
        code=client.kcr_code, name=client.organization_name or client.kcr_code,
        client_type=client.client_type, connected_at=client.connection_date,
        do_not_call=client.is_do_not_work, stage=stages.get(client.id),
        last_call_date=calls.get(client.id, {}).get("date"),
        promised_date=calls.get(client.id, {}).get("promised_date"),
        snapshots=snapshots[client.id],
    ) for client in clients]


def create_router(present_snapshot):
    router = APIRouter(tags=["ai"])

    @router.post("/clients/{client_id}/summary")
    def client_summary(client_id: int, user: SignedIn, payload: SummaryRequest | None = None,
                       db: Session = Depends(get_db)) -> dict:
        require_client_access(db, user, client_id)
        client = db.get(Client, client_id)
        if client is None:
            raise HTTPException(404, "Клиент не найден.")
        view = client_views(db, [client], present_snapshot)[0]
        if payload and payload.period:
            view.snapshots = [row for row in view.snapshots if row.period == payload.period]
        view.snapshots = view.snapshots[-6:]
        if not view.snapshots and not view.last_call_date:
            return {"answer": "Нет данных для сводки.", "facts": build_facts(view)}
        try:
            answer = summarize_client(view, "Кратко опиши историю и изменение остатка.",
                                      local_provider(), omit_identifiers=True)
        except (ProviderError, TimeoutError, ValueError) as exc:
            raise HTTPException(503, "Локальный помощник не ответил. История доступна в карточке.") from exc
        if not answer:
            raise HTTPException(503, "Локальный помощник вернул пустой ответ.")
        return {"answer": answer, "facts": build_facts(view)}

    @router.post("/clients/search")
    def ai_search(payload: Question, _admin: Admin, db: Session = Depends(get_db)) -> dict:
        if not payload.query.strip():
            raise HTTPException(422, "Введите условия отбора.")
        result = explicit_search(db, payload)
        if result is not None:
            return result
        try:
            today = datetime.now(timezone(timedelta(hours=3))).date()
            plan = parse_search(payload.query, local_provider(), today=today)
        except (ProviderError, TimeoutError, ValueError) as exc:
            raise HTTPException(503, "Локальный помощник не смог подобрать фильтры.") from exc
        if plan.filter is None or plan.filter.is_empty():
            return {"conditions": [], "codes": [], "message": "Уточните критерии отбора."}
        clients = db.scalars(select(Client).order_by(Client.kcr_code)).all()
        found = apply_filter(client_views(db, clients, present_snapshot), plan.filter)
        conditions = []
        for name, label in FILTER_FIELDS.items():
            value = getattr(plan.filter, name)
            if value is None:
                continue
            if name == "share_last_gt":
                conditions.append(f"Доля на последнем срезе строго больше {value:g}%")
            else:
                shown = ("да" if value else "нет") if isinstance(value, bool) else value
                conditions.append(f"{label}: {shown}")
        return {"conditions": conditions, "codes": [client.code for client in found]}

    return router
