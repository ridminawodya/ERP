"""Build a throwaway PostgreSQL database from db/schema.sql plus every Alembic migration.

SAFETY: tests DROP AND RECREATE their database, so the name must end in "_test".
By default the test database is the development one with its name replaced by
"erp_test", on the same server. Set TEST_DATABASE_URL to use a different server.

This module must be imported before the application: it points DATABASE_URL at the
test database, and the application reads that once, at import time.
"""
import os
import secrets
from pathlib import Path

import psycopg
from alembic import command
from alembic.config import Config
from dotenv import dotenv_values
from psycopg import sql
from sqlalchemy.engine import URL, make_url

BACKEND = Path(__file__).resolve().parents[1]
SCHEMA_SQL = BACKEND.parent / "db" / "schema.sql"


def _resolve_test_url() -> URL:
    explicit = os.environ.get("TEST_DATABASE_URL")
    base = (
        explicit
        or os.environ.get("DATABASE_URL")
        or dotenv_values(BACKEND / ".env").get("DATABASE_URL")
    )
    if not base:
        raise RuntimeError("Set DATABASE_URL (or TEST_DATABASE_URL) so tests know which server to use.")
    url = make_url(base)
    if not explicit:
        url = url.set(database="erp_test")
    if not (url.database or "").endswith("_test"):
        raise RuntimeError(
            f"Refusing to run: test database must be named *_test, got {url.database!r}. "
            "Tests drop and recreate it."
        )
    return url


TEST_URL = _resolve_test_url()
os.environ["DATABASE_URL"] = TEST_URL.render_as_string(hide_password=False)
os.environ.setdefault("JWT_SECRET", secrets.token_hex(32))


def _dsn(url: URL) -> str:
    return url.set(drivername="postgresql").render_as_string(hide_password=False)


def alembic_config(url: URL) -> Config:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    cfg.attributes["url"] = url.render_as_string(hide_password=False)
    return cfg


def create_database(url: URL) -> None:
    with psycopg.connect(_dsn(url.set(database="postgres")), autocommit=True) as conn:
        name = sql.Identifier(url.database)
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(name))


def build_database(url: URL) -> None:
    """Fresh database -> db/schema.sql -> all migrations, exactly like a new install."""
    create_database(url)
    with psycopg.connect(_dsn(url), autocommit=True) as conn:
        conn.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
    command.upgrade(alembic_config(url), "head")
