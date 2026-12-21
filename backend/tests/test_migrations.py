"""Every migration can be applied, undone and re-applied on a fresh database."""
import psycopg
from alembic import command

from tests.dbtools import TEST_URL, _dsn, alembic_config, build_database


def _scalar(url, sql):
    with psycopg.connect(_dsn(url)) as conn:
        return conn.execute(sql).fetchone()[0]


def test_migrations_apply_roll_back_and_reapply():
    url = TEST_URL.set(database="erp_migrations_test")
    build_database(url)                                  # schema.sql + upgrade to head
    cfg = alembic_config(url)
    has_constraint = lambda: _scalar(url, "SELECT count(*) FROM pg_constraint WHERE conname = 'stock_levels_reserved_le_on_hand'")  # noqa: E731
    permissions = lambda: _scalar(url, "SELECT count(*) FROM permissions")  # noqa: E731

    guard = lambda: _scalar(url, "SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_jl_guard'")  # noqa: E731
    assert has_constraint() == 1 and permissions() == 19 and guard() == 1
    command.downgrade(cfg, "0003")
    assert guard() == 0 and _scalar(url, "SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_jl_immutable'") == 1
    assert has_constraint() == 0 and permissions() == 18
    command.downgrade(cfg, "base")
    assert _scalar(url, "SELECT count(*) FROM information_schema.columns WHERE table_name = 'users' AND column_name = 'password_hash'") == 0
    command.upgrade(cfg, "head")
    assert has_constraint() == 1 and permissions() == 19
