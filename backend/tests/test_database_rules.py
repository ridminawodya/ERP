"""Rules enforced by PostgreSQL itself, so they hold even if application code is wrong."""
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.helpers import make_product, make_warehouse


def journal(db, tenant_id, lines, status="DRAFT", source=None):
    """Create an entry the way the application does: DRAFT, then its lines, then (optionally) POSTED."""
    entry_id = uuid.uuid4()
    db.execute(text("INSERT INTO journal_entries (id, tenant_id, entry_date, description, status, source_type, source_id) "
                    "VALUES (:i, :t, current_date, 'test', 'DRAFT', :st, :si)"),
               {"i": entry_id, "t": tenant_id, "st": source and source[0], "si": source and source[1]})
    for n, (code, debit, credit) in enumerate(lines, 1):
        db.execute(text("INSERT INTO journal_lines (tenant_id, entry_id, line_no, account_id, debit, credit, currency) "
                        "VALUES (:t, :e, :n, (SELECT id FROM accounts WHERE tenant_id = :t AND code = :c), :d, :cr, 'USD')"),
                   {"t": tenant_id, "e": entry_id, "n": n, "c": code, "d": debit, "cr": credit})
    if status != "DRAFT":
        db.execute(text("UPDATE journal_entries SET status = CAST(:s AS journal_status) WHERE id = :i"),
                   {"s": status, "i": entry_id})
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


def posted_entry(db, company):
    entry = journal(db, company.tenant_id, [("1000", 50, 0), ("4000", 0, 50)], status="POSTED")
    db.commit()
    return entry


def refused(db, sql, match, **params):
    with pytest.raises(DBAPIError, match=match):
        db.execute(text(sql), params)
        db.commit()
    db.rollback()


def test_posted_entry_header_cannot_be_edited(company, db):
    entry = posted_entry(db, company)
    refused(db, "UPDATE journal_entries SET description = 'rewritten' WHERE id = :i", "cannot be modified", i=entry)
    refused(db, "UPDATE journal_entries SET entry_date = entry_date - 30 WHERE id = :i", "cannot be modified", i=entry)
    refused(db, "UPDATE journal_entries SET entry_number = 'JE-HACK' WHERE id = :i", "cannot be modified", i=entry)


def test_posted_entry_lines_cannot_be_added_changed_or_removed(company, db):
    entry = posted_entry(db, company)
    account = "(SELECT id FROM accounts WHERE tenant_id = :t AND code = '1000')"
    refused(db, f"INSERT INTO journal_lines (tenant_id, entry_id, line_no, account_id, debit, credit, currency) "
                f"VALUES (:t, :i, 3, {account}, 5, 0, 'USD')", "immutable", t=company.tenant_id, i=entry)
    refused(db, "UPDATE journal_lines SET debit = debit + 1 WHERE entry_id = :i AND line_no = 1", "immutable", i=entry)
    refused(db, "DELETE FROM journal_lines WHERE entry_id = :i", "immutable", i=entry)


def test_a_posted_entry_can_only_be_marked_reversed(company, db):
    entry = posted_entry(db, company)
    refused(db, "UPDATE journal_entries SET status = 'DRAFT' WHERE id = :i", "cannot become", i=entry)
    db.execute(text("UPDATE journal_entries SET status = 'REVERSED' WHERE id = :i"), {"i": entry})
    db.commit()
    assert db.execute(text("SELECT status FROM journal_entries WHERE id = :i"), {"i": entry}).scalar() == "REVERSED"
    refused(db, "UPDATE journal_entries SET status = 'POSTED' WHERE id = :i", "cannot become", i=entry)
    refused(db, "DELETE FROM journal_entries WHERE id = :i", "cannot be deleted", i=entry)


def test_drafts_stay_fully_editable_and_deletable(company, db):
    entry = journal(db, company.tenant_id, [("1000", 5, 0), ("4000", 0, 5)])
    db.commit()
    db.execute(text("UPDATE journal_entries SET description = 'fixed typo' WHERE id = :i"), {"i": entry})
    db.execute(text("DELETE FROM journal_entries WHERE id = :i"), {"i": entry})   # lines cascade
    db.commit()
    assert db.execute(text("SELECT count(*) FROM journal_lines WHERE entry_id = :i"), {"i": entry}).scalar() == 0
