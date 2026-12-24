"""Small builders and assertions shared by the tests."""
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D

from sqlalchemy import text

PASSWORD = "CorrectHorse-42"


def uid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


def ok(response, status=201):
    assert response.status_code == status, f"expected {status}, got {response.status_code}: {response.text}"
    return response.json()


def make_product(co, price=20, cost=1, reorder=0, sku=None) -> str:
    return ok(co.client.post("/products", headers=co.admin, json={
        "sku": sku or uid("P"), "name": "Test item", "sale_price": price,
        "standard_cost": cost, "reorder_level": reorder}))["id"]


def make_warehouse(co, code="MAIN") -> str:
    return ok(co.client.post("/warehouses", headers=co.admin, json={"code": code, "name": code}))["id"]


def make_supplier(co) -> str:
    return ok(co.client.post("/suppliers", headers=co.admin, json={"code": uid("SUP"), "name": "Supplier"}))["id"]


def make_customer(co, terms=30) -> str:
    return ok(co.client.post("/customers", headers=co.admin, json={
        "code": uid("CUS"), "name": "Customer", "payment_terms_days": terms}))["id"]


def stock_in(co, warehouse, supplier, lines) -> dict:
    """Buy stock the proper way (PO -> approve -> receive), so the ledger is updated too.
    lines: [(product_id, quantity, unit_price)]"""
    po = ok(co.client.post("/purchase-orders", headers=co.admin, json={
        "supplier_id": supplier,
        "lines": [{"product_id": p, "quantity": q, "unit_price": pr} for p, q, pr in lines]}))
    ok(co.client.post(f"/purchase-orders/{po['id']}/approve", headers=co.admin), 200)
    return ok(co.client.post(f"/purchase-orders/{po['id']}/receive", headers=co.admin, json={
        "warehouse_id": warehouse,
        "lines": [{"po_line_id": l["id"], "quantity": l["quantity"]} for l in po["lines"]]}))


def level(co, product_id) -> tuple[D, D, D]:
    """(on_hand, reserved, available) summed over warehouses."""
    rows = ok(co.client.get("/stock/levels", headers=co.admin, params={"product_id": product_id}), 200)
    return (sum((D(r["on_hand"]) for r in rows), D(0)), sum((D(r["reserved"]) for r in rows), D(0)),
            sum((D(r["available"]) for r in rows), D(0)))


def balances(co) -> dict[str, tuple[D, D]]:
    tb = ok(co.client.get("/finance/trial-balance", headers=co.admin), 200)
    return {a["code"]: (D(a["debit"]), D(a["credit"])) for a in tb["accounts"]}


def parallel(n: int, fn):
    """Run fn(i) n times at the same moment, each call with its own HTTP client."""
    from fastapi.testclient import TestClient

    from app.main import app

    def run(i):
        with TestClient(app) as c:
            return fn(c, i)

    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(run, range(n)))


def assert_books_consistent(tenant_id) -> None:
    """The invariants that must hold after ANY sequence of operations."""
    from app.db import SessionLocal

    q = lambda sql: SessionLocal().execute(text(sql), {"t": tenant_id}).all()  # noqa: E731

    unbalanced = q("SELECT entry_id FROM journal_lines WHERE tenant_id = :t "
                   "GROUP BY entry_id HAVING SUM(debit) <> SUM(credit)")
    assert not unbalanced, f"unbalanced journal entries: {unbalanced}"

    drift = q("""SELECT sl.product_id, sl.on_hand,
                   COALESCE((SELECT SUM(m.quantity) FROM stock_movements m
                             WHERE m.tenant_id = sl.tenant_id AND m.product_id = sl.product_id
                               AND m.warehouse_id = sl.warehouse_id), 0) AS ledger
                 FROM stock_levels sl WHERE sl.tenant_id = :t""")
    assert all(r.on_hand == r.ledger for r in drift), "stock_levels disagrees with the movement history"

    reserved = q("""SELECT sl.reserved,
                      COALESCE((SELECT SUM(l.quantity - l.shipped_qty)
                                FROM sales_order_lines l JOIN sales_orders o ON o.id = l.so_id
                                WHERE o.tenant_id = sl.tenant_id AND l.product_id = sl.product_id
                                  AND o.warehouse_id = sl.warehouse_id
                                  AND o.status IN ('CONFIRMED', 'PARTIALLY_SHIPPED')), 0) AS open_qty
                    FROM stock_levels sl WHERE sl.tenant_id = :t""")
    assert all(r.reserved == r.open_qty for r in reserved), "reservations disagree with open sales orders"

    inv = q("""SELECT
        (SELECT COALESCE(SUM(jl.debit - jl.credit), 0) FROM journal_lines jl
           JOIN accounts a ON a.id = jl.account_id WHERE a.code = '1300' AND jl.tenant_id = :t) AS ledger,
        (SELECT COALESCE(SUM(quantity * unit_cost), 0) FROM stock_movements
           WHERE tenant_id = :t AND source_type IN ('GoodsReceipt', 'Shipment')) AS stock""")[0]
    assert inv.ledger == inv.stock, f"inventory account {inv.ledger} != stock valuation {inv.stock}"

    ar = q("""SELECT
        (SELECT COALESCE(SUM(jl.debit - jl.credit), 0) FROM journal_lines jl
           JOIN accounts a ON a.id = jl.account_id WHERE a.code = '1100' AND jl.tenant_id = :t) AS ledger,
        (SELECT COALESCE(SUM(total_amount - amount_paid), 0) FROM invoices WHERE tenant_id = :t AND status <> 'VOID') AS unpaid""")[0]
    assert ar.ledger == ar.unpaid, f"receivables ledger {ar.ledger} != unpaid invoices {ar.unpaid}"
