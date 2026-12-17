import datetime as dt
import uuid
from decimal import Decimal as D

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.helpers import (
    assert_books_consistent,
    balances,
    level,
    make_product,
    ok,
    parallel,
    stock_in,
)


@pytest.fixture
def stocked(shop):
    """Sprockets (100 @ 8.00, sells at 20) and gears (20 @ 30.00, sells at 50), bought via a PO."""
    co = shop.co
    sprocket, gear = make_product(co, price=20), make_product(co, price=50)
    stock_in(co, shop.wh, shop.supplier, [(sprocket, 100, "8.00"), (gear, 20, "30.00")])
    shop.sprocket, shop.gear = sprocket, gear
    return shop


def new_order(c, shop, lines, h=None):
    return ok(c.post("/sales-orders", headers=h or shop.co.admin, json={
        "customer_id": shop.customer, "warehouse_id": shop.wh, "lines": lines}))


def standard_order(c, shop):
    return new_order(c, shop, [
        {"product_id": shop.sprocket, "quantity": 30, "discount_pct": 10, "tax_rate": 15},
        {"product_id": shop.gear, "quantity": 10, "tax_rate": 15}])


def ship(c, co, order, lines, h=None, key=None):
    headers = {**(h or co.user("Warehouse")), **({"Idempotency-Key": key} if key else {})}
    return c.post(f"/sales-orders/{order['id']}/ship", headers=headers, json={
        "lines": [{"so_line_id": order["lines"][i]["id"], "quantity": q} for i, q in lines]})


def invoice(c, co, order, h=None):
    return c.post(f"/sales-orders/{order['id']}/invoice", headers=h or co.user("Accountant"))


def pay(c, co, inv, amount, key=None, h=None):
    return c.post(f"/invoices/{inv['id']}/payments", json={"amount": amount, "method": "BANK"},
                  headers={**(h or co.user("Accountant")), **({"Idempotency-Key": key} if key else {})})


def test_order_totals_use_discount_tax_and_default_prices(client, stocked):
    order = standard_order(client, stocked)
    assert (D(order["subtotal"]), D(order["tax_total"]), D(order["total_amount"])) == (1040, 156, 1196)
    assert D(order["lines"][0]["unit_price"]) == 20 and order["status"] == "DRAFT"
    assert client.post("/sales-orders", headers=stocked.co.admin, json={
        "customer_id": stocked.customer, "warehouse_id": stocked.wh,
        "lines": [{"product_id": stocked.sprocket, "quantity": 1, "discount_pct": -5}]}).status_code == 422


def test_confirming_reserves_stock_all_or_nothing(client, stocked):
    co = stocked.co
    order = standard_order(client, stocked)
    assert ship(client, co, order, [(0, 1)]).status_code == 409           # can't ship a draft
    assert invoice(client, co, order).status_code == 409                  # or invoice it
    ok(client.post(f"/sales-orders/{order['id']}/confirm", headers=co.user("Sales")), 200)
    assert level(co, stocked.sprocket) == (100, 30, 70) and level(co, stocked.gear) == (20, 10, 10)

    r = client.post("/stock/adjust", headers=co.admin, json={
        "product_id": stocked.sprocket, "warehouse_id": stocked.wh, "quantity_delta": -71, "reason": "too many"})
    assert r.status_code == 409 and "70" in r.json()["detail"]            # reserved stock can't be removed by hand

    too_big = new_order(client, stocked, [{"product_id": stocked.gear, "quantity": 5},
                                          {"product_id": stocked.sprocket, "quantity": 80}])
    r = client.post(f"/sales-orders/{too_big['id']}/confirm", headers=co.admin)
    assert r.status_code == 409 and "Insufficient available stock" in r.json()["detail"]
    assert level(co, stocked.gear)[1] == 10 and level(co, stocked.sprocket)[1] == 30   # nothing half-reserved
    assert_books_consistent(co.tenant_id)


def test_cancelling_releases_the_reservation(client, stocked):
    co = stocked.co
    order = new_order(client, stocked, [{"product_id": stocked.sprocket, "quantity": 5}])
    ok(client.post(f"/sales-orders/{order['id']}/confirm", headers=co.admin), 200)
    assert level(co, stocked.sprocket)[1] == 5
    ok(client.post(f"/sales-orders/{order['id']}/cancel", headers=co.admin), 200)
    assert level(co, stocked.sprocket)[1] == 0
    assert client.post(f"/sales-orders/{order['id']}/cancel", headers=co.admin).status_code == 409
    assert_books_consistent(co.tenant_id)


def test_shipping_posts_cost_of_goods_sold_once(client, stocked):
    co = stocked.co
    order = standard_order(client, stocked)
    ok(client.post(f"/sales-orders/{order['id']}/confirm", headers=co.admin), 200)
    assert ship(client, co, order, [(0, 1)], h=co.user("Accountant")).status_code == 403

    key = str(uuid.uuid4())
    first = ok(ship(client, co, order, [(0, 20)], key=key))
    assert first["so_status"] == "PARTIALLY_SHIPPED" and D(first["cost_of_goods_sold"]) == 160   # 20 x avg cost 8
    retry = ship(client, co, order, [(0, 20)], key=key)
    assert retry.status_code == 200 and retry.json()["duplicate"] and retry.json()["id"] == first["id"]
    assert level(co, stocked.sprocket) == (80, 10, 70)                    # issued once, reservation consumed once

    assert ship(client, co, order, [(0, 11)]).status_code == 409          # only 10 left on the line
    assert ship(client, co, order, [(0, 1), (0, 1)]).status_code == 422   # same line twice
    entry = ok(client.get(f"/finance/journal-entries/{first['journal_entry']['id']}", headers=co.admin), 200)
    assert [(l["account_code"], D(l["debit"]), D(l["credit"])) for l in entry["lines"]] == [("5000", 160, 0), ("1300", 0, 160)]
    assert_books_consistent(co.tenant_id)


def test_invoicing_and_payments(client, stocked):
    co = stocked.co
    order = standard_order(client, stocked)
    ok(client.post(f"/sales-orders/{order['id']}/confirm", headers=co.admin), 200)
    ok(ship(client, co, order, [(0, 20)]))
    assert invoice(client, co, order, h=co.user("Warehouse")).status_code == 403

    inv = ok(invoice(client, co, order))
    assert (D(inv["subtotal"]), D(inv["tax_total"]), D(inv["total_amount"])) == (360, 54, 414)   # 20 x 20 x 0.9, 15% tax
    assert inv["due_date"] == str(dt.date.today() + dt.timedelta(days=14))                        # customer's terms
    entry = ok(client.get("/finance/journal-entries", headers=co.admin, params={"source_type": "Invoice"}), 200)[0]
    lines = ok(client.get(f"/finance/journal-entries/{entry['id']}", headers=co.admin), 200)["lines"]
    assert [(l["account_code"], D(l["debit"]), D(l["credit"])) for l in lines] == [
        ("1100", 414, 0), ("4000", 0, 360), ("2200", 0, 54)]
    assert invoice(client, co, order).status_code == 409                  # nothing new shipped

    assert pay(client, co, inv, 10, h=co.user("Warehouse")).status_code == 403
    assert pay(client, co, inv, 500).status_code == 409                   # more than is owed
    assert pay(client, co, inv, 0).status_code == 422
    key = str(uuid.uuid4())
    first = ok(pay(client, co, inv, 200, key=key))
    retry = pay(client, co, inv, 200, key=key)
    assert retry.status_code == 200 and retry.json()["duplicate"] and D(retry.json()["balance_due"]) == 214
    assert first["invoice_status"] == "PARTIALLY_PAID"
    assert pay(client, co, inv, 300).status_code == 409
    assert ok(pay(client, co, inv, 214))["invoice_status"] == "PAID"
    assert pay(client, co, inv, 1).status_code == 409
    assert_books_consistent(co.tenant_id)


def test_full_order_to_cash_cycle_ties_out(client, stocked):
    co = stocked.co
    base, pnl0 = balances(co), D(ok(client.get("/finance/profit-and-loss", headers=co.admin), 200)["net_income"])
    order = standard_order(client, stocked)
    ok(client.post(f"/sales-orders/{order['id']}/confirm", headers=co.admin), 200)

    ok(ship(client, co, order, [(0, 20)])); inv1 = ok(invoice(client, co, order)); ok(pay(client, co, inv1, inv1["total_amount"]))
    shipped = ok(ship(client, co, order, [(0, 10), (1, 10)]))
    assert shipped["so_status"] == "SHIPPED" and D(shipped["cost_of_goods_sold"]) == 380   # 10 x 8 + 10 x 30
    inv2 = ok(invoice(client, co, order))
    assert (D(inv2["subtotal"]), D(inv2["tax_total"]), D(inv2["total_amount"])) == (680, 102, 782)
    ok(pay(client, co, inv2, inv2["total_amount"]))
    assert ok(client.get(f"/sales-orders/{order['id']}", headers=co.admin), 200)["status"] == "INVOICED"
    assert ship(client, co, order, [(0, 1)]).status_code == 409           # finished orders are closed
    assert level(co, stocked.sprocket) == (70, 0, 70) and level(co, stocked.gear) == (10, 0, 10)

    now = balances(co)
    moved = lambda code: (now[code][0] - base[code][0], now[code][1] - base[code][1])  # noqa: E731
    assert moved("1000") == (1196, 0)       # cash in
    assert moved("1100") == (1196, 1196)    # billed, then collected: nothing owed
    assert moved("1300") == (0, 540)        # 20x8 + 10x8 + 10x30 left the warehouse
    assert moved("5000") == (540, 0)
    assert moved("4000") == (0, 1040)
    assert moved("2200") == (0, 156)
    pnl = ok(client.get("/finance/profit-and-loss", headers=co.admin), 200)
    assert D(pnl["net_income"]) - pnl0 == 500                              # 1040 revenue - 540 cost
    assert ok(client.get("/finance/balance-sheet", headers=co.admin), 200)["balanced"] is True
    assert ok(client.get("/finance/trial-balance", headers=co.admin), 200)["balanced"] is True
    assert client.get("/finance/profit-and-loss", headers=co.user("Sales")).status_code == 403
    assert_books_consistent(co.tenant_id)


def test_orders_competing_for_the_last_units_cannot_overpromise(client, stocked):
    co, p = stocked.co, make_product(stocked.co)
    stock_in(co, stocked.wh, stocked.supplier, [(p, 10, 2)])
    orders = [new_order(client, stocked, [{"product_id": p, "quantity": 3}]) for _ in range(6)]
    codes = parallel(6, lambda c, i: c.post(f"/sales-orders/{orders[i]['id']}/confirm", headers=co.admin).status_code)
    assert sorted(codes) == [200, 200, 200, 409, 409, 409]
    assert level(co, p) == (10, 9, 1)

    winner = orders[codes.index(200)]
    warehouse_user = co.user("Warehouse")  # create before going parallel
    ship_codes = parallel(5, lambda c, i: ship(c, co, winner, [(0, 3)], h=warehouse_user).status_code)
    assert sorted(ship_codes) == [201, 409, 409, 409, 409]                 # shipped exactly once
    assert level(co, p) == (7, 6, 1)
    assert_books_consistent(co.tenant_id)


def test_closed_fiscal_period_rolls_back_the_invoice(client, stocked, db):
    co = stocked.co
    order = new_order(client, stocked, [{"product_id": stocked.sprocket, "quantity": 5, "tax_rate": 10}])
    ok(client.post(f"/sales-orders/{order['id']}/confirm", headers=co.admin), 200)
    ok(ship(client, co, order, [(0, 5)]))
    today = dt.date.today()
    db.execute(text("INSERT INTO fiscal_periods (tenant_id, start_date, end_date, is_closed) VALUES (:t, :s, :e, true)"),
               {"t": co.tenant_id, "s": today - dt.timedelta(days=5), "e": today + dt.timedelta(days=5)}); db.commit()

    r = invoice(client, co, order)
    assert r.status_code == 409 and "closed" in r.json()["detail"]
    current = ok(client.get(f"/sales-orders/{order['id']}", headers=co.admin), 200)
    assert current["status"] == "SHIPPED" and D(current["lines"][0]["invoiced_qty"]) == 0 and current["invoices"] == []

    db.execute(text("DELETE FROM fiscal_periods WHERE tenant_id = :t"), {"t": co.tenant_id}); db.commit()
    assert D(ok(invoice(client, co, order))["total_amount"]) == D("110")   # 5 x 20 + 10% tax
    assert_books_consistent(co.tenant_id)


def test_sales_data_is_private_to_each_company(client, stocked, other_company):
    co, theirs = stocked.co, other_company.admin
    order = standard_order(client, stocked)
    ok(client.post(f"/sales-orders/{order['id']}/confirm", headers=co.admin), 200)
    ok(ship(client, co, order, [(0, 5)])); inv = ok(invoice(client, co, order))
    assert client.get(f"/sales-orders/{order['id']}", headers=theirs).status_code == 404
    assert client.get(f"/invoices/{inv['id']}", headers=theirs).status_code == 404
    assert ship(client, co, order, [(0, 1)], h=theirs).status_code == 404
    assert pay(client, co, inv, 1, h=theirs).status_code == 404
    assert client.get("/customers", headers=theirs).json() == []
    assert client.post("/sales-orders", headers=theirs, json={          # can't sell to someone else's customer
        "customer_id": stocked.customer, "warehouse_id": stocked.wh,
        "lines": [{"product_id": stocked.sprocket, "quantity": 1}]}).status_code == 404


def test_role_permissions_across_the_sales_cycle(client, stocked):
    co = stocked.co
    assert client.post("/sales-orders", headers=co.user("Accountant"), json={
        "customer_id": stocked.customer, "warehouse_id": stocked.wh,
        "lines": [{"product_id": stocked.sprocket, "quantity": 1}]}).status_code == 403
    assert client.post("/customers", headers=co.user("Sales"), json={"code": "NEWCUST", "name": "N"}).status_code == 201
    assert client.post("/customers", headers=co.user("Sales"), json={"code": "newcust", "name": "N"}).status_code == 409


def test_database_refuses_inconsistent_order_lines(client, stocked, db):
    order = standard_order(client, stocked)
    with pytest.raises(DBAPIError):                                        # invoiced more than shipped
        db.execute(text("UPDATE sales_order_lines SET invoiced_qty = 1 WHERE id = :i"), {"i": order["lines"][0]["id"]})
        db.commit()
    db.rollback()
