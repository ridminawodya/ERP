import datetime as dt
import uuid
from decimal import Decimal as D

from sqlalchemy import text

from tests.helpers import (
    assert_books_consistent,
    balances,
    level,
    make_product,
    ok,
    parallel,
    stock_in,
)


def make_po(c, co, shop, lines):
    return ok(c.post("/purchase-orders", headers=co.admin, json={
        "supplier_id": shop.supplier,
        "lines": [{"product_id": p, "quantity": q, "unit_price": pr} for p, q, pr in lines]}))


def receive(c, co, po, lines, h=None, key=None, warehouse=None):
    headers = {**(h or co.admin), **({"Idempotency-Key": key} if key else {})}
    return c.post(f"/purchase-orders/{po['id']}/receive", headers=headers, json={
        "warehouse_id": warehouse or po["_wh"],
        "lines": [{"po_line_id": po["lines"][i]["id"], "quantity": q} for i, q in lines]})


def approved_po(client, shop, lines):
    po = make_po(client, shop.co, shop, lines)
    ok(client.post(f"/purchase-orders/{po['id']}/approve", headers=shop.co.admin), 200)
    po["_wh"] = shop.wh
    return po


def test_purchase_order_lifecycle_posts_to_the_ledger(client, shop):
    co = shop.co
    a, b = make_product(co), make_product(co)
    po = make_po(client, co, shop, [(a, 100, "4.50"), (b, 40, "12.25")])
    po["_wh"] = shop.wh
    assert po["status"] == "DRAFT" and D(po["total_amount"]) == 940

    assert receive(client, co, po, [(0, 1)]).status_code == 409          # not approved yet
    assert client.post(f"/purchase-orders/{po['id']}/approve", headers=co.user("Sales")).status_code == 403
    ok(client.post(f"/purchase-orders/{po['id']}/approve", headers=co.admin), 200)
    assert client.post(f"/purchase-orders/{po['id']}/approve", headers=co.admin).status_code == 409

    r = ok(receive(client, co, po, [(0, 60), (1, 40)], h=co.user("Warehouse")))
    assert r["po_status"] == "PARTIALLY_RECEIVED" and D(r["total_value"]) == 760
    entry = ok(client.get(f"/finance/journal-entries/{r['journal_entry']['id']}", headers=co.admin), 200)
    assert [(l["account_code"], D(l["debit"]), D(l["credit"])) for l in entry["lines"]] == [
        ("1300", 760, 0), ("2000", 0, 760)]
    assert entry["lines"][1]["partner_code"].startswith("SUP")           # payable is linked to the supplier
    assert level(co, a)[0] == 60 and level(co, b)[0] == 40

    before = level(co, a)
    assert receive(client, co, po, [(0, 50)]).status_code == 409         # only 40 outstanding
    assert level(co, a) == before                                        # and nothing changed

    key = str(uuid.uuid4())
    first = ok(receive(client, co, po, [(0, 40)], key=key))
    retry = receive(client, co, po, [(0, 40)], key=key)
    assert retry.status_code == 200 and retry.json()["duplicate"] and retry.json()["id"] == first["id"]
    assert level(co, a)[0] == 100                                        # counted once
    assert ok(client.get(f"/purchase-orders/{po['id']}", headers=co.admin), 200)["status"] == "RECEIVED"
    assert receive(client, co, po, [(0, 1)]).status_code == 409
    assert client.post(f"/purchase-orders/{po['id']}/cancel", headers=co.admin).status_code == 409

    assert balances(co)["1300"] == (D(940), D(0)) and balances(co)["2000"] == (D(0), D(940))
    assert_books_consistent(co.tenant_id)


def test_invalid_receipts_are_refused(client, shop, other_company):
    co, p = shop.co, make_product(shop.co)
    po = approved_po(client, shop, [(p, 10, 5)])
    assert receive(client, co, po, [(0, 1)] * 1 + [(0, 1)]).status_code == 422            # same line twice
    assert client.post(f"/purchase-orders/{po['id']}/receive", headers=co.admin, json={
        "warehouse_id": shop.wh, "lines": [{"po_line_id": str(uuid.uuid4()), "quantity": 1}]}).status_code == 422
    assert receive(client, co, po, [(0, 1)], warehouse=str(uuid.uuid4())).status_code == 404
    assert receive(client, co, po, [(0, 1)], h=co.user("Sales")).status_code == 403
    assert receive(client, co, po, [(0, 1)], h=other_company.admin).status_code == 404    # other company
    assert client.get(f"/purchase-orders/{po['id']}", headers=other_company.admin).status_code == 404
    assert client.post("/purchase-orders", headers=co.user("Sales"), json={
        "supplier_id": shop.supplier, "lines": [{"product_id": p, "quantity": 1, "unit_price": 1}]}).status_code == 403
    assert client.post("/purchase-orders", headers=co.admin, json={"supplier_id": shop.supplier, "lines": []}).status_code == 422
    assert client.post("/purchase-orders", headers=co.admin, json={
        "supplier_id": shop.supplier, "lines": [{"product_id": str(uuid.uuid4()), "quantity": 1, "unit_price": 1}]}).status_code == 422
    assert client.post("/purchase-orders", headers=other_company.admin, json={
        "supplier_id": shop.supplier, "lines": [{"product_id": p, "quantity": 1, "unit_price": 1}]}).status_code == 404
    assert level(co, p)[0] == 0


def test_simultaneous_receipts_cannot_receive_the_same_goods_twice(client, shop):
    co, p = shop.co, make_product(shop.co)
    po = approved_po(client, shop, [(p, 10, 5)])
    codes = parallel(6, lambda c, i: receive(c, co, po, [(0, 10)]).status_code)
    assert sorted(codes) == [201, 409, 409, 409, 409, 409]
    assert level(co, p)[0] == 10
    assert balances(co)["1300"] == (D(50), D(0))
    assert_books_consistent(co.tenant_id)


def test_closed_fiscal_period_rolls_back_the_whole_receipt(client, shop, db):
    co, p = shop.co, make_product(shop.co)
    po = approved_po(client, shop, [(p, 7, 2)])
    today = dt.date.today()
    db.execute(text("INSERT INTO fiscal_periods (tenant_id, start_date, end_date, is_closed) VALUES (:t, :s, :e, true)"),
               {"t": co.tenant_id, "s": today - dt.timedelta(days=5), "e": today + dt.timedelta(days=5)})
    db.commit()

    r = receive(client, co, po, [(0, 7)])
    assert r.status_code == 409 and "closed" in r.json()["detail"]
    assert level(co, p)[0] == 0                                           # stock NOT received
    assert ok(client.get(f"/purchase-orders/{po['id']}", headers=co.admin), 200)["status"] == "APPROVED"

    db.execute(text("DELETE FROM fiscal_periods WHERE tenant_id = :t"), {"t": co.tenant_id}); db.commit()
    assert receive(client, co, po, [(0, 7)]).status_code == 201           # works once the period reopens
    assert_books_consistent(co.tenant_id)


def test_cancelling(client, shop):
    co, p = shop.co, make_product(shop.co)
    draft = make_po(client, co, shop, [(p, 1, 1)])
    assert ok(client.post(f"/purchase-orders/{draft['id']}/cancel", headers=co.admin), 200)["status"] == "CANCELLED"
    assert client.post(f"/purchase-orders/{draft['id']}/approve", headers=co.admin).status_code == 409
    approved = approved_po(client, shop, [(p, 1, 1)])
    assert ok(client.post(f"/purchase-orders/{approved['id']}/cancel", headers=co.admin), 200)["status"] == "CANCELLED"
    assert receive(client, co, approved, [(0, 1)]).status_code == 409


def test_document_numbers_have_no_gaps(client, shop):
    co, p = shop.co, make_product(shop.co)
    numbers = [make_po(client, co, shop, [(p, 1, 1)])["po_number"] for _ in range(3)]
    sequence = [int(n.rsplit("-", 1)[1]) for n in numbers]
    assert sequence == [1, 2, 3] and numbers[0].startswith(f"PO-{dt.date.today().year}-")


def test_stock_in_helper_posts_balanced_books(client, shop):
    stock_in(shop.co, shop.wh, shop.supplier, [(make_product(shop.co), 10, 3)])
    assert_books_consistent(shop.co.tenant_id)
