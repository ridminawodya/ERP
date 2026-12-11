# Mini ERP

A modular, multi-tenant ERP built with production-grade engineering practices:
double-entry ledger, event-driven architecture, RBAC, observability, and CI/CD.

## Modules
- Inventory and purchasing
- Sales and invoicing
- Finance (double-entry ledger)
- Users, roles, and audit trail

## Status
Working: database schema, authentication and permissions, inventory with stock movements.
Next: purchasing, sales, and automatic ledger postings.

## Database
Run `db/schema.sql` on PostgreSQL 15+ to create the schema.

## Quick start
    copy .env.example .env
    docker compose up -d
    cd backend
    python -m venv .venv
    .venv\Scripts\activate
    pip install -r requirements.txt
    copy .env.example .env
    alembic upgrade head
    uvicorn app.main:app --reload
The database is on `localhost:5434`; API docs are at http://127.0.0.1:8000/docs

## Highlights
- Double-entry ledger enforced by the database (unbalanced entries are rejected at commit)
- Multi-tenant, with JWT auth, Argon2 password hashing, account lockout, and role-based permissions
- Inventory as an append-only movement ledger, with moving-average costing
- Idempotent stock operations and a transactional outbox for events
- Oversell protection under concurrency:
      python backend/scripts/oversell_demo.py --tenant acme --email you@example.com --password "..."
  25 simultaneous withdrawals against 10 units: exactly 10 succeed, stock ends at 0.