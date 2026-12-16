"""Read-only views of the ledger."""
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import CurrentUser, require_permission

router = APIRouter(prefix="/finance", tags=["finance"])


def _plain(row) -> dict:
    return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in dict(row).items()}


@router.get("/journal-entries")
def list_journal_entries(
    source_type: str | None = Query(default=None, examples=["GoodsReceipt"]),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(require_permission("finance.journal.read")),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        text(
            """
            SELECT je.id, je.entry_number, je.entry_date, je.description, je.status,
                   je.source_type, je.source_id,
                   (SELECT SUM(debit) FROM journal_lines jl WHERE jl.entry_id = je.id) AS total
            FROM journal_entries je
            WHERE je.tenant_id = :t
              AND (CAST(:st AS text) IS NULL OR je.source_type = CAST(:st AS text))
            ORDER BY je.created_at DESC, je.entry_number DESC
            LIMIT :limit OFFSET :offset
            """
        ),
        {"t": user.tenant_id, "st": source_type, "limit": limit, "offset": offset},
    ).mappings().all()
    return [_plain(r) for r in rows]


@router.get("/journal-entries/{entry_id}")
def get_journal_entry(
    entry_id: uuid.UUID,
    user: CurrentUser = Depends(require_permission("finance.journal.read")),
    db: Session = Depends(get_db),
):
    head = db.execute(
        text(
            "SELECT id, entry_number, entry_date, description, status, source_type, source_id, posted_at "
            "FROM journal_entries WHERE id = :id AND tenant_id = :t"
        ),
        {"id": entry_id, "t": user.tenant_id},
    ).mappings().first()
    if head is None:
        raise HTTPException(status_code=404, detail="Journal entry not found")
    lines = db.execute(
        text(
            """
            SELECT jl.line_no, a.code AS account_code, a.name AS account_name,
                   jl.debit, jl.credit, pt.code AS partner_code, jl.memo
            FROM journal_lines jl
            JOIN accounts a ON a.id = jl.account_id
            LEFT JOIN partners pt ON pt.id = jl.partner_id
            WHERE jl.entry_id = :id AND jl.tenant_id = :t
            ORDER BY jl.line_no
            """
        ),
        {"id": entry_id, "t": user.tenant_id},
    ).mappings().all()
    return {**_plain(head), "lines": [_plain(l) for l in lines]}


@router.get("/trial-balance")
def trial_balance(
    user: CurrentUser = Depends(require_permission("finance.journal.read")),
    db: Session = Depends(get_db),
):
    """Total debits and credits per account. In a healthy ledger they are equal."""
    rows = db.execute(
        text(
            """
            SELECT a.code, a.name, a.type,
                   COALESCE(SUM(x.debit), 0)  AS debit,
                   COALESCE(SUM(x.credit), 0) AS credit,
                   COALESCE(SUM(x.debit - x.credit), 0) AS balance
            FROM accounts a
            LEFT JOIN (
                SELECT jl.account_id, jl.debit, jl.credit
                FROM journal_lines jl
                JOIN journal_entries je ON je.id = jl.entry_id
                WHERE jl.tenant_id = :t AND je.status IN ('POSTED', 'REVERSED')
            ) x ON x.account_id = a.id
            WHERE a.tenant_id = :t
            GROUP BY a.id, a.code, a.name, a.type
            ORDER BY a.code
            """
        ),
        {"t": user.tenant_id},
    ).mappings().all()
    total_debit = sum((r["debit"] for r in rows), Decimal("0"))
    total_credit = sum((r["credit"] for r in rows), Decimal("0"))
    return {
        "accounts": [_plain(r) for r in rows],
        "total_debit": str(total_debit),
        "total_credit": str(total_credit),
        "balanced": total_debit == total_credit,
    }
