"""sales support: reservation invariant, invoiced qty, shipment permission"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # You can never have promised more stock to customers than you physically hold.
    op.execute(
        "ALTER TABLE stock_levels "
        "ADD CONSTRAINT stock_levels_reserved_le_on_hand CHECK (reserved <= on_hand)"
    )

    # Track how much of each order line has been invoiced (never more than shipped).
    op.execute("ALTER TABLE sales_order_lines ADD COLUMN invoiced_qty numeric(18,4) NOT NULL DEFAULT 0")
    op.execute(
        "ALTER TABLE sales_order_lines "
        "ADD CONSTRAINT sales_order_lines_invoiced_range "
        "CHECK (invoiced_qty >= 0 AND invoiced_qty <= shipped_qty)"
    )
    op.execute("ALTER TABLE invoice_lines ADD COLUMN so_line_id uuid REFERENCES sales_order_lines(id)")

    # A dedicated permission for shipping goods, granted to existing roles that need it.
    op.execute("INSERT INTO permissions (code) VALUES ('sales.shipment.create') ON CONFLICT (code) DO NOTHING")
    op.execute(
        """
        INSERT INTO role_permissions (role_id, permission_id)
        SELECT r.id, p.id
        FROM roles r CROSS JOIN permissions p
        WHERE p.code = 'sales.shipment.create' AND r.name IN ('Admin', 'Sales', 'Warehouse')
        ON CONFLICT DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM role_permissions WHERE permission_id IN "
        "(SELECT id FROM permissions WHERE code = 'sales.shipment.create')"
    )
    op.execute("DELETE FROM permissions WHERE code = 'sales.shipment.create'")
    op.execute("ALTER TABLE invoice_lines DROP COLUMN so_line_id")
    op.execute("ALTER TABLE sales_order_lines DROP CONSTRAINT sales_order_lines_invoiced_range")
    op.execute("ALTER TABLE sales_order_lines DROP COLUMN invoiced_qty")
    op.execute("ALTER TABLE stock_levels DROP CONSTRAINT stock_levels_reserved_le_on_hand")
