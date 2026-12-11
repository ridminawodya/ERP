"""Inventory: products, warehouses, and stock movements.

Rules enforced here (and by the database as a safety net):
  * every query is scoped to the caller's tenant
  * stock_movements is append-only; stock_levels is updated in the same transaction
  * stock can never go negative (guarded UPDATE + CHECK constraint)
  * a retried request with the same Idempotency-Key never moves stock twice
"""
import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.db import get_db
from app.deps import CurrentUser, require_permission
from app.outbox import emit_event

router = APIRouter(tags=["inventory"])

Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=4)]
Qty = Annotated[Decimal, Field(gt=0, max_digits=14, decimal_places=4)]
SignedQty = Annotated[Decimal, Field(max_digits=14, decimal_places=4)]


def _plain(row) -> dict:
    """Row -> JSON-friendly dict. Decimals become strings so no precision is lost."""
    return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in dict(row).items()}


# ---------------------------------------------------------------- products

class ProductIn(BaseModel):
    sku: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$", examples=["WIDGET-001"])
    name: str = Field(min_length=1, max_length=200)
    unit: str = Field(default="pcs", min_length=1, max_length=20)
    sale_price: Money = Decimal("0")
    standard_cost: Money = Decimal("0")
    reorder_level: Money = Decimal("0")
    is_stocked: bool = True


class ProductUpdate(BaseModel):
    """SKU is immutable. Send only the fields you want to change."""
    name: str | None = Field(default=None, min_length=1, max_length=200)
    unit: str | None = Field(default=None, min_length=1, max_length=20)
    sale_price: Money | None = None
    standard_cost: Money | None = None
    reorder_level: Money | None = None
    is_active: bool | None = None


PRODUCT_SELECT = """
    p.id, p.sku, p.name, p.unit, p.is_stocked, p.is_active,
    p.sale_price, p.standard_cost, p.reorder_level,
    COALESCE((SELECT SUM(sl.on_hand) FROM stock_levels sl
              WHERE sl.tenant_id = p.tenant_id AND sl.product_id = p.id), 0) AS total_on_hand
"""


def _fetch_product(db: Session, tenant_id: uuid.UUID, product_id: uuid.UUID) -> dict:
    row = (
        db.execute(
            text(f"SELECT {PRODUCT_SELECT} FROM products p WHERE p.tenant_id = :tid AND p.id = :id"),
            {"tid": tenant_id, "id": product_id},
        )
        .mappings()
        .first()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return _plain(row)


@router.post("/products", status_code=201)
def create_product(
    body: ProductIn,
    user: CurrentUser = Depends(require_permission("inventory.product.write")),
    db: Session = Depends(get_db),
):
    product_id = uuid.uuid4()
    sku = body.sku.upper()
    try:
        db.execute(
            text(
                """
                INSERT INTO products
                    (id, tenant_id, sku, name, unit, is_stocked,
                     sale_price, standard_cost, reorder_level)
                VALUES
                    (:id, :tid, :sku, :name, :unit, :stocked, :price, :cost, :reorder)
                """
            ),
            {"id": product_id, "tid": user.tenant_id, "sku": sku, "name": body.name,
             "unit": body.unit, "stocked": body.is_stocked, "price": body.sale_price,
             "cost": body.standard_cost, "reorder": body.reorder_level},
        )
        write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="CREATE",
                    entity_type="Product", entity_id=product_id,
                    after={"sku": sku, "name": body.name})
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"SKU {sku} already exists")
    return _fetch_product(db, user.tenant_id, product_id)


@router.get("/products")
def list_products(
    q: str | None = Query(default=None, description="Search SKU or name"),
    include_inactive: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(require_permission("inventory.product.read")),
    db: Session = Depends(get_db),
):
    pattern = f"%{q.strip()}%" if q and q.strip() else None
    rows = db.execute(
        text(
            f"""
            SELECT {PRODUCT_SELECT}
            FROM products p
            WHERE p.tenant_id = :tid
              AND (:inactive OR p.is_active)
              AND (CAST(:pattern AS text) IS NULL
                   OR p.sku ILIKE CAST(:pattern AS text)
                   OR p.name ILIKE CAST(:pattern AS text))
            ORDER BY p.sku
            LIMIT :limit OFFSET :offset
            """
        ),
        {"tid": user.tenant_id, "inactive": include_inactive, "pattern": pattern,
         "limit": limit, "offset": offset},
    ).mappings().all()
    return [_plain(r) for r in rows]


@router.get("/products/{product_id}")
def get_product(
    product_id: uuid.UUID,
    user: CurrentUser = Depends(require_permission("inventory.product.read")),
    db: Session = Depends(get_db),
):
    return _fetch_product(db, user.tenant_id, product_id)


@router.patch("/products/{product_id}")
def update_product(
    product_id: uuid.UUID,
    body: ProductUpdate,
    user: CurrentUser = Depends(require_permission("inventory.product.write")),
    db: Session = Depends(get_db),
):
    changes = body.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(status_code=422, detail="Nothing to update")

    before = _fetch_product(db, user.tenant_id, product_id)
    # Column names come from the ProductUpdate model above, never from the client.
    set_clause = ", ".join(f"{col} = :{col}" for col in changes)
    db.execute(
        text(f"UPDATE products SET {set_clause} WHERE tenant_id = :tid AND id = :id"),
        {**changes, "tid": user.tenant_id, "id": product_id},
    )
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="UPDATE",
                entity_type="Product", entity_id=product_id,
                before={k: before[k] for k in changes}, after=changes)
    db.commit()
    return _fetch_product(db, user.tenant_id, product_id)


# -------------------------------------------------------------- warehouses

class WarehouseIn(BaseModel):
    code: str = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9_-]+$", examples=["MAIN"])
    name: str = Field(min_length=1, max_length=100)


@router.post("/warehouses", status_code=201)
def create_warehouse(
    body: WarehouseIn,
    user: CurrentUser = Depends(require_permission("inventory.product.write")),
    db: Session = Depends(get_db),
):
    warehouse_id = uuid.uuid4()
    code = body.code.upper()
    try:
        db.execute(
            text("INSERT INTO warehouses (id, tenant_id, code, name) VALUES (:id, :tid, :code, :name)"),
            {"id": warehouse_id, "tid": user.tenant_id, "code": code, "name": body.name},
        )
        write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="CREATE",
                    entity_type="Warehouse", entity_id=warehouse_id,
                    after={"code": code, "name": body.name})
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"Warehouse {code} already exists")
    return {"id": warehouse_id, "code": code, "name": body.name}


@router.get("/warehouses")
def list_warehouses(
    user: CurrentUser = Depends(require_permission("inventory.product.read")),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        text("SELECT id, code, name FROM warehouses WHERE tenant_id = :tid ORDER BY code"),
        {"tid": user.tenant_id},
    ).mappings().all()
    return [dict(r) for r in rows]


# ------------------------------------------------------------------- stock

class ReceiveIn(BaseModel):
    product_id: uuid.UUID
    warehouse_id: uuid.UUID
    quantity: Qty
    unit_cost: Money
    reference: str | None = Field(default=None, max_length=100,
                                  description="e.g. supplier delivery note number")


class AdjustIn(BaseModel):
    product_id: uuid.UUID
    warehouse_id: uuid.UUID
    quantity_delta: SignedQty = Field(description="Positive adds stock, negative removes it")
    reason: str = Field(min_length=3, max_length=200, examples=["Cycle count correction"])
    unit_cost: Money | None = Field(default=None, description="Only used when adding stock")

    @field_validator("quantity_delta")
    @classmethod
    def not_zero(cls, v: Decimal) -> Decimal:
        if v == 0:
            raise ValueError("quantity_delta must not be zero")
        return v


UPSERT_LEVEL_IN = """
    INSERT INTO stock_levels (tenant_id, product_id, warehouse_id, on_hand, avg_cost)
    VALUES (:t, :p, :w, :qty, :cost)
    ON CONFLICT (tenant_id, product_id, warehouse_id) DO UPDATE SET
        avg_cost = CASE
            WHEN stock_levels.on_hand + EXCLUDED.on_hand > 0 THEN
                (stock_levels.on_hand * stock_levels.avg_cost
                 + EXCLUDED.on_hand * EXCLUDED.avg_cost)
                / (stock_levels.on_hand + EXCLUDED.on_hand)
            ELSE stock_levels.avg_cost END,
        on_hand = stock_levels.on_hand + EXCLUDED.on_hand,
        version = stock_levels.version + 1
    RETURNING on_hand, avg_cost
"""

# The WHERE clause is the oversell guard: it is re-checked after the row lock is
# acquired, so two concurrent withdrawals can never both succeed on the last unit.
UPDATE_LEVEL_OUT = """
    UPDATE stock_levels
    SET on_hand = on_hand + :delta, version = version + 1
    WHERE tenant_id = :t AND product_id = :p AND warehouse_id = :w
      AND on_hand + :delta >= 0
    RETURNING on_hand, avg_cost
"""


def _snapshot(db: Session, tenant_id, product_id, warehouse_id) -> dict:
    row = db.execute(
        text(
            "SELECT on_hand, avg_cost FROM stock_levels "
            "WHERE tenant_id = :t AND product_id = :p AND warehouse_id = :w"
        ),
        {"t": tenant_id, "p": product_id, "w": warehouse_id},
    ).mappings().first()
    return _plain(row) if row else {"on_hand": "0.0000", "avg_cost": "0.0000"}


def _find_movement(db: Session, tenant_id, source_type, key, movement_type):
    return db.execute(
        text(
            """
            SELECT id, product_id, warehouse_id, movement_type, quantity, unit_cost, occurred_at
            FROM stock_movements
            WHERE tenant_id = :t AND source_type = :st AND source_line_id = :k
              AND movement_type = CAST(:mt AS movement_type)
            """
        ),
        {"t": tenant_id, "st": source_type, "k": key, "mt": movement_type},
    ).mappings().first()


def _replay(db, user, existing) -> dict:
    return {
        "duplicate": True,
        "movement": _plain(existing),
        "stock": _snapshot(db, user.tenant_id, existing["product_id"], existing["warehouse_id"]),
    }


def _record_movement(
    db: Session,
    user: CurrentUser,
    *,
    product_id: uuid.UUID,
    warehouse_id: uuid.UUID,
    movement_type: str,
    quantity: Decimal,
    unit_cost: Decimal | None,
    source_type: str,
    key: uuid.UUID | None,
    event_type: str,
    audit_action: str,
    detail: dict,
) -> dict:
    # 1. The foreign keys don't check tenant ownership, so we must.
    product = db.execute(
        text("SELECT is_stocked, is_active, standard_cost FROM products WHERE id = :id AND tenant_id = :t"),
        {"id": product_id, "t": user.tenant_id},
    ).mappings().first()
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    if not product["is_active"] or not product["is_stocked"]:
        raise HTTPException(status_code=422, detail="Product is inactive or not a stocked item")
    if db.execute(
        text("SELECT 1 FROM warehouses WHERE id = :id AND tenant_id = :t"),
        {"id": warehouse_id, "t": user.tenant_id},
    ).first() is None:
        raise HTTPException(status_code=404, detail="Warehouse not found")

    # 2. A retry with the same Idempotency-Key returns the original result.
    key = key or uuid.uuid4()
    existing = _find_movement(db, user.tenant_id, source_type, key, movement_type)
    if existing:
        return _replay(db, user, existing)

    # 3. Update the balance first (this takes the row lock).
    ids = {"t": user.tenant_id, "p": product_id, "w": warehouse_id}
    if quantity > 0:
        cost = unit_cost
        if cost is None:
            current = db.execute(
                text("SELECT avg_cost FROM stock_levels WHERE tenant_id = :t AND product_id = :p AND warehouse_id = :w"),
                ids,
            ).scalar()
            cost = current if current is not None else product["standard_cost"]
        level = db.execute(text(UPSERT_LEVEL_IN), {**ids, "qty": quantity, "cost": cost}).mappings().one()
    else:
        level = db.execute(text(UPDATE_LEVEL_OUT), {**ids, "delta": quantity}).mappings().first()
        if level is None:
            have = _snapshot(db, user.tenant_id, product_id, warehouse_id)["on_hand"]
            raise HTTPException(
                status_code=409,
                detail=f"Insufficient stock: {have} on hand, {abs(quantity)} requested",
            )
        cost = level["avg_cost"]  # stock leaves at the current average cost

    # 4. Append to the movement ledger.
    try:
        movement = db.execute(
            text(
                """
                INSERT INTO stock_movements
                    (tenant_id, product_id, warehouse_id, movement_type, quantity, unit_cost,
                     source_type, source_id, source_line_id, created_by)
                VALUES
                    (:t, :p, :w, CAST(:mt AS movement_type), :q, :c, :st, :k, :k, :u)
                RETURNING id, occurred_at
                """
            ),
            {**ids, "mt": movement_type, "q": quantity, "c": cost,
             "st": source_type, "k": key, "u": user.id},
        ).mappings().one()
    except IntegrityError:
        # Two identical requests raced; the other one won. Undo ours and replay theirs.
        db.rollback()
        existing = _find_movement(db, user.tenant_id, source_type, key, movement_type)
        if existing:
            return _replay(db, user, existing)
        raise HTTPException(status_code=409, detail="Could not record stock movement")

    # 5. Event + audit, all in the same transaction.
    payload = {"product_id": product_id, "warehouse_id": warehouse_id, "movement_id": movement["id"],
               "quantity": quantity, "unit_cost": cost, "on_hand_after": level["on_hand"], **detail}
    emit_event(db, tenant_id=user.tenant_id, aggregate_type="Product", aggregate_id=product_id,
               event_type=event_type, payload=payload)
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action=audit_action,
                entity_type="StockMovement", entity_id=movement["id"], after=payload)
    db.commit()

    return {
        "duplicate": False,
        "movement": {"id": movement["id"], "product_id": product_id, "warehouse_id": warehouse_id,
                     "movement_type": movement_type, "quantity": str(quantity),
                     "unit_cost": str(cost), "occurred_at": movement["occurred_at"]},
        "stock": _plain(level),
    }


@router.post("/stock/receive", status_code=201)
def receive_stock(
    body: ReceiveIn,
    response: Response,
    idempotency_key: uuid.UUID | None = Header(default=None),
    user: CurrentUser = Depends(require_permission("inventory.stock.adjust")),
    db: Session = Depends(get_db),
):
    """Add stock. Send an Idempotency-Key header (any UUID) so retries are safe."""
    result = _record_movement(
        db, user, product_id=body.product_id, warehouse_id=body.warehouse_id,
        movement_type="RECEIPT", quantity=body.quantity, unit_cost=body.unit_cost,
        source_type="ManualReceipt", key=idempotency_key, event_type="StockReceived",
        audit_action="STOCK_RECEIVE", detail={"reference": body.reference},
    )
    if result["duplicate"]:
        response.status_code = 200
    return result


@router.post("/stock/adjust", status_code=201)
def adjust_stock(
    body: AdjustIn,
    response: Response,
    idempotency_key: uuid.UUID | None = Header(default=None),
    user: CurrentUser = Depends(require_permission("inventory.stock.adjust")),
    db: Session = Depends(get_db),
):
    """Correct stock up or down (e.g. after a count). A reason is required."""
    result = _record_movement(
        db, user, product_id=body.product_id, warehouse_id=body.warehouse_id,
        movement_type="ADJUSTMENT", quantity=body.quantity_delta, unit_cost=body.unit_cost,
        source_type="ManualAdjustment", key=idempotency_key, event_type="StockAdjusted",
        audit_action="STOCK_ADJUST", detail={"reason": body.reason},
    )
    if result["duplicate"]:
        response.status_code = 200
    return result


@router.get("/stock/levels")
def stock_levels(
    product_id: uuid.UUID | None = None,
    warehouse_id: uuid.UUID | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(require_permission("inventory.product.read")),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        text(
            """
            SELECT sl.product_id, p.sku, p.name, sl.warehouse_id, w.code AS warehouse_code,
                   sl.on_hand, sl.reserved, sl.on_hand - sl.reserved AS available,
                   sl.avg_cost, ROUND(sl.on_hand * sl.avg_cost, 4) AS stock_value,
                   (p.reorder_level > 0 AND sl.on_hand <= p.reorder_level) AS below_reorder
            FROM stock_levels sl
            JOIN products p   ON p.id = sl.product_id   AND p.tenant_id = sl.tenant_id
            JOIN warehouses w ON w.id = sl.warehouse_id AND w.tenant_id = sl.tenant_id
            WHERE sl.tenant_id = :tid
              AND (CAST(:pid AS uuid) IS NULL OR sl.product_id = CAST(:pid AS uuid))
              AND (CAST(:wid AS uuid) IS NULL OR sl.warehouse_id = CAST(:wid AS uuid))
            ORDER BY p.sku, w.code
            LIMIT :limit OFFSET :offset
            """
        ),
        {"tid": user.tenant_id, "pid": product_id, "wid": warehouse_id,
         "limit": limit, "offset": offset},
    ).mappings().all()
    return [_plain(r) for r in rows]


@router.get("/stock/movements")
def stock_movements(
    product_id: uuid.UUID | None = None,
    warehouse_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: CurrentUser = Depends(require_permission("inventory.product.read")),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        text(
            """
            SELECT m.id, m.occurred_at, p.sku, w.code AS warehouse_code,
                   m.movement_type, m.quantity, m.unit_cost, m.source_type, m.created_by
            FROM stock_movements m
            JOIN products p   ON p.id = m.product_id   AND p.tenant_id = m.tenant_id
            JOIN warehouses w ON w.id = m.warehouse_id AND w.tenant_id = m.tenant_id
            WHERE m.tenant_id = :tid
              AND (CAST(:pid AS uuid) IS NULL OR m.product_id = CAST(:pid AS uuid))
              AND (CAST(:wid AS uuid) IS NULL OR m.warehouse_id = CAST(:wid AS uuid))
            ORDER BY m.occurred_at DESC, m.id
            LIMIT :limit OFFSET :offset
            """
        ),
        {"tid": user.tenant_id, "pid": product_id, "wid": warehouse_id,
         "limit": limit, "offset": offset},
    ).mappings().all()
    return [_plain(r) for r in rows]
