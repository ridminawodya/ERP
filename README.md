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
The database is available on `localhost:5433` with the schema pre-loaded.