"""Gap-free, per-tenant, per-year document numbers: PO-2026-00001."""
import datetime as dt
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session


def next_number(db: Session, tenant_id: uuid.UUID, doc_type: str) -> str:
    """Runs inside the caller's transaction. If the transaction rolls back, the
    number is NOT consumed, so there are never gaps. (The cost: concurrent
    creations of the same document type for one tenant take turns.)"""
    year = dt.date.today().year
    n = db.execute(
        text(
            """
            INSERT INTO number_sequences (tenant_id, doc_type, year, last_value)
            VALUES (:t, :d, :y, 1)
            ON CONFLICT (tenant_id, doc_type, year)
            DO UPDATE SET last_value = number_sequences.last_value + 1
            RETURNING last_value
            """
        ),
        {"t": tenant_id, "d": doc_type, "y": year},
    ).scalar_one()
    return f"{doc_type}-{year}-{n:05d}"
