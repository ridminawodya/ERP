"""Reusable FastAPI dependencies: who is calling, and are they allowed?"""
import uuid
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_db
from app.security import decode_access_token

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass
class CurrentUser:
    id: uuid.UUID
    tenant_id: uuid.UUID
    email: str
    full_name: str
    permissions: set[str]


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> CurrentUser:
    unauthorized = HTTPException(
        status_code=401,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if creds is None:
        raise unauthorized

    try:
        claims = decode_access_token(creds.credentials)
        user_id = uuid.UUID(claims["sub"])
        tenant_id = uuid.UUID(claims["tid"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise unauthorized

    user = (
        db.execute(
            text(
                """
                SELECT id, tenant_id, email, full_name
                FROM users
                WHERE id = :id AND tenant_id = :tid AND is_active
                """
            ),
            {"id": user_id, "tid": tenant_id},
        )
        .mappings()
        .first()
    )
    if user is None:
        raise unauthorized

    # Permissions are read from the database on every request, so removing a
    # role takes effect immediately instead of waiting for the token to expire.
    codes = (
        db.execute(
            text(
                """
                SELECT DISTINCT p.code
                FROM user_roles ur
                JOIN roles r             ON r.id = ur.role_id AND r.tenant_id = :tid
                JOIN role_permissions rp ON rp.role_id = r.id
                JOIN permissions p       ON p.id = rp.permission_id
                WHERE ur.user_id = :uid
                """
            ),
            {"uid": user_id, "tid": tenant_id},
        )
        .scalars()
        .all()
    )

    return CurrentUser(
        id=user["id"],
        tenant_id=user["tenant_id"],
        email=user["email"],
        full_name=user["full_name"],
        permissions=set(codes),
    )


def require_permission(code: str):
    """Use as: user = Depends(require_permission("sales.order.create"))"""

    def checker(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if code not in user.permissions:
            raise HTTPException(status_code=403, detail=f"Missing permission: {code}")
        return user

    return checker
