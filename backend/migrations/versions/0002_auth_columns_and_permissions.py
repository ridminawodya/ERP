"""add password hash and lockout fields to users; seed permissions"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

PERMISSIONS = [
    "inventory.product.read", "inventory.product.write", "inventory.stock.adjust",
    "purchasing.order.read", "purchasing.order.create", "purchasing.order.approve",
    "purchasing.receipt.create",
    "sales.order.read", "sales.order.create", "sales.order.confirm",
    "sales.invoice.issue", "sales.payment.record",
    "finance.account.read", "finance.journal.read", "finance.journal.post",
    "admin.user.manage", "admin.role.manage", "audit.log.read",
]


def upgrade() -> None:
    # users is empty at this point, so a NOT NULL column is safe to add.
    op.execute("ALTER TABLE users ADD COLUMN password_hash text NOT NULL")
    op.execute("ALTER TABLE users ADD COLUMN failed_login_count int NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE users ADD COLUMN locked_until timestamptz")

    values = ", ".join(f"('{code}')" for code in PERMISSIONS)
    op.execute(f"INSERT INTO permissions (code) VALUES {values} ON CONFLICT (code) DO NOTHING")


def downgrade() -> None:
    codes = ", ".join(f"'{code}'" for code in PERMISSIONS)
    op.execute(f"DELETE FROM permissions WHERE code IN ({codes})")
    op.execute("ALTER TABLE users DROP COLUMN locked_until")
    op.execute("ALTER TABLE users DROP COLUMN failed_login_count")
    op.execute("ALTER TABLE users DROP COLUMN password_hash")