"""ИИ-помощник: сводка по клиенту и выборка по запросу словами. Только чтение.

Спринт 4: помощник — инструмент администратора (выборка клиентов),
эндпоинты требуют входа и роль ADMIN (T-08). Модель — за заменяемым
интерфейсом; для выборки ИИ подбирает условия фильтра, клиентов
отбирает код.
"""
from fastapi import APIRouter, Depends, HTTPException

from auth.deps import require_admin

router = APIRouter(tags=["ai"])


@router.post("/clients/{client_id}/summary")
def client_summary(client_id: int, _: object = Depends(require_admin)) -> None:
    """Сводка по клиенту перед звонком (только чтение)."""
    raise HTTPException(status_code=501, detail="ИИ-модуль в разработке (спринт 3)")


@router.post("/clients/search")
def ai_search(_: object = Depends(require_admin)) -> None:
    """Выборка по запросу словами: ИИ возвращает условия фильтра, отбор делает код."""
    raise HTTPException(status_code=501, detail="ИИ-модуль в разработке (спринт 3)")
