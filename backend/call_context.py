"""Read the most recent call per client for list eligibility and display."""
from collections.abc import Collection

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from models import Communication


def last_calls(db: Session, client_ids: Collection[int] | None = None) -> dict:
    query = select(
        Communication.client_id, Communication.created_at, Communication.promised_date,
        func.row_number().over(
            partition_by=Communication.client_id,
            order_by=(Communication.created_at.desc(), Communication.id.desc()),
        ).label("position"),
    ).where(Communication.contact_type == "звонок")
    if client_ids is not None:
        query = query.where(Communication.client_id.in_(client_ids))
    ranked = query.subquery()
    rows = db.execute(select(ranked).where(ranked.c.position == 1))
    return {row.client_id: {"date": row.created_at.date(), "promised_date": row.promised_date}
            for row in rows}
