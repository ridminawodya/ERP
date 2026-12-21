"""The one place that changes stock balances.

Used by inventory endpoints (manual receipts/adjustments), goods receipts and
shipments. It never commits: the caller owns the transaction, so a stock change,
its ledger posting and its events all succeed or fail together.

The caller must already have verified that the product and warehouse belong to
the tenant (the database foreign keys do not check that).

Stock model:  on_hand = physically in the warehouse
              reserved = promised to confirmed sales orders
              available = on_hand - reserved
"""
import uuid
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.common import fmt_qty


class InsufficientStock(Exception):
    def __init__(self, on_hand: Decimal, reserved: Decimal, requested: Decimal):
        self.on_hand, self.reserved, self.requested = on_hand, reserved, requested
        super().__init__(
            f"Insufficient stock: {fmt_qty(on_hand - reserved)} available "
            f"({fmt_qty(on_hand)} on hand, {fmt_qty(reserved)} reserved), {fmt_qty(requested)} requested"
        )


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

# Manual removal may only take AVAILABLE stock, never stock promised to customers.
# The WHERE clause is re-checked after the row lock is acquired, so concurrent
# withdrawals can never both succeed on the last unit.
UPDATE_LEVEL_OUT = """
    UPDATE stock_levels
    SET on_hand = on_hand + :delta, version = version + 1
    WHERE tenant_id = :t AND product_id = :p AND warehouse_id = :w
      AND on_hand + :delta >= reserved
    RETURNING on_hand, avg_cost
"""

# Shipping consumes the reservation and the physical stock together.
UPDATE_LEVEL_OUT_RESERVED = """
    UPDATE stock_levels
    SET on_hand = on_hand + :delta, reserved = reserved + :delta, version = version + 1
    WHERE tenant_id = :t AND product_id = :p AND warehouse_id = :w
      AND reserved + :delta >= 0 AND on_hand + :delta >= 0
    RETURNING on_hand, avg_cost
"""


def stock_snapshot(db: Session, tenant_id, product_id, warehouse_id) -> dict:
    row = db.execute(
        text(
            "SELECT on_hand, reserved, avg_cost FROM stock_levels "
            "WHERE tenant_id = :t AND product_id = :p AND warehouse_id = :w"
        ),
        {"t": tenant_id, "p": product_id, "w": warehouse_id},
    ).mappings().first()
    return dict(row) if row else {"on_hand": Decimal("0"), "reserved": Decimal("0"), "avg_cost": Decimal("0")}


def reserve_stock(db: Session, *, tenant_id, product_id, warehouse_id, quantity: Decimal) -> bool:
    """Promise stock to a sales order. False if not enough is AVAILABLE."""
    row = db.execute(
        text(
            """
            UPDATE stock_levels SET reserved = reserved + :q, version = version + 1
            WHERE tenant_id = :t AND product_id = :p AND warehouse_id = :w
              AND on_hand - reserved >= :q
            RETURNING 1
            """
        ),
        {"t": tenant_id, "p": product_id, "w": warehouse_id, "q": quantity},
    ).first()
    return row is not None


def release_reservation(db: Session, *, tenant_id, product_id, warehouse_id, quantity: Decimal) -> bool:
    row = db.execute(
        text(
            """
            UPDATE stock_levels SET reserved = reserved - :q, version = version + 1
            WHERE tenant_id = :t AND product_id = :p AND warehouse_id = :w AND reserved >= :q
            RETURNING 1
            """
        ),
        {"t": tenant_id, "p": product_id, "w": warehouse_id, "q": quantity},
    ).first()
    return row is not None


def move_stock(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None,
    product_id: uuid.UUID,
    warehouse_id: uuid.UUID,
    movement_type: str,          # 'RECEIPT' | 'ADJUSTMENT' | 'ISSUE' | ...
    quantity: Decimal,           # signed: + adds stock, - removes it
    unit_cost: Decimal | None,   # used when adding; None = current average cost
    standard_cost: Decimal,      # fallback when there is no stock and no cost given
    source_type: str,
    source_id: uuid.UUID,
    source_line_id: uuid.UUID,
    consume_reservation: bool = False,   # True when shipping reserved stock
) -> dict:
    """Update the balance, then append the movement. Raises InsufficientStock, or
    sqlalchemy IntegrityError if (source_type, source_line_id, movement_type)
    was already recorded (the caller decides whether that means 'replay')."""
    ids = {"t": tenant_id, "p": product_id, "w": warehouse_id}

    if quantity > 0:
        cost = unit_cost
        if cost is None:
            current = stock_snapshot(db, tenant_id, product_id, warehouse_id)
            cost = current["avg_cost"] if current["on_hand"] > 0 else standard_cost
        level = db.execute(text(UPSERT_LEVEL_IN), {**ids, "qty": quantity, "cost": cost}).mappings().one()
    else:
        sql = UPDATE_LEVEL_OUT_RESERVED if consume_reservation else UPDATE_LEVEL_OUT
        level = db.execute(text(sql), {**ids, "delta": quantity}).mappings().first()
        if level is None:
            snap = stock_snapshot(db, tenant_id, product_id, warehouse_id)
            raise InsufficientStock(snap["on_hand"], snap["reserved"], abs(quantity))
        cost = level["avg_cost"]  # stock leaves at the current average cost

    movement = db.execute(
        text(
            """
            INSERT INTO stock_movements
                (tenant_id, product_id, warehouse_id, movement_type, quantity, unit_cost,
                 source_type, source_id, source_line_id, created_by)
            VALUES
                (:t, :p, :w, CAST(:mt AS movement_type), :q, :c, :st, :sid, :slid, :u)
            RETURNING id, occurred_at
            """
        ),
        {**ids, "mt": movement_type, "q": quantity, "c": cost, "st": source_type,
         "sid": source_id, "slid": source_line_id, "u": user_id},
    ).mappings().one()

    return {
        "movement_id": movement["id"],
        "occurred_at": movement["occurred_at"],
        "unit_cost": cost,
        "on_hand": level["on_hand"],
        "avg_cost": level["avg_cost"],
    }
