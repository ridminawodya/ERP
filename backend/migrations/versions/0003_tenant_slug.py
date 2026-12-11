"""add a unique, URL-safe slug to tenants (used to identify the company at login)"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE tenants ADD COLUMN slug text")
    # The demo tenant seeded by hand earlier in this project.
    op.execute(
        "UPDATE tenants SET slug = 'demo' "
        "WHERE id = '11111111-1111-1111-1111-111111111111'"
    )
    # Any other pre-existing tenant gets a generated slug.
    op.execute(
        "UPDATE tenants SET slug = 'tenant-' || substr(CAST(id AS text), 1, 8) "
        "WHERE slug IS NULL"
    )
    op.execute("ALTER TABLE tenants ALTER COLUMN slug SET NOT NULL")
    op.execute("ALTER TABLE tenants ADD CONSTRAINT tenants_slug_key UNIQUE (slug)")
    op.execute(
        "ALTER TABLE tenants ADD CONSTRAINT tenants_slug_format "
        "CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$')"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE tenants DROP CONSTRAINT tenants_slug_format")
    op.execute("ALTER TABLE tenants DROP CONSTRAINT tenants_slug_key")
    op.execute("ALTER TABLE tenants DROP COLUMN slug")
