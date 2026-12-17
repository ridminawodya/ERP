"""Read-only views of the ledger: journal, trial balance, P&L, balance sheet."""
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.common import plain
from app.db import get_db
from app.deps import CurrentUser, require_permission

router = APIRouter(prefix="/finance", tags=["finance"])
ZERO = Decimal("0")


def _account_totals(db: Session, tenant_id) -> list[dict]:
    """Debits and credits per account from posted (and reversed) entries."""
    rows = db.execute(
        text(
            """
            SELECT a.code, a.name, a.type,
                   COALESCE(SUM(x.debit), 0)  AS debit,
                   COALESCE(SUM(x.credit), 0) AS credit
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
        {"t": tenant_id},
    ).mappings().all()
    return [dict(r) for r in rows]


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
    return [plain(r) for r in rows]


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
    return {**plain(head), "lines": [plain(l) for l in lines]}


@router.get("/trial-balance")
def trial_balance(
    user: CurrentUser = Depends(require_permission("finance.journal.read")),
    db: Session = Depends(get_db),
):
    """Total debits and credits per account. In a healthy ledger they are equal."""
    accounts = _account_totals(db, user.tenant_id)
    total_debit = sum((a["debit"] for a in accounts), ZERO)
    total_credit = sum((a["credit"] for a in accounts), ZERO)
    return {
        "accounts": [plain({**a, "balance": a["debit"] - a["credit"]}) for a in accounts],
        "total_debit": str(total_debit),
        "total_credit": str(total_credit),
        "balanced": total_debit == total_credit,
    }


def _side(accounts, kind, credit_normal: bool):
    rows = []
    for a in accounts:
        if a["type"] != kind or (a["debit"] == 0 and a["credit"] == 0):
            continue
        amount = a["credit"] - a["debit"] if credit_normal else a["debit"] - a["credit"]
        rows.append({"code": a["code"], "name": a["name"], "amount": amount})
    return rows


def _total(rows):
    return sum((r["amount"] for r in rows), ZERO)


def _plain_rows(rows):
    return [{**r, "amount": str(r["amount"])} for r in rows]


@router.get("/profit-and-loss")
def profit_and_loss(
    user: CurrentUser = Depends(require_permission("finance.journal.read")),
    db: Session = Depends(get_db),
):
    """Revenue minus expenses, from the ledger (all time)."""
    accounts = _account_totals(db, user.tenant_id)
    revenue = _side(accounts, "REVENUE", credit_normal=True)
    expenses = _side(accounts, "EXPENSE", credit_normal=False)
    total_revenue, total_expenses = _total(revenue), _total(expenses)
    net = total_revenue - total_expenses
    return {
        "revenue": _plain_rows(revenue), "total_revenue": str(total_revenue),
        "expenses": _plain_rows(expenses), "total_expenses": str(total_expenses),
        "gross_margin_pct": str(round(net / total_revenue * 100, 2)) if total_revenue else None,
        "net_income": str(net),
    }


@router.get("/balance-sheet")
def balance_sheet(
    user: CurrentUser = Depends(require_permission("finance.journal.read")),
    db: Session = Depends(get_db),
):
    """Assets = Liabilities + Equity. Profit to date is shown as current earnings."""
    accounts = _account_totals(db, user.tenant_id)
    assets = _side(accounts, "ASSET", credit_normal=False)
    liabilities = _side(accounts, "LIABILITY", credit_normal=True)
    equity = _side(accounts, "EQUITY", credit_normal=True)
    net_income = _total(_side(accounts, "REVENUE", True)) - _total(_side(accounts, "EXPENSE", False))
    equity_rows = equity + [{"code": "-", "name": "Current earnings", "amount": net_income}]
    total_assets, total_liabilities, total_equity = _total(assets), _total(liabilities), _total(equity_rows)
    return {
        "assets": _plain_rows(assets), "total_assets": str(total_assets),
        "liabilities": _plain_rows(liabilities), "total_liabilities": str(total_liabilities),
        "equity": _plain_rows(equity_rows), "total_equity": str(total_equity),
        "balanced": total_assets == total_liabilities + total_equity,
    }
