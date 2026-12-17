import datetime as dt

import jwt
import pytest
from sqlalchemy import text

from app.config import settings
from tests.helpers import PASSWORD, ok


def login(c, slug, email, password=PASSWORD):
    return c.post("/auth/login", json={"tenant": slug, "email": email, "password": password})


def test_registration_creates_a_working_company(client, company):
    me = ok(client.get("/auth/me", headers=company.admin), 200)
    assert me["email"] == company.email
    assert len(me["permissions"]) == 19 and "sales.shipment.create" in me["permissions"]
    accounts = ok(client.get("/accounts", headers=company.admin), 200)
    assert [a["code"] for a in accounts] == ["1000", "1100", "1300", "2000", "2200", "3000", "4000", "5000"]


def test_registration_rejects_bad_input(client, company):
    base = {"company_name": "X Ltd", "slug": "valid-slug", "admin_email": "a@b.com",
            "admin_full_name": "Name", "password": PASSWORD}
    assert client.post("/auth/register-tenant", json={**base, "slug": company.slug}).status_code == 409
    assert client.post("/auth/register-tenant", json={**base, "password": "short"}).status_code == 422
    assert client.post("/auth/register-tenant", json={**base, "slug": "Bad Slug!"}).status_code == 422
    assert client.post("/auth/register-tenant", json={**base, "admin_email": "not-an-email"}).status_code == 422


def test_email_is_case_insensitive(client, company):
    assert login(client, company.slug, company.email.upper()).status_code == 200


def test_wrong_password_and_unknown_user_look_identical(client, company):
    wrong = login(client, company.slug, company.email, "not-the-password")
    ghost = login(client, company.slug, "ghost@nowhere.example.com")
    nocompany = login(client, "no-such-company", company.email)
    assert wrong.status_code == ghost.status_code == nocompany.status_code == 401
    assert wrong.json() == ghost.json() == nocompany.json()


def test_account_locks_after_five_failures(client, company, db):
    for _ in range(5):
        assert login(client, company.slug, company.email, "wrong-password-1").status_code == 401
    assert login(client, company.slug, company.email).status_code == 429  # even the right password
    actions = dict(db.execute(text(
        "SELECT action, count(*) FROM audit_log WHERE tenant_id = :t GROUP BY action"), {"t": company.tenant_id}).all())
    assert actions["LOGIN_FAILED"] == 5 and actions["LOGIN_BLOCKED"] == 1


def test_successful_login_resets_the_failure_counter(client, company):
    for _ in range(4):
        login(client, company.slug, company.email, "wrong-password-1")
    assert login(client, company.slug, company.email).status_code == 200
    for _ in range(4):
        login(client, company.slug, company.email, "wrong-password-1")
    assert login(client, company.slug, company.email).status_code == 200  # still not locked


def test_protected_endpoints_need_a_valid_token(client, company):
    assert client.get("/accounts").status_code == 401
    assert client.get("/accounts", headers={"Authorization": "Bearer abc.def.ghi"}).status_code == 401
    expired = jwt.encode({"sub": "x", "tid": "y", "exp": dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)},
                         settings.jwt_secret, algorithm="HS256")
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401
    forged = jwt.encode({"sub": "x", "tid": "y"}, "a-different-secret-key-0123456789012345", algorithm="HS256")
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


def test_permissions_follow_roles(client, company):
    assert client.get("/accounts", headers=company.user(None)).status_code == 403
    assert client.get("/accounts", headers=company.user("Accountant")).status_code == 200
    assert client.get("/accounts", headers=company.user("Warehouse")).status_code == 403


def test_companies_cannot_see_each_others_data(client, company, other_company):
    assert len(ok(client.get("/accounts", headers=company.admin), 200)) == 8
    # a token from one company never unlocks another company's login
    assert login(client, other_company.slug, company.email).status_code == 401


def test_passwords_are_stored_as_argon2_hashes(company, db):
    stored = db.execute(text("SELECT password_hash FROM users WHERE tenant_id = :t"), {"t": company.tenant_id}).scalar()
    assert stored.startswith("$argon2id$") and PASSWORD not in stored


def test_the_app_refuses_to_start_with_a_weak_signing_secret():
    from pydantic import ValidationError

    from app.config import Settings

    for weak in ("", "short", "x" * 31):
        with pytest.raises(ValidationError, match="at least 32"):
            Settings(_env_file=None, database_url="postgresql+psycopg://u:p@localhost/db", jwt_secret=weak)
    assert Settings(_env_file=None, database_url="postgresql+psycopg://u:p@localhost/db", jwt_secret="x" * 32)
