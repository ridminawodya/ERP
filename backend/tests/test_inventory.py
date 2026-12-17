import uuid
from decimal import Decimal as D

from tests.helpers import (
    assert_books_consistent,
    level,
    make_product,
    make_warehouse,
    ok,
    parallel,
    uid,
)


def receive(c, co, product, warehouse, qty, cost, **headers):
    return c.post("/stock/receive", headers={**co.admin, **headers},
                  json={"product_id": product, "warehouse_id": warehouse, "quantity": qty, "unit_cost": cost})


def adjust(c, h, product, warehouse, delta, reason="count"):
    return c.post("/stock/adjust", headers=h, json={"product_id": product, "warehouse_id": warehouse,
                                                     "quantity_delta": delta, "reason": reason})


def test_product_rules(client, company):
    A, sku = company.admin, uid("w").lower()
    product = ok(client.post("/products", headers=A, json={"sku": sku, "name": "Widget", "sale_price": 25}))
    assert product["sku"] == sku.upper() and D(product["total_on_hand"]) == 0
    assert client.post("/products", headers=A, json={"sku": sku.upper(), "name": "Dup"}).status_code == 409
    assert client.post("/products", headers=A, json={"sku": "bad sku!", "name": "x"}).status_code == 422
    assert client.post("/products", headers=A, json={"sku": uid("N"), "name": "x", "sale_price": -1}).status_code == 422
    updated = ok(client.patch(f"/products/{product['id']}", headers=A, json={"name": "Widget v2", "sale_price": 30}), 200)
    assert updated["name"] == "Widget v2" and D(updated["sale_price"]) == 30
    assert client.patch(f"/products/{product['id']}", headers=A, json={}).status_code == 422
    assert client.patch(f"/products/{product['id']}", headers=A, json={"sku": "HACK"}).status_code == 422  # sku is immutable
    assert [p["id"] for p in ok(client.get("/products", headers=A, params={"q": "widget v2"}), 200)] == [product["id"]]


def test_moving_average_cost(client, company):
    p, w = make_product(company), make_warehouse(company)
    ok(receive(client, company, p, w, 100, 10))
    r = ok(receive(client, company, p, w, 50, 16))
    assert r["stock"] == {"on_hand": "150.0000", "avg_cost": "12.0000"}
    r = ok(adjust(client, company.admin, p, w, -30))
    assert r["stock"] == {"on_hand": "120.0000", "avg_cost": "12.0000"}  # stock leaves at average cost
    row = ok(client.get("/stock/levels", headers=company.admin, params={"product_id": p}), 200)[0]
    assert D(row["stock_value"]) == 1440
    assert_books_consistent(company.tenant_id)


def test_cannot_remove_more_than_available(client, company):
    p, w = make_product(company), make_warehouse(company)
    ok(receive(client, company, p, w, 10, 1))
    r = adjust(client, company.admin, p, w, -11)
    assert r.status_code == 409 and "Insufficient stock" in r.json()["detail"]
    assert adjust(client, company.admin, p, w, 0).status_code == 422
    assert client.post("/stock/adjust", headers=company.admin, json={
        "product_id": p, "warehouse_id": w, "quantity_delta": -1}).status_code == 422  # reason is required
    assert level(company, p)[0] == 10


def test_retried_requests_do_not_double_count(client, company):
    p, w = make_product(company), make_warehouse(company)
    key = str(uuid.uuid4())
    first = ok(receive(client, company, p, w, 100, 10, **{"Idempotency-Key": key}))
    again = receive(client, company, p, w, 100, 10, **{"Idempotency-Key": key})
    assert again.status_code == 200 and again.json()["duplicate"] and not first["duplicate"]
    assert again.json()["movement"]["id"] == first["movement"]["id"]
    assert level(company, p)[0] == 100
    assert receive(client, company, p, w, 1, 1, **{"Idempotency-Key": "nope"}).status_code == 422


def test_roles_and_tenant_isolation(client, company, other_company):
    p, w = make_product(company), make_warehouse(company)
    assert client.get("/products", headers=company.user("Sales")).status_code == 200
    assert client.post("/products", headers=company.user("Sales"), json={"sku": uid("S"), "name": "x"}).status_code == 403
    assert receive(client, company, p, w, 1, 1).status_code == 201
    assert client.post("/stock/receive", headers=company.user("Sales"), json={
        "product_id": p, "warehouse_id": w, "quantity": 1, "unit_cost": 1}).status_code == 403
    assert client.post("/stock/receive", headers=company.user("Warehouse"), json={
        "product_id": p, "warehouse_id": w, "quantity": 1, "unit_cost": 1}).status_code == 201

    theirs = other_company.admin
    assert client.get(f"/products/{p}", headers=theirs).status_code == 404
    assert client.post("/stock/receive", headers=theirs, json={
        "product_id": p, "warehouse_id": w, "quantity": 1, "unit_cost": 1}).status_code == 404
    assert client.get("/products", headers=theirs).json() == []
    assert client.get("/stock/levels", headers=theirs).json() == []
    mine = make_product(other_company)  # my product cannot be stored in their warehouse either
    assert receive(client, company, mine, w, 1, 1).status_code == 404


def test_inactive_products_cannot_be_stocked(client, company):
    p, w = make_product(company), make_warehouse(company)
    ok(client.patch(f"/products/{p}", headers=company.admin, json={"is_active": False}), 200)
    assert receive(client, company, p, w, 1, 1).status_code == 422


def test_stock_levels_and_movement_history(client, company):
    p, w = make_product(company, reorder=100), make_warehouse(company)
    ok(receive(client, company, p, w, 50, 2))
    ok(adjust(client, company.admin, p, w, -5, "damaged"))
    row = ok(client.get("/stock/levels", headers=company.admin, params={"product_id": p}), 200)[0]
    assert row["below_reorder"] is True and D(row["on_hand"]) == 45
    moves = ok(client.get("/stock/movements", headers=company.admin, params={"product_id": p}), 200)
    assert [(m["movement_type"], D(m["quantity"])) for m in moves] == [("ADJUSTMENT", -5), ("RECEIPT", 50)]


def test_concurrent_withdrawals_can_never_oversell(client, company):
    p, w = make_product(company), make_warehouse(company)
    ok(receive(client, company, p, w, 10, 5))
    codes = parallel(25, lambda c, i: adjust(c, company.admin, p, w, -1, "race").status_code)
    assert codes.count(201) == 10 and codes.count(409) == 15
    assert level(company, p)[0] == 0
    assert_books_consistent(company.tenant_id)
