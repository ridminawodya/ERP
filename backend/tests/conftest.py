import uuid

import pytest

from tests.dbtools import TEST_URL, build_database  # noqa: F401  (must be imported first)
from tests.helpers import PASSWORD


@pytest.fixture(scope="session", autouse=True)
def _database():
    build_database(TEST_URL)


@pytest.fixture(scope="session")
def app():
    from app.main import app

    return app


@pytest.fixture
def client(app):
    from fastapi.testclient import TestClient

    with TestClient(app) as c:
        yield c


@pytest.fixture
def db():
    from app.db import SessionLocal

    with SessionLocal() as session:
        yield session


class Company:
    """A freshly registered company, so every test works in its own isolated tenant."""

    def __init__(self, client, slug: str):
        self.client, self.slug = client, slug
        self.email = f"admin@{slug}.example.com"
        r = client.post("/auth/register-tenant", json={
            "company_name": f"{slug} Ltd", "slug": slug, "admin_email": self.email,
            "admin_full_name": "Test Admin", "password": PASSWORD})
        assert r.status_code == 201, r.text
        self.tenant_id = uuid.UUID(r.json()["tenant_id"])
        self.admin = self.login(self.email)
        self._users: dict[str, dict] = {}

    def login(self, email: str, password: str = PASSWORD) -> dict:
        r = self.client.post("/auth/login", json={"tenant": self.slug, "email": email, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": "Bearer " + r.json()["access_token"]}

    def user(self, role: str | None) -> dict:
        """Auth headers for a user holding one role (None = a user with no roles at all)."""
        from sqlalchemy import text

        from app.db import SessionLocal
        from app.security import hash_password

        key = role or "none"
        if key not in self._users:
            email, user_id = f"{key.lower()}@{self.slug}.example.com", uuid.uuid4()
            with SessionLocal() as s:
                s.execute(text("INSERT INTO users (id, tenant_id, email, full_name, password_hash) "
                               "VALUES (:i, :t, :e, :n, :h)"),
                          {"i": user_id, "t": self.tenant_id, "e": email, "n": key, "h": hash_password(PASSWORD)})
                if role:
                    s.execute(text("INSERT INTO user_roles SELECT :u, id FROM roles WHERE tenant_id = :t AND name = :r"),
                              {"u": user_id, "t": self.tenant_id, "r": role})
                s.commit()
            self._users[key] = self.login(email)
        return self._users[key]


@pytest.fixture
def company(client) -> Company:
    return Company(client, "t" + uuid.uuid4().hex[:10])


@pytest.fixture
def other_company(client) -> Company:
    return Company(client, "t" + uuid.uuid4().hex[:10])


@pytest.fixture
def shop(company):
    """A company with a warehouse, a supplier and a customer (14-day payment terms)."""
    from types import SimpleNamespace

    from tests.helpers import make_customer, make_supplier, make_warehouse

    return SimpleNamespace(co=company, wh=make_warehouse(company),
                           supplier=make_supplier(company), customer=make_customer(company, terms=14))
