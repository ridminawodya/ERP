"""Append-only audit trail helper. Never log passwords or tokens here."""
import json
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session


def write_audit(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None = None,
    after: dict | None = None,
    ip: str | None = None,
) -> None:
    db.execute(
        text(
            """
            INSERT INTO audit_log
                (tenant_id, user_id, action, entity_type, entity_id, after_data, ip_address)
            VALUES
                (:tenant_id, :user_id, :action, :entity_type, :entity_id,
                 CAST(:after AS jsonb), CAST(:ip AS inet))
            """
        ),
        {
            "tenant_id": tenant_id,
            "user_id": user_id,
            "action": action,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "after": json.dumps(after) if after is not None else None,
            "ip": ip,
        },
    )
