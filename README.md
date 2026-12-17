# Mini ERP

[![CI](https://github.com/ridminawodya/ERP/actions/workflows/ci.yml/badge.svg)](https://github.com/ridminawodya/ERP/actions/workflows/ci.yml)
[![Docker end-to-end](https://github.com/ridminawodya/ERP/actions/workflows/docker-e2e.yml/badge.svg)](https://github.com/ridminawodya/ERP/actions/workflows/docker-e2e.yml)

A multi-tenant ERP backend covering **inventory, purchasing, sales and double-entry accounting**, built so that
the *database itself* enforces the rules that matter: the books always balance, stock can never go negative or be
oversold, and nothing is ever posted twice.

Python · FastAPI · PostgreSQL · Alembic · Docker · GitHub Actions

![Oversell demo: 25 concurrent withdrawals, exactly 10 succeed](docs/oversell-demo.png)

## What it guarantees, and how that is proven

| Guarantee | How it is enforced | Proven by |
|---|---|---|
| Every journal entry balances | Python check **and** a deferred PostgreSQL trigger at `COMMIT` | `test_database_rules`, `assert_books_consistent` |
| Posted ledger entries can't be deleted or have their lines changed | Database triggers; corrections are reversals | `test_database_rules` | 
| Stock can't be oversold, even under concurrency | One guarded `UPDATE ... WHERE on_hand + delta >= reserved`, re-checked after the row lock | 25 simultaneous withdrawals of 10 units: exactly 10 succeed |
| Customers are never promised stock you don't have | Reservations are all-or-nothing per order; `CHECK (reserved <= on_hand)` | 6 orders racing for 10 units: exactly 3 confirmed |
| A retried request never double-counts | `Idempotency-Key` header + unique constraints on source documents | replay tests for receipts, shipments, payments |
| A failure leaves no half-finished business | Receipt/shipment/invoice = stock + ledger + events in **one transaction** | closed-fiscal-period tests roll everything back |
| Companies can't see each other's data | Every query is tenant-scoped; every foreign id is ownership-checked | cross-tenant `404` tests on every module |
| Books, stock, reservations and receivables agree | Consistency checker run after the business tests | inventory account = stock valuation; ledger receivables = unpaid invoices |

## Quick start (Docker)

```bash
cp .env.example .env          # Windows: copy .env.example .env
# edit .env: set POSTGRES_PASSWORD, and JWT_SECRET (generate one with:
#   python -c "import secrets; print(secrets.token_hex(32))")
docker compose up -d --build
```

The API starts on **http://localhost:8000/docs** (interactive documentation). The container applies database
migrations automatically on every start.

Run a complete business cycle (buy, sell, ship, invoice, get paid) and print the profit & loss and balance sheet:

```bash
# register a company once (or use POST /auth/register-tenant in /docs)
curl -X POST http://localhost:8000/auth/register-tenant -H "Content-Type: application/json" \
  -d '{"company_name":"Acme Ltd","slug":"acme","admin_email":"you@example.com","admin_full_name":"You","password":"CorrectHorse-42"}'

pip install httpx
python backend/scripts/order_to_cash_demo.py --tenant acme --email you@example.com --password "CorrectHorse-42"
python backend/scripts/oversell_demo.py     --tenant acme --email you@example.com --password "CorrectHorse-42"
```

## Development without Docker for the API

```bash
docker compose up -d db                   # PostgreSQL only, on localhost:5434
cd backend
python -m venv .venv && .venv\Scripts\activate        # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env                      # then set DATABASE_URL (port 5434) and JWT_SECRET
alembic upgrade head
uvicorn app.main:app --reload
```

## Tests

```bash
cd backend
pytest        # needs PostgreSQL running (docker compose up -d db)
ruff check .
```

The suite builds a throwaway `erp_test` database from `db/schema.sql` plus every migration, so it never touches
development data (it refuses to run against any database not named `*_test`). It includes concurrency tests,
rollback tests, tenant-isolation tests and a migration up/down/up test. CI runs the same commands against a
PostgreSQL service container on every push.

## The business cycle and its ledger postings

```mermaid
flowchart LR
    PO[Purchase order] -->|approve, receive goods| STOCK[(Stock)]
    STOCK -->|confirm order: reserve| SO[Sales order]
    SO -->|ship| STOCK
    SO -->|invoice| INV[Invoice]
    INV -->|payment| CASH[Bank]
```

| Event | Journal entry (automatic) |
|---|---|
| Goods received from supplier | Dr Inventory 1300 / Cr Accounts Payable 2000 |
| Goods shipped to customer | Dr Cost of Goods Sold 5000 / Cr Inventory 1300 (at moving-average cost) |
| Invoice issued | Dr Accounts Receivable 1100 / Cr Sales Revenue 4000 + Cr Sales Tax Payable 2200 |
| Payment received | Dr Bank 1000 / Cr Accounts Receivable 1100 |

Reports computed from the ledger: trial balance, profit & loss, balance sheet.

## API overview

| Area | Endpoints |
|---|---|
| Auth | `POST /auth/register-tenant`, `POST /auth/login`, `GET /auth/me` |
| Inventory | `/products`, `/warehouses`, `POST /stock/receive`, `POST /stock/adjust`, `GET /stock/levels`, `GET /stock/movements` |
| Purchasing | `/suppliers`, `/purchase-orders` (+ `/approve`, `/cancel`, `/receive`) |
| Sales | `/customers`, `/sales-orders` (+ `/confirm`, `/cancel`, `/ship`, `/invoice`), `/invoices`, `POST /invoices/{id}/payments` |
| Finance | `/finance/journal-entries`, `/finance/trial-balance`, `/finance/profit-and-loss`, `/finance/balance-sheet` |

Access is role-based (Admin, Sales, Warehouse, Accountant), checked on every request from the database.

## Design notes

- **Security**: Argon2id password hashes, short-lived JWTs, account lockout after 5 failures, identical responses for
  "wrong password" and "unknown user", a full audit trail, and a refusal to start with a weak signing secret.
- **Transactional outbox**: domain events are written in the same transaction as the change that caused them, so an
  event is never lost and never emitted for something that rolled back. (The relay to a message broker is on the roadmap.)
- **Inventory** is an append-only movement log; `stock_levels` is a read model updated in the same transaction and
  verified against the log by the tests.
- **Gap-free document numbers** (`PO-2026-00001`) are allocated inside the transaction, so a rollback never burns one.
- **Schema changes** are versioned Alembic migrations, each tested to apply, roll back and re-apply.

## Project layout

```
backend/
  app/            FastAPI application (routers, ledger, stock service, auth)
  migrations/     Alembic migrations
  scripts/        Demo scripts (order-to-cash, oversell proof)
  tests/          pytest suite (real PostgreSQL)
db/schema.sql     Base schema (tables, constraints, triggers)
docker-compose.yml
.github/workflows/  CI (lint + tests) and Docker end-to-end
```

## Known limitations and roadmap

Single currency per company; no returns or credit notes; no fiscal-year close; the outbox relay to Kafka/RabbitMQ,
a frontend dashboard, and observability (metrics, tracing) are next.
