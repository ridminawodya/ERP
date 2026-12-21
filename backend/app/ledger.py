"""Posting to the double-entry ledger.

Two independent layers guarantee that books balance:
  1. post_entry() refuses unbalanced input before touching the database;
  2. a deferred trigger in PostgreSQL re-checks every entry at COMMIT.
"""
import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.numbering import next_number

ZERO = Decimal("0")


class LedgerError(Exception):
    """A posting could not be made (unbalanced, missing account, closed period...)."""


def post_entry(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None,
    entry_date: dt.date,
    description: str,
    source_type: str,
    source_id: uuid.UUID,
    lines: list[dict],  # {"account_code", "debit", "credit", optional "partner_id", "memo"}
) -> dict:
    total_debit = sum((l.get("debit", ZERO) for l in lines), ZERO)
    total_credit = sum((l.get("credit", ZERO) for l in lines), ZERO)
    if total_debit != total_credit:
        raise LedgerError(f"Entry is unbalanced: debits {total_debit} vs credits {total_credit}")
    if total_debit <= 0:
        raise LedgerError("Entry has no value")
    if len(lines) < 2:
        raise LedgerError("An entry needs at least two lines")

    closed = db.execute(
        text(
            "SELECT 1 FROM fiscal_periods WHERE tenant_id = :t AND is_closed "
            "AND :d BETWEEN start_date AND end_date"
        ),
        {"t": tenant_id, "d": entry_date},
    ).first()
    if closed:
        raise LedgerError(f"The fiscal period containing {entry_date} is closed")

    accounts = {
        r["code"]: r
        for r in db.execute(
            text("SELECT id, code, is_postable, is_active FROM accounts WHERE tenant_id = :t"),
            {"t": tenant_id},
        ).mappings()
    }
    for l in lines:
        acct = accounts.get(l["account_code"])
        if acct is None:
            raise LedgerError(f"Account {l['account_code']} is missing from the chart of accounts")
        if not acct["is_postable"] or not acct["is_active"]:
            raise LedgerError(f"Account {l['account_code']} cannot be posted to")

    currency = db.execute(
        text("SELECT base_currency FROM tenants WHERE id = :t"), {"t": tenant_id}
    ).scalar_one()

    entry_id = uuid.uuid4()
    entry_number = next_number(db, tenant_id, "JE")
    # UNIQUE (tenant_id, source_type, source_id) makes a second posting for the
    # same source document impossible, so replays can't double-post.
    db.execute(
        text(
            """
            INSERT INTO journal_entries
                (id, tenant_id, entry_number, entry_date, description, status,
                 source_type, source_id, created_by)
            VALUES
                (:id, :t, :num, :d, :desc, 'DRAFT', :st, :sid, :u)
            """
        ),
        {"id": entry_id, "t": tenant_id, "num": entry_number, "d": entry_date,
         "desc": description, "st": source_type, "sid": source_id, "u": user_id},
    )
    db.execute(
        text(
            """
            INSERT INTO journal_lines
                (tenant_id, entry_id, line_no, account_id, partner_id, debit, credit, currency, memo)
            VALUES
                (:t, :eid, :n, :acct, :partner, :debit, :credit, :cur, :memo)
            """
        ),
        [
            {"t": tenant_id, "eid": entry_id, "n": i, "acct": accounts[l["account_code"]]["id"],
             "partner": l.get("partner_id"), "debit": l.get("debit", ZERO),
             "credit": l.get("credit", ZERO), "cur": currency, "memo": l.get("memo")}
            for i, l in enumerate(lines, start=1)
        ],
    )
    # Lines can only be added while an entry is a DRAFT. Posting locks it for good.
    db.execute(
        text("UPDATE journal_entries SET status = 'POSTED', posted_by = :u, posted_at = now() WHERE id = :id"),
        {"id": entry_id, "u": user_id},
    )
    return {"id": entry_id, "entry_number": entry_number, "total": total_debit}
