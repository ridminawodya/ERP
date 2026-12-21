"""Purchasing: suppliers, purchase orders, and goods receipts.

Receiving goods is ONE database transaction that:
  1. records the receipt and updates the purchase order,
  2. adds stock (moving-average cost),
  3. posts   Dr 1300 Inventory / Cr 2000 Accounts Payable   to the ledger,
  4. writes the outbox event and the audit entry.
If any step fails, none of it happens.
"""
import datetime as dt
import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.common import fmt_qty
from app.db import get_db
from app.deps import CurrentUser, require_permission
from app.ledger import LedgerError, post_entry
from app.numbering import next_number
from app.outbox import emit_event
from app.stock_service import InsufficientStock, move_stock

router = APIRouter(tags=["purchasing"])

Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=4)]
Qty = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=4)]
ZERO = Decimal("0")


def _money(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _plain(row) -> dict:
    return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in dict(row).items()}


# --------------------------------------------------------------- suppliers

class SupplierIn(BaseModel):
    code: str = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9_-]+$", examples=["ACME-SUP"])
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    payment_terms_days: int = Field(default=30, ge=0, le=365)


@router.post("/suppliers", status_code=201)
def create_supplier(
    body: SupplierIn,
    user: CurrentUser = Depends(require_permission("purchasing.order.create")),
    db: Session = Depends(get_db),
):
    supplier_id = uuid.uuid4()
    code = body.code.upper()
    try:
        db.execute(
            text(
                """
                INSERT INTO partners
                    (id, tenant_id, code, name, is_customer, is_supplier, email, phone, payment_terms_days)
                VALUES (:id, :t, :code, :name, false, true, :email, :phone, :terms)
                """
            ),
            {"id": supplier_id, "t": user.tenant_id, "code": code, "name": body.name,
             "email": body.email, "phone": body.phone, "terms": body.payment_terms_days},
        )
        write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="CREATE",
                    entity_type="Supplier", entity_id=supplier_id,
                    after={"code": code, "name": body.name})
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"Partner code {code} already exists")
    return {"id": supplier_id, "code": code, "name": body.name}


@router.get("/suppliers")
def list_suppliers(
    user: CurrentUser = Depends(require_permission("purchasing.order.read")),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        text(
            "SELECT id, code, name, email, phone, payment_terms_days FROM partners "
            "WHERE tenant_id = :t AND is_supplier AND is_active ORDER BY code"
        ),
        {"t": user.tenant_id},
    ).mappings().all()
    return [dict(r) for r in rows]


# --------------------------------------------------------- purchase orders

class POLineIn(BaseModel):
    product_id: uuid.UUID
    quantity: Qty
    unit_price: Money


class POIn(BaseModel):
    supplier_id: uuid.UUID
    expected_date: dt.date | None = None
    lines: list[POLineIn] = Field(min_length=1, max_length=200)


POStatus = Literal["DRAFT", "APPROVED", "PARTIALLY_RECEIVED", "RECEIVED", "CANCELLED"]


def _fetch_po(db: Session, tenant_id: uuid.UUID, po_id: uuid.UUID) -> dict:
    head = db.execute(
        text(
            """
            SELECT po.id, po.po_number, po.status, po.order_date, po.expected_date,
                   po.currency, po.total_amount, po.approved_by,
                   s.id AS supplier_id, s.code AS supplier_code, s.name AS supplier_name
            FROM purchase_orders po
            JOIN partners s ON s.id = po.supplier_id
            WHERE po.tenant_id = :t AND po.id = :id
            """
        ),
        {"t": tenant_id, "id": po_id},
    ).mappings().first()
    if head is None:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    lines = db.execute(
        text(
            """
            SELECT l.id, l.line_no, p.sku, p.name AS product_name, l.product_id,
                   l.quantity, l.received_qty, l.quantity - l.received_qty AS outstanding,
                   l.unit_price, ROUND(l.quantity * l.unit_price, 4) AS line_total
            FROM purchase_order_lines l
            JOIN products p ON p.id = l.product_id
            WHERE l.tenant_id = :t AND l.po_id = :id
            ORDER BY l.line_no
            """
        ),
        {"t": tenant_id, "id": po_id},
    ).mappings().all()
    receipts = db.execute(
        text(
            "SELECT id, receipt_number, received_at FROM goods_receipts "
            "WHERE tenant_id = :t AND po_id = :id ORDER BY received_at"
        ),
        {"t": tenant_id, "id": po_id},
    ).mappings().all()
    return {**_plain(head), "lines": [_plain(l) for l in lines],
            "receipts": [dict(r) for r in receipts]}


@router.post("/purchase-orders", status_code=201)
def create_purchase_order(
    body: POIn,
    user: CurrentUser = Depends(require_permission("purchasing.order.create")),
    db: Session = Depends(get_db),
):
    supplier = db.execute(
        text("SELECT id FROM partners WHERE id = :id AND tenant_id = :t AND is_supplier AND is_active"),
        {"id": body.supplier_id, "t": user.tenant_id},
    ).first()
    if supplier is None:
        raise HTTPException(status_code=404, detail="Supplier not found")

    wanted = {l.product_id for l in body.lines}
    found = set(
        db.execute(
            text("SELECT id FROM products WHERE tenant_id = :t AND is_active AND is_stocked AND id = ANY(:ids)"),
            {"t": user.tenant_id, "ids": list(wanted)},
        ).scalars().all()
    )
    if found != wanted:
        raise HTTPException(status_code=422,
                            detail="One or more products are unknown, inactive, or not stocked items")

    currency = db.execute(
        text("SELECT base_currency FROM tenants WHERE id = :t"), {"t": user.tenant_id}
    ).scalar_one()
    total = sum((_money(l.quantity * l.unit_price) for l in body.lines), ZERO)

    po_id = uuid.uuid4()
    po_number = next_number(db, user.tenant_id, "PO")
    db.execute(
        text(
            """
            INSERT INTO purchase_orders
                (id, tenant_id, po_number, supplier_id, status, expected_date,
                 currency, total_amount, created_by)
            VALUES (:id, :t, :num, :sup, 'DRAFT', :exp, :cur, :total, :u)
            """
        ),
        {"id": po_id, "t": user.tenant_id, "num": po_number, "sup": body.supplier_id,
         "exp": body.expected_date, "cur": currency, "total": total, "u": user.id},
    )
    db.execute(
        text(
            """
            INSERT INTO purchase_order_lines
                (id, tenant_id, po_id, line_no, product_id, quantity, unit_price)
            VALUES (:id, :t, :po, :n, :p, :q, :price)
            """
        ),
        [{"id": uuid.uuid4(), "t": user.tenant_id, "po": po_id, "n": i, "p": l.product_id,
          "q": l.quantity, "price": l.unit_price} for i, l in enumerate(body.lines, start=1)],
    )
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="CREATE",
                entity_type="PurchaseOrder", entity_id=po_id,
                after={"po_number": po_number, "total": total, "lines": len(body.lines)})
    emit_event(db, tenant_id=user.tenant_id, aggregate_type="PurchaseOrder", aggregate_id=po_id,
               event_type="PurchaseOrderCreated", payload={"po_number": po_number, "total": total})
    db.commit()
    return _fetch_po(db, user.tenant_id, po_id)


@router.get("/purchase-orders")
def list_purchase_orders(
    status: POStatus | None = None,
    supplier_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(require_permission("purchasing.order.read")),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        text(
            """
            SELECT po.id, po.po_number, po.status, po.order_date, po.expected_date,
                   po.total_amount, po.currency, s.code AS supplier_code, s.name AS supplier_name
            FROM purchase_orders po
            JOIN partners s ON s.id = po.supplier_id
            WHERE po.tenant_id = :t
              AND (CAST(:status AS text) IS NULL OR po.status = CAST(:status AS po_status))
              AND (CAST(:sup AS uuid) IS NULL OR po.supplier_id = CAST(:sup AS uuid))
            ORDER BY po.created_at DESC, po.id
            LIMIT :limit OFFSET :offset
            """
        ),
        {"t": user.tenant_id, "status": status, "sup": supplier_id, "limit": limit, "offset": offset},
    ).mappings().all()
    return [_plain(r) for r in rows]


@router.get("/purchase-orders/{po_id}")
def get_purchase_order(
    po_id: uuid.UUID,
    user: CurrentUser = Depends(require_permission("purchasing.order.read")),
    db: Session = Depends(get_db),
):
    return _fetch_po(db, user.tenant_id, po_id)


def _transition(db, user, po_id, *, allowed_from: list[str], to: str, action: str, event: str):
    # One atomic UPDATE: it only matches if the order is in an allowed state,
    # so two people clicking "approve" at once can't both win.
    row = db.execute(
        text(
            """
            UPDATE purchase_orders
            SET status = CAST(:to AS po_status),
                approved_by = CASE WHEN :to = 'APPROVED' THEN :u ELSE approved_by END,
                version = version + 1
            WHERE id = :id AND tenant_id = :t AND status = ANY(CAST(:allowed AS po_status[]))
            RETURNING po_number
            """
        ),
        {"to": to, "u": user.id, "id": po_id, "t": user.tenant_id, "allowed": allowed_from},
    ).first()
    if row is None:
        current = db.execute(
            text("SELECT status FROM purchase_orders WHERE id = :id AND tenant_id = :t"),
            {"id": po_id, "t": user.tenant_id},
        ).scalar()
        if current is None:
            raise HTTPException(status_code=404, detail="Purchase order not found")
        raise HTTPException(status_code=409, detail=f"Purchase order is {current}; cannot {action} it")
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action=action.upper(),
                entity_type="PurchaseOrder", entity_id=po_id, after={"status": to})
    emit_event(db, tenant_id=user.tenant_id, aggregate_type="PurchaseOrder", aggregate_id=po_id,
               event_type=event, payload={"po_number": row[0], "status": to})
    db.commit()
    return _fetch_po(db, user.tenant_id, po_id)


@router.post("/purchase-orders/{po_id}/approve")
def approve_purchase_order(
    po_id: uuid.UUID,
    user: CurrentUser = Depends(require_permission("purchasing.order.approve")),
    db: Session = Depends(get_db),
):
    return _transition(db, user, po_id, allowed_from=["DRAFT"], to="APPROVED",
                       action="approve", event="PurchaseOrderApproved")


@router.post("/purchase-orders/{po_id}/cancel")
def cancel_purchase_order(
    po_id: uuid.UUID,
    user: CurrentUser = Depends(require_permission("purchasing.order.create")),
    db: Session = Depends(get_db),
):
    """Only orders with nothing received yet can be cancelled."""
    return _transition(db, user, po_id, allowed_from=["DRAFT", "APPROVED"], to="CANCELLED",
                       action="cancel", event="PurchaseOrderCancelled")


# ----------------------------------------------------------- goods receipts

class ReceiptLineIn(BaseModel):
    po_line_id: uuid.UUID
    quantity: Qty


class ReceiveGoodsIn(BaseModel):
    warehouse_id: uuid.UUID
    lines: list[ReceiptLineIn] = Field(min_length=1, max_length=200)


def _receipt_view(db: Session, tenant_id: uuid.UUID, receipt_id: uuid.UUID) -> dict:
    head = db.execute(
        text(
            """
            SELECT gr.id, gr.receipt_number, gr.received_at, po.id AS po_id, po.po_number,
                   po.status AS po_status, w.code AS warehouse_code
            FROM goods_receipts gr
            JOIN purchase_orders po ON po.id = gr.po_id
            JOIN warehouses w ON w.id = gr.warehouse_id
            WHERE gr.id = :id AND gr.tenant_id = :t
            """
        ),
        {"id": receipt_id, "t": tenant_id},
    ).mappings().first()
    lines = db.execute(
        text(
            """
            SELECT grl.po_line_id, p.sku, grl.quantity, grl.unit_cost,
                   ROUND(grl.quantity * grl.unit_cost, 4) AS line_value
            FROM goods_receipt_lines grl JOIN products p ON p.id = grl.product_id
            WHERE grl.receipt_id = :id AND grl.tenant_id = :t ORDER BY p.sku
            """
        ),
        {"id": receipt_id, "t": tenant_id},
    ).mappings().all()
    je = db.execute(
        text(
            "SELECT id, entry_number FROM journal_entries "
            "WHERE tenant_id = :t AND source_type = 'GoodsReceipt' AND source_id = :id"
        ),
        {"t": tenant_id, "id": receipt_id},
    ).mappings().first()
    total = sum((_money(l["quantity"] * l["unit_cost"]) for l in lines), ZERO)
    return {**_plain(head), "lines": [_plain(l) for l in lines], "total_value": str(total),
            "journal_entry": dict(je) if je else None}


def _do_receive(db: Session, user: CurrentUser, po_id, receipt_id, body: ReceiveGoodsIn) -> bool:
    """Returns True if this receipt id was already recorded (idempotent replay)."""
    # Lock the PO row: concurrent receipts for the same order take turns.
    po = db.execute(
        text(
            "SELECT id, po_number, status, supplier_id FROM purchase_orders "
            "WHERE id = :id AND tenant_id = :t FOR UPDATE"
        ),
        {"id": po_id, "t": user.tenant_id},
    ).mappings().first()
    if po is None:
        raise HTTPException(status_code=404, detail="Purchase order not found")

    if db.execute(
        text("SELECT 1 FROM goods_receipts WHERE id = :id AND tenant_id = :t AND po_id = :po"),
        {"id": receipt_id, "t": user.tenant_id, "po": po_id},
    ).first():
        return True

    if po["status"] not in ("APPROVED", "PARTIALLY_RECEIVED"):
        raise HTTPException(status_code=409,
                            detail=f"Purchase order is {po['status']}; goods can only be received against an approved order")

    if db.execute(
        text("SELECT 1 FROM warehouses WHERE id = :id AND tenant_id = :t"),
        {"id": body.warehouse_id, "t": user.tenant_id},
    ).first() is None:
        raise HTTPException(status_code=404, detail="Warehouse not found")

    wanted_ids = [l.po_line_id for l in body.lines]
    if len(set(wanted_ids)) != len(wanted_ids):
        raise HTTPException(status_code=422, detail="Each purchase order line may appear only once per receipt")

    po_lines = {
        r["id"]: r
        for r in db.execute(
            text(
                """
                SELECT l.id, l.product_id, l.quantity, l.received_qty, l.unit_price, p.standard_cost
                FROM purchase_order_lines l JOIN products p ON p.id = l.product_id
                WHERE l.po_id = :po AND l.tenant_id = :t
                """
            ),
            {"po": po_id, "t": user.tenant_id},
        ).mappings()
    }
    for line in body.lines:
        pl = po_lines.get(line.po_line_id)
        if pl is None:
            raise HTTPException(status_code=422, detail=f"Line {line.po_line_id} does not belong to this purchase order")
        outstanding = pl["quantity"] - pl["received_qty"]
        if line.quantity > outstanding:
            raise HTTPException(status_code=409,
                                detail=f"Cannot receive {fmt_qty(line.quantity)}: only {fmt_qty(outstanding)} outstanding on that line")

    receipt_number = next_number(db, user.tenant_id, "GR")
    db.execute(
        text(
            """
            INSERT INTO goods_receipts (id, tenant_id, receipt_number, po_id, warehouse_id, received_by)
            VALUES (:id, :t, :num, :po, :w, :u)
            """
        ),
        {"id": receipt_id, "t": user.tenant_id, "num": receipt_number, "po": po_id,
         "w": body.warehouse_id, "u": user.id},
    )

    total_value = ZERO
    event_lines = []
    # Touch stock rows in a fixed order so two receipts can never deadlock each other.
    for line in sorted(body.lines, key=lambda l: str(po_lines[l.po_line_id]["product_id"])):
        pl = po_lines[line.po_line_id]
        line_id = uuid.uuid4()
        db.execute(
            text(
                """
                INSERT INTO goods_receipt_lines
                    (id, tenant_id, receipt_id, po_line_id, product_id, quantity, unit_cost)
                VALUES (:id, :t, :r, :pl, :p, :q, :c)
                """
            ),
            {"id": line_id, "t": user.tenant_id, "r": receipt_id, "pl": line.po_line_id,
             "p": pl["product_id"], "q": line.quantity, "c": pl["unit_price"]},
        )
        # Backstop for the check above, in case of any race: refuses over-receipt.
        updated = db.execute(
            text(
                "UPDATE purchase_order_lines SET received_qty = received_qty + :q "
                "WHERE id = :id AND received_qty + :q <= quantity"
            ),
            {"q": line.quantity, "id": line.po_line_id},
        ).rowcount
        if updated != 1:
            raise HTTPException(status_code=409, detail="Receipt exceeds the outstanding quantity")

        try:
            moved = move_stock(
                db, tenant_id=user.tenant_id, user_id=user.id, product_id=pl["product_id"],
                warehouse_id=body.warehouse_id, movement_type="RECEIPT", quantity=line.quantity,
                unit_cost=pl["unit_price"], standard_cost=pl["standard_cost"],
                source_type="GoodsReceipt", source_id=receipt_id, source_line_id=line_id,
            )
        except InsufficientStock as e:  # cannot happen for a receipt; defensive
            raise HTTPException(status_code=409, detail=str(e))
        total_value += _money(line.quantity * pl["unit_price"])
        event_lines.append({"product_id": pl["product_id"], "quantity": line.quantity,
                            "unit_cost": pl["unit_price"], "on_hand_after": moved["on_hand"]})

    journal = None
    if total_value > 0:
        try:
            journal = post_entry(
                db, tenant_id=user.tenant_id, user_id=user.id, entry_date=dt.date.today(),
                description=f"Goods receipt {receipt_number} against {po['po_number']}",
                source_type="GoodsReceipt", source_id=receipt_id,
                lines=[
                    {"account_code": "1300", "debit": total_value, "credit": ZERO,
                     "memo": f"Stock received: {receipt_number}"},
                    {"account_code": "2000", "debit": ZERO, "credit": total_value,
                     "partner_id": po["supplier_id"], "memo": f"Payable for {po['po_number']}"},
                ],
            )
        except LedgerError as e:
            # Nothing is committed, so the stock is NOT received either.
            raise HTTPException(status_code=409, detail=f"Ledger posting failed: {e}")

    all_received = db.execute(
        text("SELECT bool_and(received_qty >= quantity) FROM purchase_order_lines WHERE po_id = :po"),
        {"po": po_id},
    ).scalar()
    new_status = "RECEIVED" if all_received else "PARTIALLY_RECEIVED"
    db.execute(
        text("UPDATE purchase_orders SET status = CAST(:s AS po_status), version = version + 1 WHERE id = :id"),
        {"s": new_status, "id": po_id},
    )

    payload = {"receipt_number": receipt_number, "po_number": po["po_number"],
               "warehouse_id": body.warehouse_id, "total_value": total_value,
               "journal_entry": journal["entry_number"] if journal else None, "lines": event_lines}
    emit_event(db, tenant_id=user.tenant_id, aggregate_type="GoodsReceipt", aggregate_id=receipt_id,
               event_type="GoodsReceived", payload=payload)
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="RECEIVE_GOODS",
                entity_type="GoodsReceipt", entity_id=receipt_id, after=payload)
    db.commit()
    return False


@router.post("/purchase-orders/{po_id}/receive", status_code=201)
def receive_goods(
    po_id: uuid.UUID,
    body: ReceiveGoodsIn,
    response: Response,
    idempotency_key: uuid.UUID | None = Header(default=None),
    user: CurrentUser = Depends(require_permission("purchasing.receipt.create")),
    db: Session = Depends(get_db),
):
    """Receive goods against an approved order (partial receipts are fine).
    Send an Idempotency-Key header (any UUID) so a retried request can't receive twice."""
    receipt_id = idempotency_key or uuid.uuid4()
    try:
        duplicate = _do_receive(db, user, po_id, receipt_id, body)
    except IntegrityError:
        # A same-key request raced us and committed first.
        db.rollback()
        exists = db.execute(
            text("SELECT 1 FROM goods_receipts WHERE id = :id AND tenant_id = :t AND po_id = :po"),
            {"id": receipt_id, "t": user.tenant_id, "po": po_id},
        ).first()
        if not exists:
            raise HTTPException(status_code=409, detail="Conflict while recording the receipt; please retry")
        duplicate = True

    view = _receipt_view(db, user.tenant_id, receipt_id)
    view["duplicate"] = duplicate
    if duplicate:
        response.status_code = 200
    return view
