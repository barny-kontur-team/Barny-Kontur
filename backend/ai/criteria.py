"""Explicit database criteria for questions a model cannot infer reliably."""
import re
from datetime import datetime, time

from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Claim, Client, WorkCycle


def clarify(message, **options):
    return {"codes": [], "conditions": [], "message": message, **options}


def explicit_search(db: Session, request):
    text = " ".join(request.query.casefold().replace("ё", "е").split())
    claims = "претензи" in text and (
        "этап" not in text or re.search(r"закры|откры|активн|статус|погаш|заверш", text)
    )
    work = re.search(r"\b(?:взя\w*|приня\w*|забра\w*|брали|нача\w*)\b.{0,45}\bработ\w*"
                     r"|\bв работу (?:взя|приня|забра|брали)|\bначал\w* цикл", text)
    if (claims or work) and re.search(r"%|порог|процент|vip|вип|нович|хронич|перехват|не взя", text):
        return clarify("Уточните один критерий. Доступны начало цикла или статус претензии "
                       "без дополнительных условий.")
    if claims and work:
        return clarify("Разделите запрос на два поиска — по дате начала работы и по претензиям.")
    if claims:
        return claim_search(db, request.claim_status)
    if work:
        return cycle_search(db, request.started_from, request.started_to)
    if request.started_from or request.started_to or request.claim_status:
        return clarify("Уточните, нужен поиск по началу работы или по статусу претензии.")
    return None


def cycle_search(db, start, end):
    if not start or not end or start > end:
        return clarify("Укажите первую и последнюю даты включительно. Поиск учитывает начало "
                       "рабочего цикла, включая завершённые циклы. Перехват не начинает новый цикл.",
                       choose_dates=True)
    rows = db.execute(
        select(Client.kcr_code, WorkCycle.started_at, WorkCycle.stage, WorkCycle.closed_at)
        .join(WorkCycle, WorkCycle.client_id == Client.id)
        .where(WorkCycle.started_at.between(datetime.combine(start, time.min),
                                           datetime.combine(end, time.max)))
        .order_by(Client.kcr_code, WorkCycle.started_at.desc(), WorkCycle.id.desc())
    )
    details = {}
    for code, started, stage, closed in rows:
        state = "завершён" if closed else "в работе"
        details.setdefault(code, []).append(f"{started:%d.%m.%Y} — {stage} ({state})")
    return {"codes": list(details), "details": details,
            "conditions": [f"Начало цикла с {start:%d.%m.%Y} по {end:%d.%m.%Y} включительно",
                           "Показан последний сохранённый этап каждого найденного цикла"]}


def claim_search(db, status):
    statuses = sorted(s for s in db.scalars(select(Claim.status).distinct()) if s.strip())
    if not statuses:
        return clarify("В базе нет сохранённых статусов претензий. Демо-записи карточки "
                       "не сохраняются. По этапу клиента нельзя установить закрытие претензии.")
    if status not in statuses:
        return clarify("Выберите точный статус из базы. Правило закрытия не согласовано, "
                       "поэтому поиск учитывает только выбранный статус претензии.",
                       claim_statuses=statuses)
    codes = db.scalars(select(Client.kcr_code).join(Claim, Claim.client_id == Client.id)
                       .where(Claim.status == status).distinct().order_by(Client.kcr_code)).all()
    return {"codes": codes, "conditions": [f"Статус хотя бы одной претензии — «{status}»"]}
