"""Append-only audit trail helper. Never log passwords or tokens here."""
import json
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session


def _dump(value: dict | None) -> str | None:
    # default=str makes Decimal, UUID and datetime values JSON-safe
    return json.dumps(value, default=str) if value is not None else None


def write_audit(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None = None,
    before: dict | None = None,
    after: dict | None = None,
    ip: str | None = None,
) -> None:
    db.execute(
        text(
            """
            INSERT INTO audit_log
                (tenant_id, user_id, action, entity_type, entity_id,
                 before_data, after_data, ip_address)
            VALUES
                (:tenant_id, :user_id, :action, :entity_type, :entity_id,
                 CAST(:before AS jsonb), CAST(:after AS jsonb), CAST(:ip AS inet))
            """
        ),
        {
            "tenant_id": tenant_id,
            "user_id": user_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "before": _dump(before),
            "after": _dump(after),
            "ip": ip,
        },
    )
