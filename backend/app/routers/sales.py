"""Sales: customers -> sales orders -> shipments -> invoices -> payments.

Every step that touches money or stock is ONE database transaction:
  confirm  : reserves stock for every line (all or nothing)
  ship     : issues stock, posts   Dr 5000 Cost of Goods Sold / Cr 1300 Inventory
  invoice  : posts                 Dr 1100 Accounts Receivable / Cr 4000 Revenue / Cr 2200 Sales Tax
  payment  : posts                 Dr 1000 Bank / Cr 1100 Accounts Receivable
"""
import datetime as dt
import uuid
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.common import ZERO, Money, Percent, Qty, fmt_money, fmt_qty, money, plain
from app.db import get_db
from app.deps import CurrentUser, require_permission
from app.ledger import LedgerError, post_entry
from app.numbering import next_number
from app.outbox import emit_event
from app.stock_service import (
    InsufficientStock,
    move_stock,
    release_reservation,
    reserve_stock,
)

router = APIRouter(tags=["sales"])

HUNDRED = Decimal("100")


# --------------------------------------------------------------- customers

class CustomerIn(BaseModel):
    code: str = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9_-]+$", examples=["CUST-001"])
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    payment_terms_days: int = Field(default=30, ge=0, le=365)


@router.post("/customers", status_code=201)
def create_customer(
    body: CustomerIn,
    user: CurrentUser = Depends(require_permission("sales.order.create")),
    db: Session = Depends(get_db),
):
    customer_id = uuid.uuid4()
    code = body.code.upper()
    try:
        db.execute(
            text(
                """
                INSERT INTO partners
                    (id, tenant_id, code, name, is_customer, is_supplier, email, phone, payment_terms_days)
                VALUES (:id, :t, :code, :name, true, false, :email, :phone, :terms)
                """
            ),
            {"id": customer_id, "t": user.tenant_id, "code": code, "name": body.name,
             "email": body.email, "phone": body.phone, "terms": body.payment_terms_days},
        )
        write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="CREATE",
                    entity_type="Customer", entity_id=customer_id,
                    after={"code": code, "name": body.name})
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"Partner code {code} already exists")
    return {"id": customer_id, "code": code, "name": body.name}


@router.get("/customers")
def list_customers(
    user: CurrentUser = Depends(require_permission("sales.order.read")),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        text(
            "SELECT id, code, name, email, phone, payment_terms_days FROM partners "
            "WHERE tenant_id = :t AND is_customer AND is_active ORDER BY code"
        ),
        {"t": user.tenant_id},
    ).mappings().all()
    return [dict(r) for r in rows]


# ------------------------------------------------------------ sales orders

class SOLineIn(BaseModel):
    product_id: uuid.UUID
    quantity: Qty
    unit_price: Money | None = Field(default=None, description="Defaults to the product's sale price")
    discount_pct: Percent = Decimal("0")
    tax_rate: Percent = Decimal("0")


class SOIn(BaseModel):
    customer_id: uuid.UUID
    warehouse_id: uuid.UUID
    lines: list[SOLineIn] = Field(min_length=1, max_length=200)


SOStatus = Literal["DRAFT", "CONFIRMED", "PARTIALLY_SHIPPED", "SHIPPED", "INVOICED", "CANCELLED"]


def _amounts(qty: Decimal, price: Decimal, discount_pct: Decimal, tax_rate: Decimal):
    """(net, tax) for a line: net is after discount and before tax."""
    net = money(qty * price * (HUNDRED - discount_pct) / HUNDRED)
    tax = money(net * tax_rate / HUNDRED)
    return net, tax


def _fetch_so(db: Session, tenant_id: uuid.UUID, so_id: uuid.UUID) -> dict:
    head = db.execute(
        text(
            """
            SELECT so.id, so.so_number, so.status, so.order_date, so.currency,
                   so.subtotal, so.tax_total, so.total_amount,
                   c.id AS customer_id, c.code AS customer_code, c.name AS customer_name,
                   w.code AS warehouse_code
            FROM sales_orders so
            JOIN partners c ON c.id = so.customer_id
            JOIN warehouses w ON w.id = so.warehouse_id
            WHERE so.tenant_id = :t AND so.id = :id
            """
        ),
        {"t": tenant_id, "id": so_id},
    ).mappings().first()
    if head is None:
        raise HTTPException(status_code=404, detail="Sales order not found")
    lines = db.execute(
        text(
            """
            SELECT l.id, l.line_no, p.sku, p.name AS product_name, l.quantity, l.unit_price,
                   l.discount_pct, l.tax_rate, l.shipped_qty, l.invoiced_qty,
                   l.quantity - l.shipped_qty AS to_ship,
                   l.shipped_qty - l.invoiced_qty AS to_invoice
            FROM sales_order_lines l JOIN products p ON p.id = l.product_id
            WHERE l.tenant_id = :t AND l.so_id = :id ORDER BY l.line_no
            """
        ),
        {"t": tenant_id, "id": so_id},
    ).mappings().all()
    shipments = db.execute(
        text("SELECT id, shipment_number, shipped_at FROM shipments WHERE tenant_id = :t AND so_id = :id ORDER BY shipped_at"),
        {"t": tenant_id, "id": so_id},
    ).mappings().all()
    invoices = db.execute(
        text(
            "SELECT id, invoice_number, status, total_amount, amount_paid FROM invoices "
            "WHERE tenant_id = :t AND so_id = :id ORDER BY created_at"
        ),
        {"t": tenant_id, "id": so_id},
    ).mappings().all()
    return {**plain(head), "lines": [plain(l) for l in lines],
            "shipments": [dict(s) for s in shipments], "invoices": [plain(i) for i in invoices]}


@router.post("/sales-orders", status_code=201)
def create_sales_order(
    body: SOIn,
    user: CurrentUser = Depends(require_permission("sales.order.create")),
    db: Session = Depends(get_db),
):
    if db.execute(
        text("SELECT 1 FROM partners WHERE id = :id AND tenant_id = :t AND is_customer AND is_active"),
        {"id": body.customer_id, "t": user.tenant_id},
    ).first() is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    if db.execute(
        text("SELECT 1 FROM warehouses WHERE id = :id AND tenant_id = :t"),
        {"id": body.warehouse_id, "t": user.tenant_id},
    ).first() is None:
        raise HTTPException(status_code=404, detail="Warehouse not found")

    products = {
        r["id"]: r
        for r in db.execute(
            text("SELECT id, sale_price FROM products WHERE tenant_id = :t AND is_active AND is_stocked AND id = ANY(:ids)"),
            {"t": user.tenant_id, "ids": list({l.product_id for l in body.lines})},
        ).mappings()
    }
    if len(products) != len({l.product_id for l in body.lines}):
        raise HTTPException(status_code=422,
                            detail="One or more products are unknown, inactive, or not stocked items")

    currency = db.execute(
        text("SELECT base_currency FROM tenants WHERE id = :t"), {"t": user.tenant_id}
    ).scalar_one()

    prepared, subtotal, tax_total = [], ZERO, ZERO
    for i, l in enumerate(body.lines, start=1):
        price = l.unit_price if l.unit_price is not None else products[l.product_id]["sale_price"]
        net, tax = _amounts(l.quantity, price, l.discount_pct, l.tax_rate)
        subtotal += net
        tax_total += tax
        prepared.append({"id": uuid.uuid4(), "t": user.tenant_id, "n": i, "p": l.product_id,
                         "q": l.quantity, "price": price, "d": l.discount_pct, "tax": l.tax_rate})

    so_id = uuid.uuid4()
    so_number = next_number(db, user.tenant_id, "SO")
    db.execute(
        text(
            """
            INSERT INTO sales_orders
                (id, tenant_id, so_number, customer_id, warehouse_id, status, currency,
                 subtotal, tax_total, total_amount, created_by)
            VALUES (:id, :t, :num, :c, :w, 'DRAFT', :cur, :sub, :tax, :total, :u)
            """
        ),
        {"id": so_id, "t": user.tenant_id, "num": so_number, "c": body.customer_id,
         "w": body.warehouse_id, "cur": currency, "sub": subtotal, "tax": tax_total,
         "total": subtotal + tax_total, "u": user.id},
    )
    db.execute(
        text(
            """
            INSERT INTO sales_order_lines
                (id, tenant_id, so_id, line_no, product_id, quantity, unit_price, discount_pct, tax_rate)
            VALUES (:id, :t, :so, :n, :p, :q, :price, :d, :tax)
            """
        ),
        [{**row, "so": so_id} for row in prepared],
    )
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="CREATE",
                entity_type="SalesOrder", entity_id=so_id,
                after={"so_number": so_number, "total": subtotal + tax_total})
    emit_event(db, tenant_id=user.tenant_id, aggregate_type="SalesOrder", aggregate_id=so_id,
               event_type="SalesOrderCreated", payload={"so_number": so_number, "total": subtotal + tax_total})
    db.commit()
    return _fetch_so(db, user.tenant_id, so_id)


@router.get("/sales-orders")
def list_sales_orders(
    status: SOStatus | None = None,
    customer_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(require_permission("sales.order.read")),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        text(
            """
            SELECT so.id, so.so_number, so.status, so.order_date, so.total_amount,
                   c.code AS customer_code, c.name AS customer_name
            FROM sales_orders so JOIN partners c ON c.id = so.customer_id
            WHERE so.tenant_id = :t
              AND (CAST(:status AS text) IS NULL OR so.status = CAST(:status AS so_status))
              AND (CAST(:cust AS uuid) IS NULL OR so.customer_id = CAST(:cust AS uuid))
            ORDER BY so.created_at DESC, so.id
            LIMIT :limit OFFSET :offset
            """
        ),
        {"t": user.tenant_id, "status": status, "cust": customer_id, "limit": limit, "offset": offset},
    ).mappings().all()
    return [plain(r) for r in rows]


@router.get("/sales-orders/{so_id}")
def get_sales_order(
    so_id: uuid.UUID,
    user: CurrentUser = Depends(require_permission("sales.order.read")),
    db: Session = Depends(get_db),
):
    return _fetch_so(db, user.tenant_id, so_id)


def _lock_order(db: Session, tenant_id, so_id):
    so = db.execute(
        text(
            "SELECT id, so_number, status, warehouse_id, customer_id FROM sales_orders "
            "WHERE id = :id AND tenant_id = :t FOR UPDATE"
        ),
        {"id": so_id, "t": tenant_id},
    ).mappings().first()
    if so is None:
        raise HTTPException(status_code=404, detail="Sales order not found")
    return so


def _order_lines_for_stock(db, tenant_id, so_id):
    # Sorted by product so concurrent orders always lock stock rows in the same order.
    return db.execute(
        text(
            """
            SELECT l.id, l.product_id, l.quantity, p.sku
            FROM sales_order_lines l JOIN products p ON p.id = l.product_id
            WHERE l.so_id = :so AND l.tenant_id = :t ORDER BY l.product_id
            """
        ),
        {"so": so_id, "t": tenant_id},
    ).mappings().all()


@router.post("/sales-orders/{so_id}/confirm")
def confirm_sales_order(
    so_id: uuid.UUID,
    user: CurrentUser = Depends(require_permission("sales.order.confirm")),
    db: Session = Depends(get_db),
):
    """Reserve stock for every line. If any line can't be covered, nothing is reserved."""
    so = _lock_order(db, user.tenant_id, so_id)
    if so["status"] != "DRAFT":
        raise HTTPException(status_code=409, detail=f"Sales order is {so['status']}; only a draft can be confirmed")

    for line in _order_lines_for_stock(db, user.tenant_id, so_id):
        if not reserve_stock(db, tenant_id=user.tenant_id, product_id=line["product_id"],
                             warehouse_id=so["warehouse_id"], quantity=line["quantity"]):
            avail = db.execute(
                text("SELECT on_hand - reserved FROM stock_levels WHERE tenant_id = :t AND product_id = :p AND warehouse_id = :w"),
                {"t": user.tenant_id, "p": line["product_id"], "w": so["warehouse_id"]},
            ).scalar() or Decimal("0")
            raise HTTPException(
                status_code=409,
                detail=f"Insufficient available stock for {line['sku']}: {fmt_qty(avail)} available, {fmt_qty(line['quantity'])} needed",
            )

    db.execute(
        text("UPDATE sales_orders SET status = 'CONFIRMED', version = version + 1 WHERE id = :id"),
        {"id": so_id},
    )
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="CONFIRM",
                entity_type="SalesOrder", entity_id=so_id, after={"status": "CONFIRMED"})
    emit_event(db, tenant_id=user.tenant_id, aggregate_type="SalesOrder", aggregate_id=so_id,
               event_type="SalesOrderConfirmed", payload={"so_number": so["so_number"]})
    db.commit()
    return _fetch_so(db, user.tenant_id, so_id)


@router.post("/sales-orders/{so_id}/cancel")
def cancel_sales_order(
    so_id: uuid.UUID,
    user: CurrentUser = Depends(require_permission("sales.order.confirm")),
    db: Session = Depends(get_db),
):
    """Cancel an order that has not shipped. Reserved stock is released."""
    so = _lock_order(db, user.tenant_id, so_id)
    if so["status"] not in ("DRAFT", "CONFIRMED"):
        raise HTTPException(status_code=409, detail=f"Sales order is {so['status']}; cannot cancel it")
    if so["status"] == "CONFIRMED":
        for line in _order_lines_for_stock(db, user.tenant_id, so_id):
            if not release_reservation(db, tenant_id=user.tenant_id, product_id=line["product_id"],
                                       warehouse_id=so["warehouse_id"], quantity=line["quantity"]):
                raise HTTPException(status_code=409, detail="Reservation not found; cannot release stock")
    db.execute(
        text("UPDATE sales_orders SET status = 'CANCELLED', version = version + 1 WHERE id = :id"),
        {"id": so_id},
    )
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="CANCEL",
                entity_type="SalesOrder", entity_id=so_id, after={"status": "CANCELLED"})
    emit_event(db, tenant_id=user.tenant_id, aggregate_type="SalesOrder", aggregate_id=so_id,
               event_type="SalesOrderCancelled", payload={"so_number": so["so_number"]})
    db.commit()
    return _fetch_so(db, user.tenant_id, so_id)


# ---------------------------------------------------------------- shipments

class ShipLineIn(BaseModel):
    so_line_id: uuid.UUID
    quantity: Qty


class ShipIn(BaseModel):
    lines: list[ShipLineIn] = Field(min_length=1, max_length=200)


def _do_ship(db: Session, user: CurrentUser, so_id, shipment_id, body: ShipIn) -> bool:
    so = _lock_order(db, user.tenant_id, so_id)
    if db.execute(
        text("SELECT 1 FROM shipments WHERE id = :id AND tenant_id = :t AND so_id = :so"),
        {"id": shipment_id, "t": user.tenant_id, "so": so_id},
    ).first():
        return True
    if so["status"] not in ("CONFIRMED", "PARTIALLY_SHIPPED"):
        raise HTTPException(status_code=409, detail=f"Sales order is {so['status']}; only confirmed orders can be shipped")

    ids = [l.so_line_id for l in body.lines]
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=422, detail="Each order line may appear only once per shipment")
    lines = {
        r["id"]: r
        for r in db.execute(
            text(
                """
                SELECT l.id, l.product_id, l.quantity, l.shipped_qty
                FROM sales_order_lines l WHERE l.so_id = :so AND l.tenant_id = :t
                """
            ),
            {"so": so_id, "t": user.tenant_id},
        ).mappings()
    }
    for l in body.lines:
        row = lines.get(l.so_line_id)
        if row is None:
            raise HTTPException(status_code=422, detail=f"Line {l.so_line_id} does not belong to this sales order")
        if l.quantity > row["quantity"] - row["shipped_qty"]:
            raise HTTPException(status_code=409,
                                detail=f"Cannot ship {fmt_qty(l.quantity)}: only {fmt_qty(row['quantity'] - row['shipped_qty'])} left on that line")

    shipment_number = next_number(db, user.tenant_id, "SH")
    db.execute(
        text(
            "INSERT INTO shipments (id, tenant_id, shipment_number, so_id, warehouse_id) "
            "VALUES (:id, :t, :num, :so, :w)"
        ),
        {"id": shipment_id, "t": user.tenant_id, "num": shipment_number, "so": so_id, "w": so["warehouse_id"]},
    )

    cogs, event_lines = ZERO, []
    for l in sorted(body.lines, key=lambda x: str(lines[x.so_line_id]["product_id"])):
        row = lines[l.so_line_id]
        line_id = uuid.uuid4()
        db.execute(
            text(
                "INSERT INTO shipment_lines (id, tenant_id, shipment_id, so_line_id, product_id, quantity) "
                "VALUES (:id, :t, :s, :sl, :p, :q)"
            ),
            {"id": line_id, "t": user.tenant_id, "s": shipment_id, "sl": l.so_line_id,
             "p": row["product_id"], "q": l.quantity},
        )
        if db.execute(
            text("UPDATE sales_order_lines SET shipped_qty = shipped_qty + :q WHERE id = :id AND shipped_qty + :q <= quantity"),
            {"q": l.quantity, "id": l.so_line_id},
        ).rowcount != 1:
            raise HTTPException(status_code=409, detail="Shipment exceeds the quantity ordered")
        try:
            moved = move_stock(
                db, tenant_id=user.tenant_id, user_id=user.id, product_id=row["product_id"],
                warehouse_id=so["warehouse_id"], movement_type="ISSUE", quantity=-l.quantity,
                unit_cost=None, standard_cost=ZERO, source_type="Shipment",
                source_id=shipment_id, source_line_id=line_id, consume_reservation=True,
            )
        except InsufficientStock as e:
            raise HTTPException(status_code=409, detail=str(e))
        cogs += money(l.quantity * moved["unit_cost"])
        event_lines.append({"product_id": row["product_id"], "quantity": l.quantity,
                            "unit_cost": moved["unit_cost"]})

    journal = None
    if cogs > 0:
        try:
            journal = post_entry(
                db, tenant_id=user.tenant_id, user_id=user.id, entry_date=dt.date.today(),
                description=f"Cost of goods sold: {shipment_number} for {so['so_number']}",
                source_type="Shipment", source_id=shipment_id,
                lines=[
                    {"account_code": "5000", "debit": cogs, "credit": ZERO, "memo": shipment_number},
                    {"account_code": "1300", "debit": ZERO, "credit": cogs, "memo": shipment_number},
                ],
            )
        except LedgerError as e:
            raise HTTPException(status_code=409, detail=f"Ledger posting failed: {e}")

    all_shipped = db.execute(
        text("SELECT bool_and(shipped_qty >= quantity) FROM sales_order_lines WHERE so_id = :so"),
        {"so": so_id},
    ).scalar()
    db.execute(
        text("UPDATE sales_orders SET status = CAST(:s AS so_status), version = version + 1 WHERE id = :id"),
        {"s": "SHIPPED" if all_shipped else "PARTIALLY_SHIPPED", "id": so_id},
    )

    payload = {"shipment_number": shipment_number, "so_number": so["so_number"], "cogs": cogs,
               "journal_entry": journal["entry_number"] if journal else None, "lines": event_lines}
    emit_event(db, tenant_id=user.tenant_id, aggregate_type="Shipment", aggregate_id=shipment_id,
               event_type="GoodsShipped", payload=payload)
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="SHIP_GOODS",
                entity_type="Shipment", entity_id=shipment_id, after=payload)
    db.commit()
    return False


def _shipment_view(db, tenant_id, shipment_id) -> dict:
    head = db.execute(
        text(
            """
            SELECT s.id, s.shipment_number, s.shipped_at, so.so_number, so.status AS so_status
            FROM shipments s JOIN sales_orders so ON so.id = s.so_id
            WHERE s.id = :id AND s.tenant_id = :t
            """
        ),
        {"id": shipment_id, "t": tenant_id},
    ).mappings().first()
    lines = db.execute(
        text(
            """
            SELECT sl.so_line_id, p.sku, sl.quantity,
                   (SELECT m.unit_cost FROM stock_movements m
                    WHERE m.tenant_id = sl.tenant_id AND m.source_type = 'Shipment'
                      AND m.source_id = sl.shipment_id AND m.product_id = sl.product_id LIMIT 1) AS unit_cost
            FROM shipment_lines sl JOIN products p ON p.id = sl.product_id
            WHERE sl.shipment_id = :id AND sl.tenant_id = :t ORDER BY p.sku
            """
        ),
        {"id": shipment_id, "t": tenant_id},
    ).mappings().all()
    je = db.execute(
        text("SELECT id, entry_number FROM journal_entries WHERE tenant_id = :t AND source_type = 'Shipment' AND source_id = :id"),
        {"t": tenant_id, "id": shipment_id},
    ).mappings().first()
    cogs = sum((money(l["quantity"] * (l["unit_cost"] or ZERO)) for l in lines), ZERO)
    return {**plain(head), "lines": [plain(l) for l in lines], "cost_of_goods_sold": str(cogs),
            "journal_entry": dict(je) if je else None}


@router.post("/sales-orders/{so_id}/ship", status_code=201)
def ship_goods(
    so_id: uuid.UUID,
    body: ShipIn,
    response: Response,
    idempotency_key: uuid.UUID | None = Header(default=None),
    user: CurrentUser = Depends(require_permission("sales.shipment.create")),
    db: Session = Depends(get_db),
):
    """Ship goods (partial shipments are fine). Stock leaves at average cost."""
    shipment_id = idempotency_key or uuid.uuid4()
    try:
        duplicate = _do_ship(db, user, so_id, shipment_id, body)
    except IntegrityError:
        db.rollback()
        if not db.execute(
            text("SELECT 1 FROM shipments WHERE id = :id AND tenant_id = :t AND so_id = :so"),
            {"id": shipment_id, "t": user.tenant_id, "so": so_id},
        ).first():
            raise HTTPException(status_code=409, detail="Conflict while recording the shipment; please retry")
        duplicate = True
    view = _shipment_view(db, user.tenant_id, shipment_id)
    view["duplicate"] = duplicate
    if duplicate:
        response.status_code = 200
    return view


# ----------------------------------------------------------------- invoices

def _do_invoice(db: Session, user: CurrentUser, so_id, invoice_id) -> bool:
    so = _lock_order(db, user.tenant_id, so_id)
    if db.execute(
        text("SELECT 1 FROM invoices WHERE id = :id AND tenant_id = :t AND so_id = :so"),
        {"id": invoice_id, "t": user.tenant_id, "so": so_id},
    ).first():
        return True
    if so["status"] not in ("PARTIALLY_SHIPPED", "SHIPPED"):
        raise HTTPException(status_code=409,
                            detail=f"Sales order is {so['status']}; goods must be shipped before invoicing")

    lines = db.execute(
        text(
            """
            SELECT l.id, l.product_id, l.shipped_qty - l.invoiced_qty AS qty, l.unit_price,
                   l.discount_pct, l.tax_rate, p.sku, p.name
            FROM sales_order_lines l JOIN products p ON p.id = l.product_id
            WHERE l.so_id = :so AND l.tenant_id = :t AND l.shipped_qty > l.invoiced_qty
            ORDER BY l.line_no
            """
        ),
        {"so": so_id, "t": user.tenant_id},
    ).mappings().all()
    if not lines:
        raise HTTPException(status_code=409, detail="Nothing left to invoice")

    customer = db.execute(
        text("SELECT id, payment_terms_days FROM partners WHERE id = :id AND tenant_id = :t"),
        {"id": so["customer_id"], "t": user.tenant_id},
    ).mappings().one()
    currency = db.execute(text("SELECT base_currency FROM tenants WHERE id = :t"), {"t": user.tenant_id}).scalar_one()

    prepared, subtotal, tax_total = [], ZERO, ZERO
    for i, l in enumerate(lines, start=1):
        net, tax = _amounts(l["qty"], l["unit_price"], l["discount_pct"], l["tax_rate"])
        subtotal += net
        tax_total += tax
        desc = l["name"] + (f" ({l['discount_pct']}% discount)" if l["discount_pct"] > 0 else "")
        prepared.append({"id": uuid.uuid4(), "t": user.tenant_id, "inv": invoice_id, "n": i,
                         "p": l["product_id"], "d": desc, "q": l["qty"], "price": l["unit_price"],
                         "tax": l["tax_rate"], "total": net, "sol": l["id"]})
    total = subtotal + tax_total

    invoice_number = next_number(db, user.tenant_id, "INV")
    today = dt.date.today()

    journal = None
    if total > 0:
        je_lines = [
            {"account_code": "1100", "debit": total, "credit": ZERO,
             "partner_id": so["customer_id"], "memo": f"Invoice {invoice_number}"},
            {"account_code": "4000", "debit": ZERO, "credit": subtotal, "memo": f"Revenue {so['so_number']}"},
        ]
        if tax_total > 0:
            je_lines.append({"account_code": "2200", "debit": ZERO, "credit": tax_total,
                             "memo": f"Sales tax {invoice_number}"})
        try:
            journal = post_entry(
                db, tenant_id=user.tenant_id, user_id=user.id, entry_date=today,
                description=f"Invoice {invoice_number} for {so['so_number']}",
                source_type="Invoice", source_id=invoice_id, lines=je_lines,
            )
        except LedgerError as e:
            raise HTTPException(status_code=409, detail=f"Ledger posting failed: {e}")

    db.execute(
        text(
            """
            INSERT INTO invoices
                (id, tenant_id, invoice_number, so_id, customer_id, status, issue_date, due_date,
                 currency, subtotal, tax_total, total_amount, journal_entry_id)
            VALUES (:id, :t, :num, :so, :c, 'ISSUED', :issue, :due, :cur, :sub, :tax, :total, :je)
            """
        ),
        {"id": invoice_id, "t": user.tenant_id, "num": invoice_number, "so": so_id,
         "c": so["customer_id"], "issue": today,
         "due": today + dt.timedelta(days=customer["payment_terms_days"]), "cur": currency,
         "sub": subtotal, "tax": tax_total, "total": total, "je": journal["id"] if journal else None},
    )
    db.execute(
        text(
            """
            INSERT INTO invoice_lines
                (id, tenant_id, invoice_id, line_no, product_id, description, quantity,
                 unit_price, tax_rate, line_total, so_line_id)
            VALUES (:id, :t, :inv, :n, :p, :d, :q, :price, :tax, :total, :sol)
            """
        ),
        prepared,
    )
    for row in prepared:
        if db.execute(
            text("UPDATE sales_order_lines SET invoiced_qty = invoiced_qty + :q WHERE id = :id AND invoiced_qty + :q <= shipped_qty"),
            {"q": row["q"], "id": row["sol"]},
        ).rowcount != 1:
            raise HTTPException(status_code=409, detail="Invoice exceeds the shipped quantity")

    done = db.execute(
        text("SELECT bool_and(shipped_qty >= quantity AND invoiced_qty >= quantity) FROM sales_order_lines WHERE so_id = :so"),
        {"so": so_id},
    ).scalar()
    if done:
        db.execute(text("UPDATE sales_orders SET status = 'INVOICED', version = version + 1 WHERE id = :id"), {"id": so_id})

    payload = {"invoice_number": invoice_number, "so_number": so["so_number"], "subtotal": subtotal,
               "tax_total": tax_total, "total": total,
               "journal_entry": journal["entry_number"] if journal else None}
    emit_event(db, tenant_id=user.tenant_id, aggregate_type="Invoice", aggregate_id=invoice_id,
               event_type="InvoiceIssued", payload=payload)
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="ISSUE_INVOICE",
                entity_type="Invoice", entity_id=invoice_id, after=payload)
    db.commit()
    return False


def _fetch_invoice(db: Session, tenant_id, invoice_id) -> dict:
    head = db.execute(
        text(
            """
            SELECT i.id, i.invoice_number, i.status, i.issue_date, i.due_date, i.currency,
                   i.subtotal, i.tax_total, i.total_amount, i.amount_paid,
                   CASE WHEN i.status = 'VOID' THEN 0 ELSE i.total_amount - i.amount_paid END AS balance_due,
                   so.so_number, c.code AS customer_code, c.name AS customer_name,
                   je.entry_number AS journal_entry
            FROM invoices i
            LEFT JOIN sales_orders so ON so.id = i.so_id
            JOIN partners c ON c.id = i.customer_id
            LEFT JOIN journal_entries je ON je.id = i.journal_entry_id
            WHERE i.id = :id AND i.tenant_id = :t
            """
        ),
        {"id": invoice_id, "t": tenant_id},
    ).mappings().first()
    if head is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    lines = db.execute(
        text(
            "SELECT line_no, description, quantity, unit_price, tax_rate, line_total "
            "FROM invoice_lines WHERE invoice_id = :id AND tenant_id = :t ORDER BY line_no"
        ),
        {"id": invoice_id, "t": tenant_id},
    ).mappings().all()
    payments = db.execute(
        text("SELECT id, amount, method, reference, paid_at FROM payments WHERE invoice_id = :id AND tenant_id = :t ORDER BY paid_at"),
        {"id": invoice_id, "t": tenant_id},
    ).mappings().all()
    return {**plain(head), "lines": [plain(l) for l in lines], "payments": [plain(p) for p in payments]}


@router.post("/sales-orders/{so_id}/invoice", status_code=201)
def invoice_order(
    so_id: uuid.UUID,
    response: Response,
    idempotency_key: uuid.UUID | None = Header(default=None),
    user: CurrentUser = Depends(require_permission("sales.invoice.issue")),
    db: Session = Depends(get_db),
):
    """Invoice everything that has been shipped and not yet invoiced."""
    invoice_id = idempotency_key or uuid.uuid4()
    try:
        duplicate = _do_invoice(db, user, so_id, invoice_id)
    except IntegrityError:
        db.rollback()
        if not db.execute(
            text("SELECT 1 FROM invoices WHERE id = :id AND tenant_id = :t AND so_id = :so"),
            {"id": invoice_id, "t": user.tenant_id, "so": so_id},
        ).first():
            raise HTTPException(status_code=409, detail="Conflict while issuing the invoice; please retry")
        duplicate = True
    view = _fetch_invoice(db, user.tenant_id, invoice_id)
    view["duplicate"] = duplicate
    if duplicate:
        response.status_code = 200
    return view


@router.get("/invoices")
def list_invoices(
    status: Literal["ISSUED", "PARTIALLY_PAID", "PAID", "VOID"] | None = None,
    customer_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(require_permission("sales.order.read")),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        text(
            """
            SELECT i.id, i.invoice_number, i.status, i.issue_date, i.due_date, i.total_amount,
                   i.amount_paid, CASE WHEN i.status = 'VOID' THEN 0 ELSE i.total_amount - i.amount_paid END AS balance_due,
                   c.code AS customer_code
            FROM invoices i JOIN partners c ON c.id = i.customer_id
            WHERE i.tenant_id = :t
              AND (CAST(:status AS text) IS NULL OR i.status = CAST(:status AS invoice_status))
              AND (CAST(:cust AS uuid) IS NULL OR i.customer_id = CAST(:cust AS uuid))
            ORDER BY i.created_at DESC, i.id
            LIMIT :limit OFFSET :offset
            """
        ),
        {"t": user.tenant_id, "status": status, "cust": customer_id, "limit": limit, "offset": offset},
    ).mappings().all()
    return [plain(r) for r in rows]


@router.get("/invoices/{invoice_id}")
def get_invoice(
    invoice_id: uuid.UUID,
    user: CurrentUser = Depends(require_permission("sales.order.read")),
    db: Session = Depends(get_db),
):
    return _fetch_invoice(db, user.tenant_id, invoice_id)


@router.post("/invoices/{invoice_id}/void")
def void_invoice(
    invoice_id: uuid.UUID,
    user: CurrentUser = Depends(require_permission("sales.invoice.issue")),
    db: Session = Depends(get_db),
):
    """Cancel an unpaid invoice: reverse its posting and let the goods be invoiced again."""
    args = {"id": invoice_id, "t": user.tenant_id}
    so_id = db.execute(text("SELECT so_id FROM invoices WHERE id = :id AND tenant_id = :t"), args).scalar()
    if so_id is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    _lock_order(db, user.tenant_id, so_id)  # same lock order as issuing
    inv = db.execute(text(
        "SELECT invoice_number, status, customer_id, subtotal, tax_total, total_amount, amount_paid "
        "FROM invoices WHERE id = :id AND tenant_id = :t FOR UPDATE"), args).mappings().one()
    if inv["status"] != "ISSUED" or inv["amount_paid"] != 0:
        raise HTTPException(status_code=409, detail="Only an unpaid, issued invoice can be voided")

    if inv["total_amount"] > 0:
        lines = [
            {"account_code": "4000", "debit": inv["subtotal"], "credit": ZERO},
            {"account_code": "1100", "debit": ZERO, "credit": inv["total_amount"],
             "partner_id": inv["customer_id"]},
        ]
        if inv["tax_total"] > 0:
            lines.append({"account_code": "2200", "debit": inv["tax_total"], "credit": ZERO})
        try:
            post_entry(db, tenant_id=user.tenant_id, user_id=user.id, entry_date=dt.date.today(),
                       description=f"Void of invoice {inv['invoice_number']}",
                       source_type="InvoiceVoid", source_id=invoice_id, lines=lines)
        except LedgerError as e:
            raise HTTPException(status_code=409, detail=f"Ledger posting failed: {e}")

    db.execute(text(
        "UPDATE sales_order_lines l SET invoiced_qty = l.invoiced_qty - il.quantity "
        "FROM invoice_lines il WHERE il.so_line_id = l.id AND il.invoice_id = :id AND il.tenant_id = :t"), args)
    db.execute(text("UPDATE sales_orders SET status = 'SHIPPED', version = version + 1 "
                    "WHERE id = :so AND status = 'INVOICED'"), {"so": so_id})
    db.execute(text("UPDATE invoices SET status = 'VOID' WHERE id = :id AND tenant_id = :t"), args)
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="VOID_INVOICE",
                entity_type="Invoice", entity_id=invoice_id)
    db.commit()
    return _fetch_invoice(db, user.tenant_id, invoice_id)


# ----------------------------------------------------------------- payments

class PaymentIn(BaseModel):
    amount: Qty
    method: Literal["BANK", "CASH", "CARD"] = "BANK"
    reference: str | None = Field(default=None, max_length=100, description="e.g. bank transfer reference")


def _payment_view(db, tenant_id, payment_id) -> dict:
    row = db.execute(
        text(
            """
            SELECT p.id, p.amount, p.method, p.reference, p.paid_at,
                   i.invoice_number, i.status AS invoice_status, i.total_amount,
                   i.amount_paid, CASE WHEN i.status = 'VOID' THEN 0 ELSE i.total_amount - i.amount_paid END AS balance_due,
                   je.entry_number AS journal_entry
            FROM payments p
            JOIN invoices i ON i.id = p.invoice_id
            LEFT JOIN journal_entries je ON je.id = p.journal_entry_id
            WHERE p.id = :id AND p.tenant_id = :t
            """
        ),
        {"id": payment_id, "t": tenant_id},
    ).mappings().first()
    return plain(row)


def _do_payment(db: Session, user: CurrentUser, invoice_id, payment_id, body: PaymentIn) -> bool:
    inv = db.execute(
        text(
            "SELECT id, invoice_number, customer_id, status, total_amount, amount_paid "
            "FROM invoices WHERE id = :id AND tenant_id = :t FOR UPDATE"
        ),
        {"id": invoice_id, "t": user.tenant_id},
    ).mappings().first()
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")

    if db.execute(
        text("SELECT 1 FROM payments WHERE id = :id AND tenant_id = :t AND invoice_id = :inv"),
        {"id": payment_id, "t": user.tenant_id, "inv": invoice_id},
    ).first():
        return True

    if inv["status"] not in ("ISSUED", "PARTIALLY_PAID"):
        raise HTTPException(status_code=409, detail=f"Invoice is {inv['status']}; it cannot take a payment")
    balance = inv["total_amount"] - inv["amount_paid"]
    if body.amount > balance:
        raise HTTPException(status_code=409, detail=f"Payment of {fmt_money(body.amount)} exceeds the balance due of {fmt_money(balance)}")

    journal = post_entry(
        db, tenant_id=user.tenant_id, user_id=user.id, entry_date=dt.date.today(),
        description=f"Payment received for {inv['invoice_number']}",
        source_type="Payment", source_id=payment_id,
        lines=[
            {"account_code": "1000", "debit": body.amount, "credit": ZERO,
             "memo": f"{body.method} {body.reference or ''}".strip()},
            {"account_code": "1100", "debit": ZERO, "credit": body.amount,
             "partner_id": inv["customer_id"], "memo": f"Settles {inv['invoice_number']}"},
        ],
    )
    db.execute(
        text(
            """
            INSERT INTO payments (id, tenant_id, invoice_id, amount, method, reference, journal_entry_id)
            VALUES (:id, :t, :inv, :a, :m, :ref, :je)
            """
        ),
        {"id": payment_id, "t": user.tenant_id, "inv": invoice_id, "a": body.amount,
         "m": body.method, "ref": body.reference, "je": journal["id"]},
    )
    # Guarded: the invoice can never be paid beyond its total, even under a race.
    if db.execute(
        text(
            """
            UPDATE invoices
            SET amount_paid = amount_paid + :a,
                status = CASE WHEN amount_paid + :a >= total_amount
                              THEN CAST('PAID' AS invoice_status)
                              ELSE CAST('PARTIALLY_PAID' AS invoice_status) END
            WHERE id = :id AND amount_paid + :a <= total_amount
            """
        ),
        {"a": body.amount, "id": invoice_id},
    ).rowcount != 1:
        raise HTTPException(status_code=409, detail="Payment exceeds the balance due")

    payload = {"invoice_number": inv["invoice_number"], "amount": body.amount, "method": body.method,
               "journal_entry": journal["entry_number"]}
    emit_event(db, tenant_id=user.tenant_id, aggregate_type="Invoice", aggregate_id=invoice_id,
               event_type="PaymentReceived", payload=payload)
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="RECORD_PAYMENT",
                entity_type="Payment", entity_id=payment_id, after=payload)
    db.commit()
    return False


@router.post("/invoices/{invoice_id}/payments", status_code=201)
def record_payment(
    invoice_id: uuid.UUID,
    body: PaymentIn,
    response: Response,
    idempotency_key: uuid.UUID | None = Header(default=None),
    user: CurrentUser = Depends(require_permission("sales.payment.record")),
    db: Session = Depends(get_db),
):
    """Record money received. Partial payments are fine; overpayment is refused."""
    payment_id = idempotency_key or uuid.uuid4()
    try:
        duplicate = _do_payment(db, user, invoice_id, payment_id, body)
    except LedgerError as e:
        raise HTTPException(status_code=409, detail=f"Ledger posting failed: {e}")
    except IntegrityError:
        db.rollback()
        if not db.execute(
            text("SELECT 1 FROM payments WHERE id = :id AND tenant_id = :t AND invoice_id = :inv"),
            {"id": payment_id, "t": user.tenant_id, "inv": invoice_id},
        ).first():
            raise HTTPException(status_code=409, detail="Conflict while recording the payment; please retry")
        duplicate = True
    view = _payment_view(db, user.tenant_id, payment_id)
    view["duplicate"] = duplicate
    if duplicate:
        response.status_code = 200
    return view
