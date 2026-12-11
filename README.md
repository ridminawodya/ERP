# Mini ERP

A modular, multi-tenant ERP built with production-grade engineering practices:
double-entry ledger, event-driven architecture, RBAC, observability, and CI/CD.

## Modules
- Inventory and purchasing
- Sales and invoicing
- Finance (double-entry ledger)
- Users, roles, and audit trail

## Status
Work in progress. Currently: database schema.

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