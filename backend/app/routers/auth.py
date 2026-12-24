"""Tenant registration, login (with lockout), and the current-user endpoint."""
import ipaddress
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.config import settings
from app.db import get_db
from app.deps import CurrentUser, get_current_user
from app.security import (
    burn_verification_time,
    create_access_token,
    hash_password,
    verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])

MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15

# Each role gets every permission whose code starts with one of these prefixes.
ROLE_TEMPLATES: dict[str, list[str]] = {
    "Admin": ["*"],
    "Sales": ["sales.", "inventory.product.read"],
    "Warehouse": ["inventory.", "purchasing.", "sales.shipment."],
    "Accountant": ["finance.", "sales.invoice.", "sales.payment.", "audit.log.read"],
}

# (code, name, type): the accounts used by the posting examples in the schema.
DEFAULT_ACCOUNTS = [
    ("1000", "Bank", "ASSET"),
    ("1100", "Accounts Receivable", "ASSET"),
    ("1300", "Inventory", "ASSET"),
    ("2000", "Accounts Payable", "LIABILITY"),
    ("2200", "Sales Tax Payable", "LIABILITY"),
    ("3000", "Owner's Equity", "EQUITY"),
    ("4000", "Sales Revenue", "REVENUE"),
    ("5000", "Cost of Goods Sold", "EXPENSE"),
]


class RegisterTenantIn(BaseModel):
    company_name: str = Field(min_length=2, max_length=100)
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$", examples=["acme"])
    admin_email: EmailStr
    admin_full_name: str = Field(min_length=2, max_length=100)
    password: str = Field(min_length=10, max_length=128)
    base_currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")


class LoginIn(BaseModel):
    tenant: str = Field(description="The company slug chosen at registration")
    email: EmailStr
    password: str = Field(max_length=128)


def _client_ip(request: Request) -> str | None:
    """Return the caller's IP, or None if it isn't a valid address (never crash on this)."""
    host = request.client.host if request.client else None
    try:
        return str(ipaddress.ip_address(host)) if host else None
    except ValueError:
        return None


def _role_gets(code: str, prefixes: list[str]) -> bool:
    return any(p == "*" or code.startswith(p) for p in prefixes)


@router.post("/register-tenant", status_code=201)
def register_tenant(body: RegisterTenantIn, request: Request, db: Session = Depends(get_db)):
    if db.execute(text("SELECT 1 FROM tenants WHERE slug = :s"), {"s": body.slug}).first():
        raise HTTPException(status_code=409, detail="That company slug is already taken")

    tenant_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    email = body.admin_email.lower()

    try:
        db.execute(
            text(
                "INSERT INTO tenants (id, name, slug, base_currency) "
                "VALUES (:id, :name, :slug, :cur)"
            ),
            {"id": tenant_id, "name": body.company_name, "slug": body.slug,
             "cur": body.base_currency},
        )

        permissions = db.execute(text("SELECT id, code FROM permissions")).all()
        role_ids: dict[str, uuid.UUID] = {}
        for role_name, prefixes in ROLE_TEMPLATES.items():
            role_id = uuid.uuid4()
            role_ids[role_name] = role_id
            db.execute(
                text("INSERT INTO roles (id, tenant_id, name) VALUES (:id, :tid, :name)"),
                {"id": role_id, "tid": tenant_id, "name": role_name},
            )
            grants = [
                {"rid": role_id, "pid": pid}
                for pid, code in permissions
                if _role_gets(code, prefixes)
            ]
            if grants:
                db.execute(
                    text("INSERT INTO role_permissions (role_id, permission_id) VALUES (:rid, :pid)"),
                    grants,
                )

        db.execute(
            text(
                "INSERT INTO accounts (tenant_id, code, name, type) "
                "VALUES (:tid, :code, :name, CAST(:type AS account_type))"
            ),
            [{"tid": tenant_id, "code": c, "name": n, "type": t} for c, n, t in DEFAULT_ACCOUNTS],
        )

        db.execute(
            text(
                "INSERT INTO users (id, tenant_id, email, full_name, password_hash) "
                "VALUES (:id, :tid, :email, :name, :hash)"
            ),
            {"id": admin_id, "tid": tenant_id, "email": email,
             "name": body.admin_full_name, "hash": hash_password(body.password)},
        )
        db.execute(
            text("INSERT INTO user_roles (user_id, role_id) VALUES (:uid, :rid)"),
            {"uid": admin_id, "rid": role_ids["Admin"]},
        )

        write_audit(
            db, tenant_id=tenant_id, user_id=admin_id, action="CREATE",
            entity_type="Tenant", entity_id=tenant_id,
            after={"slug": body.slug, "admin_email": email}, ip=_client_ip(request),
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="That company slug is already taken")

    return {"tenant_id": str(tenant_id), "slug": body.slug, "admin_user_id": str(admin_id)}


@router.post("/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    ip = _client_ip(request)
    email = body.email.lower()
    invalid = HTTPException(status_code=401, detail="Invalid credentials")

    user = (
        db.execute(
            text(
                """
                SELECT u.id, u.tenant_id, u.password_hash, u.is_active, u.locked_until,
                       (u.locked_until IS NOT NULL AND u.locked_until > now()) AS is_locked
                FROM users u
                JOIN tenants t ON t.id = u.tenant_id
                WHERE t.slug = :slug AND u.email = :email
                """
            ),
            {"slug": body.tenant, "email": email},
        )
        .mappings()
        .first()
    )

    if user is None:
        burn_verification_time(body.password)
        raise invalid

    if user["is_locked"]:
        write_audit(db, tenant_id=user["tenant_id"], user_id=user["id"],
                    action="LOGIN_BLOCKED", entity_type="User", entity_id=user["id"], ip=ip)
        db.commit()
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Try again later.",
        )

    if not user["is_active"] or not verify_password(user["password_hash"], body.password):
        # One atomic UPDATE: bump the counter, and lock the account on the 5th failure.
        db.execute(
            text(
                """
                UPDATE users SET
                    locked_until = CASE WHEN failed_login_count + 1 >= :max
                                        THEN now() + make_interval(mins => :mins)
                                        ELSE locked_until END,
                    failed_login_count = CASE WHEN failed_login_count + 1 >= :max
                                              THEN 0 ELSE failed_login_count + 1 END
                WHERE id = :id
                """
            ),
            {"max": MAX_FAILED_LOGINS, "mins": LOCK_MINUTES, "id": user["id"]},
        )
        write_audit(db, tenant_id=user["tenant_id"], user_id=user["id"],
                    action="LOGIN_FAILED", entity_type="User", entity_id=user["id"], ip=ip)
        db.commit()  # commit BEFORE raising, or the failure record would be rolled back
        raise invalid

    db.execute(
        text("UPDATE users SET failed_login_count = 0, locked_until = NULL WHERE id = :id"),
        {"id": user["id"]},
    )
    write_audit(db, tenant_id=user["tenant_id"], user_id=user["id"],
                action="LOGIN_SUCCESS", entity_type="User", entity_id=user["id"], ip=ip)
    db.commit()

    return {
        "access_token": create_access_token(user["id"], user["tenant_id"]),
        "token_type": "bearer",
        "expires_in": settings.access_token_minutes * 60,
    }


@router.get("/me")
def me(user: CurrentUser = Depends(get_current_user)):
    return {
        "id": str(user.id),
        "tenant_id": str(user.tenant_id),
        "email": user.email,
        "full_name": user.full_name,
        "permissions": sorted(user.permissions),
    }


class PasswordIn(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(min_length=10, max_length=128)


@router.post("/change-password", status_code=204)
def change_password(body: PasswordIn, user: CurrentUser = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    stored = db.execute(text("SELECT password_hash FROM users WHERE id = :i"), {"i": user.id}).scalar_one()
    if not verify_password(stored, body.current_password):
        # 400, not 401: the session is fine, so the app must not sign the person out
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    db.execute(text("UPDATE users SET password_hash = :h WHERE id = :i"),
               {"h": hash_password(body.new_password), "i": user.id})
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="CHANGE_PASSWORD",
                entity_type="User", entity_id=user.id)
    db.commit()
