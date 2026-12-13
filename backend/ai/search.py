"""Функция 2: выборка клиентов по запросу словами для администратора.

Развилка гипотезы (Р-05): модель подбирает условия фильтра, клиентов отбирает
код. Модель не видит список клиентов и не может назвать «лишний» код.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from ai.providers import LLMProvider, ProviderError
from ai.schemas import (
    CHANGE_VALUES,
    FILTER_FIELDS,
    ClientFilter,
    ClientView,
    FilterError,
    apply_filter,
)

_FIELDS_TEXT = "\n".join(f"- {name}: {desc}" for name, desc in FILTER_FIELDS.items())
_CHANGES_TEXT = ", ".join(f"«{value}»" for value in CHANGE_VALUES)

SEARCH_SYSTEM_PROMPT = (
    "Ты превращаешь запрос администратора на русском языке в условия фильтра "
    "по клиентам. Ты НЕ выбираешь клиентов и НЕ называешь коды — это сделает код "
    "по твоим условиям.\n\n"
    "Верни ТОЛЬКО JSON вида:\n"
    '{"filter": { ... }, "explanation": "какие условия выбраны, одной фразой"}\n\n'
    "Доступные поля фильтра (другие использовать нельзя):\n"
    + _FIELDS_TEXT
    + "\n\nПравила:\n"
    "- Все условия внутри filter объединяются через И.\n"
    "- Даты — строка YYYY-MM-DD.\n"
    "- «Последний срез» — самый поздний срез клиента; «сейчас» — последний срез.\n"
    "- Раньше были непереданные документы → had_missing_before; за всё время → had_missing_ever.\n"
    "- last_call_before: подходит и клиент, которому вообще не звонили.\n"
    "- Добавляй только те условия, о которых прямо сказано в запросе.\n"
    "- share_last_gt — число в процентах: «больше 25%» → 25, а не 0.25.\n"
    "- stage: используй только эти названия, дословно: «Выявлены непереданные документы», "
    "«Первый звонок», «Повторная проверка», «Претензия».\n"
    "- Признак изменения принимает только значения: " + _CHANGES_TEXT + ".\n"
    '- Если запрос нельзя выразить этими полями, верни {"filter": null, '
    '"explanation": "причина"}.\n'
    "- Никакого текста вне JSON."
)

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


@dataclass
class SearchPlan:
    """Что вернула модель и что из этого применил код."""

    filter: ClientFilter | None
    explanation: str
    raw: str


def _extract_json(text: str) -> dict[str, Any]:
    cleaned = _FENCE.sub("", text.strip())
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise ProviderError(f"модель вернула не JSON: {text[:200]!r}") from exc
        try:
            data = json.loads(cleaned[start:end + 1])
        except json.JSONDecodeError as exc2:
            raise ProviderError(f"модель вернула битый JSON: {text[:200]!r}") from exc2
    if not isinstance(data, dict):
        raise ProviderError("ожидался JSON-объект")
    return data


def check_history(query: str, data: dict) -> dict | None:
    """Do not let today's positive balance serve as proof of a past one."""
    text = " ".join(query.casefold().replace("ё", "е").split())
    past = re.search(r"\b(ранее|раньше|прежде|были|прошл\w*|предыдущ\w*)\b", text)
    current = re.search(r"сейчас|теперь|сегодня|текущ|последн|на данный момент", text)
    missing = re.search(r"не\s*(?:переда|отправ|сда)|остат", text)
    if not (past and current and missing) or "за все время" in text:
        return data
    # A specific past period, negation or unsupported comparison needs clarification.
    if re.search(r"не был|отсутств|никогда|не имел|вчера|квартал|месяц|год|на предыдущем|на прошлом"
                 r"|vip|вип|нович|хронич|претензи|звон|работ|20\d\d|только|всегда", text):
        return None
    thresholds = re.findall(r"(?:более|больше|выше|свыше|превышает|>)\s*(\d+(?:[.,]\d+)?)\s*(?:%|процент)", text)
    if len(re.findall(r"\d+(?:[.,]\d+)?", text)) != 1:
        return None
    if len(thresholds) != 1 or re.search(r"не (?:более|больше|выше|превышает)", text):
        return None
    if set(data) - {"share_last_gt", "had_missing_ever", "had_missing_before"}:
        return None
    return {"had_missing_before": True, "share_last_gt": thresholds[0]}


def parse_search(query: str, provider: LLMProvider, *,
                 today: date | None = None, context: str | None = None) -> SearchPlan:
    """Запрос словами → условия фильтра. Клиентов выбирает вызывающий код."""
    today_text = (today or date.today()).isoformat()
    reference = ""
    if context:
        reference = (
            "\n\nСправочно (это НЕ условия запроса; применяй только если запрос прямо об этом):\n"
            + context
        )
    messages = [
        {"role": "system", "content": SEARCH_SYSTEM_PROMPT},
        {"role": "user", "content": f"Сегодня {today_text}.{reference}\n\nЗапрос: {query}"},
    ]
    raw = provider.chat(messages, temperature=0.0, max_tokens=500, json_mode=True)
    data = _extract_json(raw)

    explanation = str(data.get("explanation") or "").strip()
    filter_data = data.get("filter", "missing")
    if filter_data is None:
        return SearchPlan(filter=None, explanation=explanation or "запрос не выражается фильтром", raw=raw)
    if filter_data == "missing":
        raise ProviderError("в ответе нет поля filter")
    if isinstance(filter_data, dict):
        filter_data = check_history(query, filter_data)
        if filter_data is None:
            return SearchPlan(filter=None, explanation="Уточните прошлый период и текущую долю", raw=raw)
    try:
        flt = ClientFilter.from_dict(filter_data)
    except FilterError as exc:
        raise ProviderError(f"некорректный фильтр: {exc}") from exc
    return SearchPlan(filter=flt, explanation=explanation, raw=raw)


def search_clients(clients: list[ClientView], query: str, provider: LLMProvider, *,
                   today: date | None = None,
                   context: str | None = None) -> tuple[list[ClientView], SearchPlan]:
    """Полный путь: модель → условия → код → клиенты."""
    plan = parse_search(query, provider, today=today, context=context)
    if plan.filter is None:
        return [], plan
    return apply_filter(clients, plan.filter), plan
