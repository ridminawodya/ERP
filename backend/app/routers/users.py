"""Team management (users and their roles) and the audit trail, scoped to the caller's company."""
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit import write_audit
from app.db import get_db
from app.deps import CurrentUser, require_permission
from app.security import hash_password

router = APIRouter(tags=["team"])
Role = Literal["Admin", "Sales", "Warehouse", "Accountant"]
manage = require_permission("admin.user.manage")


class UserIn(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=2, max_length=100)
    password: str = Field(min_length=10, max_length=128)
    role: Role


class UserPatch(BaseModel):
    role: Role | None = None
    is_active: bool | None = None


def _set_role(db: Session, tenant_id, user_id, role: str) -> None:
    db.execute(text("DELETE FROM user_roles WHERE user_id = :u"), {"u": user_id})
    db.execute(
        text("INSERT INTO user_roles (user_id, role_id) "
             "SELECT :u, id FROM roles WHERE tenant_id = :t AND name = :r"),
        {"u": user_id, "t": tenant_id, "r": role},
    )


@router.get("/users")
def list_users(user: CurrentUser = Depends(manage), db: Session = Depends(get_db)):
    rows = db.execute(
        text("SELECT u.id, u.email, u.full_name, u.is_active, "
             "(SELECT r.name FROM user_roles ur JOIN roles r ON r.id = ur.role_id "
             " WHERE ur.user_id = u.id ORDER BY r.name LIMIT 1) AS role "
             "FROM users u WHERE u.tenant_id = :t ORDER BY u.full_name"),
        {"t": user.tenant_id},
    ).mappings().all()
    return [{**r, "id": str(r["id"])} for r in rows]


@router.post("/users", status_code=201)
def create_user(body: UserIn, user: CurrentUser = Depends(manage), db: Session = Depends(get_db)):
    new_id, email = uuid.uuid4(), body.email.lower()
    try:
        db.execute(
            text("INSERT INTO users (id, tenant_id, email, full_name, password_hash) "
                 "VALUES (:i, :t, :e, :n, :h)"),
            {"i": new_id, "t": user.tenant_id, "e": email, "n": body.full_name,
             "h": hash_password(body.password)},
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A user with that email already exists")
    _set_role(db, user.tenant_id, new_id, body.role)
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="CREATE",
                entity_type="User", entity_id=new_id, after={"email": email, "role": body.role})
    db.commit()
    return {"id": str(new_id)}


@router.patch("/users/{user_id}")
def update_user(user_id: uuid.UUID, body: UserPatch, user: CurrentUser = Depends(manage),
                db: Session = Depends(get_db)):
    # Nobody edits their own access, so the person acting always remains an active manager.
    if user_id == user.id:
        raise HTTPException(status_code=409, detail="You cannot change your own access")
    # One change at a time per company, so two admins cannot remove each other at once.
    db.execute(text("SELECT 1 FROM tenants WHERE id = :t FOR NO KEY UPDATE"), {"t": user.tenant_id})
    still_allowed = db.execute(
        text("SELECT 1 FROM users u JOIN user_roles ur ON ur.user_id = u.id "
             "JOIN roles r ON r.id = ur.role_id WHERE u.id = :u AND u.is_active AND r.name = 'Admin'"),
        {"u": user.id},
    ).first()
    if not still_allowed:
        raise HTTPException(status_code=403, detail="Only an active admin can change access")
    found = db.execute(text("SELECT 1 FROM users WHERE id = :i AND tenant_id = :t"),
                       {"i": user_id, "t": user.tenant_id}).first()
    if not found:
        raise HTTPException(status_code=404, detail="User not found")
    if body.role:
        _set_role(db, user.tenant_id, user_id, body.role)
    if body.is_active is not None:
        db.execute(text("UPDATE users SET is_active = :a WHERE id = :i"),
                   {"a": body.is_active, "i": user_id})
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="UPDATE",
                entity_type="User", entity_id=user_id, after=body.model_dump(exclude_none=True))
    db.commit()
    return {"id": str(user_id)}


@router.get("/audit-log")
def audit_log(limit: int = Query(default=100, ge=1, le=200),
              user: CurrentUser = Depends(require_permission("audit.log.read")),
              db: Session = Depends(get_db)):
    rows = db.execute(
        text("SELECT a.id, a.occurred_at, a.action, a.entity_type, u.full_name AS user_name "
             "FROM audit_log a LEFT JOIN users u ON u.id = a.user_id AND u.tenant_id = a.tenant_id "
             "WHERE a.tenant_id = :t ORDER BY a.occurred_at DESC, a.id DESC LIMIT :n"),
        {"t": user.tenant_id, "n": limit},
    ).mappings().all()
    return [dict(r) for r in rows]


class ResetIn(BaseModel):
    password: str = Field(min_length=10, max_length=128)


@router.post("/users/{user_id}/reset-password", status_code=204)
def reset_password(user_id: uuid.UUID, body: ResetIn, user: CurrentUser = Depends(manage),
                   db: Session = Depends(get_db)):
    if user_id == user.id:
        raise HTTPException(status_code=409, detail="Use Change password for your own account")
    done = db.execute(
        text("UPDATE users SET password_hash = :h, failed_login_count = 0, locked_until = NULL "
             "WHERE id = :i AND tenant_id = :t"),
        {"h": hash_password(body.password), "i": user_id, "t": user.tenant_id},
    ).rowcount
    if not done:
        raise HTTPException(status_code=404, detail="User not found")
    write_audit(db, tenant_id=user.tenant_id, user_id=user.id, action="RESET_PASSWORD",
                entity_type="User", entity_id=user_id)
    db.commit()
