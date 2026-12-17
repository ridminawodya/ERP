"""Rules enforced by PostgreSQL itself, so they hold even if application code is wrong."""
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.helpers import make_product, make_warehouse


def journal(db, tenant_id, lines, status="DRAFT", source=None):
    entry_id = uuid.uuid4()
    db.execute(text("INSERT INTO journal_entries (id, tenant_id, entry_date, description, status, source_type, source_id) "
                    "VALUES (:i, :t, current_date, 'test', CAST(:s AS journal_status), :st, :si)"),
               {"i": entry_id, "t": tenant_id, "s": status, "st": source and source[0], "si": source and source[1]})
    for n, (code, debit, credit) in enumerate(lines, 1):
        db.execute(text("INSERT INTO journal_lines (tenant_id, entry_id, line_no, account_id, debit, credit, currency) "
                        "VALUES (:t, :e, :n, (SELECT id FROM accounts WHERE tenant_id = :t AND code = :c), :d, :cr, 'USD')"),
                   {"t": tenant_id, "e": entry_id, "n": n, "c": code, "d": debit, "cr": credit})
    return entry_id


def test_unbalanced_entry_is_rejected_at_commit(company, db):
    journal(db, company.tenant_id, [("1000", 100, 0), ("4000", 0, 90)])
    with pytest.raises(DBAPIError, match="unbalanced by 10"):
        db.commit()
    db.rollback()
    assert db.execute(text("SELECT count(*) FROM journal_entries WHERE tenant_id = :t"), {"t": company.tenant_id}).scalar() == 0


def test_balanced_entry_commits(company, db):
    journal(db, company.tenant_id, [("1000", 100, 0), ("4000", 0, 100)])
    db.commit()
    assert db.execute(text("SELECT count(*) FROM journal_lines WHERE tenant_id = :t"), {"t": company.tenant_id}).scalar() == 2


def test_posted_entries_cannot_be_deleted(company, db):
    entry = journal(db, company.tenant_id, [("1000", 5, 0), ("4000", 0, 5)], status="POSTED")
    db.commit()
    with pytest.raises(DBAPIError, match="cannot be deleted"):
        db.execute(text("DELETE FROM journal_entries WHERE id = :i"), {"i": entry})
        db.commit()
    db.rollback()


def test_a_line_is_either_a_debit_or_a_credit(company, db):
    with pytest.raises(DBAPIError):
        journal(db, company.tenant_id, [("1000", 5, 5), ("4000", 0, 0)])
        db.commit()
    db.rollback()


def test_one_ledger_entry_per_source_document(company, db):
    source = ("GoodsReceipt", uuid.uuid4())
    journal(db, company.tenant_id, [("1000", 5, 0), ("4000", 0, 5)], source=source)
    db.commit()
    with pytest.raises(DBAPIError):
        journal(db, company.tenant_id, [("1000", 5, 0), ("4000", 0, 5)], source=source)
        db.commit()
    db.rollback()


def test_stock_can_never_go_negative_or_be_over_reserved(company, db):
    product, warehouse = make_product(company), make_warehouse(company)
    row = {"t": company.tenant_id, "p": product, "w": warehouse}
    for on_hand, reserved in [(-1, 0), (5, 6)]:
        with pytest.raises(DBAPIError):
            db.execute(text("INSERT INTO stock_levels (tenant_id, product_id, warehouse_id, on_hand, reserved) "
                            "VALUES (:t, :p, :w, :o, :r)"), {**row, "o": on_hand, "r": reserved})
            db.commit()
        db.rollback()
