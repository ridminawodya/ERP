"""Transactional outbox: write the event in the SAME transaction as the business change.

A separate relay process (added later) reads unpublished rows and sends them to
the message broker, so an event is never lost and never sent for a rolled-back change.
"""
import json
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session


def emit_event(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    aggregate_type: str,
    aggregate_id: uuid.UUID,
    event_type: str,
    payload: dict,
) -> uuid.UUID:
    event_id = uuid.uuid4()
    db.execute(
        text(
            """
            INSERT INTO outbox_events
                (id, tenant_id, aggregate_type, aggregate_id, event_type, payload)
            VALUES
                (:id, :tenant_id, :aggregate_type, :aggregate_id, :event_type,
                 CAST(:payload AS jsonb))
            """
        ),
        {
            "id": event_id,
            "tenant_id": tenant_id,
            "aggregate_type": aggregate_type,
            "aggregate_id": aggregate_id,
            "event_type": event_type,
            "payload": json.dumps(payload, default=str),
        },
    )
    return event_id
