# Mini ERP

[![CI](https://github.com/ridminawodya/ERP/actions/workflows/ci.yml/badge.svg)](https://github.com/ridminawodya/ERP/actions/workflows/ci.yml)
[![Docker end-to-end](https://github.com/ridminawodya/ERP/actions/workflows/docker-e2e.yml/badge.svg)](https://github.com/ridminawodya/ERP/actions/workflows/docker-e2e.yml)

A multi-tenant ERP covering **inventory, purchasing, sales and double-entry accounting**, with a React dashboard on top.
It is built so that the *database itself* enforces the rules that matter: the books always balance, posted
ledger entries can't be altered, stock can never go negative or be oversold, and nothing is ever posted twice.

Python · FastAPI · PostgreSQL · Alembic · React · TypeScript · Docker · GitHub Actions

![Dashboard: revenue, net income, cash, receivables, inventory and a balance sheet that says "Balanced"](docs/screenshots/dashboard.png)

| | |
|---|---|
| ![Creating a sales order with a live total](docs/screenshots/sales-order.png) | ![Profit & loss and balance sheet computed from the ledger](docs/screenshots/finance.png) |
| ![The double-entry lines behind a goods receipt](docs/screenshots/journal-entry.png) | ![The dashboard on a phone](docs/screenshots/mobile.png) |

## What it guarantees, and how that is proven

| Guarantee | How it is enforced | Proven by |
|---|---|---|
| Every journal entry balances | Python check **and** a deferred PostgreSQL trigger at `COMMIT` | `test_database_rules`, the books-consistency checker |
| Posted ledger entries are immutable | Triggers: no edits, no new lines, no deletes. The only allowed change is `POSTED` to `REVERSED` | `test_database_rules` |
| Stock can't be oversold, even under concurrency | One guarded `UPDATE ... WHERE on_hand + delta >= reserved`, re-checked after the row lock | 25 simultaneous withdrawals of 10 units: exactly 10 succeed |
| Customers are never promised stock you don't have | Reservations are all-or-nothing per order; `CHECK (reserved <= on_hand)` | 6 orders racing for 10 units: exactly 3 confirmed |
| A retried request never double-counts | `Idempotency-Key` header (sent by the UI on every money or stock action) plus unique constraints | replay tests for receipts, shipments, invoices, payments |
| A failure leaves no half-finished business | Receipt, shipment, invoice and payment each = stock + ledger + events in **one transaction** | closed-fiscal-period tests roll everything back |
| Companies can't see each other's data | Every query is tenant-scoped; every foreign id is ownership-checked | cross-tenant `404` tests on every module |
| Books, stock, reservations and receivables agree | A consistency checker runs after the business tests | inventory account = stock valuation; ledger receivables = unpaid invoices |
| The UI and API can't silently drift apart | A contract test runs the UI's real API client against the live backend | `frontend/src/contract` |

## Quick start (Docker)

```bash
cp .env.example .env          # Windows: copy .env.example .env
# edit .env: set POSTGRES_PASSWORD, and JWT_SECRET (generate one with:
#   python -c "import secrets; print(secrets.token_hex(32))")
docker compose up -d --build
```

| What | Where |
|---|---|
| **The web app** | http://localhost:8080 (choose "Create a company" on the sign-in page) |
| API documentation | http://localhost:8000/docs |
| PostgreSQL | localhost:5434 |

The API container applies database migrations on every start. The web app is served by nginx, which forwards
`/api` to the API, so the browser only ever talks to one origin (no CORS configuration needed).

A guided tour once you are signed in: **Inventory** (create a warehouse and a product), **Purchasing** (order and
receive it), **Sales** (create an order, confirm, ship, invoice, record payment), then watch the **Dashboard** and
**Finance** pages update.

Prefer a script? These run a complete business cycle through the API and print the financial statements:

```
pip install httpx
python backend/scripts/order_to_cash_demo.py --tenant acme --email you@example.com --password "CorrectHorse-42"
python backend/scripts/oversell_demo.py      --tenant acme --email you@example.com --password "CorrectHorse-42"
```

![Oversell demo: 25 concurrent withdrawals, exactly 10 succeed](docs/oversell-demo.png)
![Order-to-cash demo: the books balance](docs/order-to-cash-demo.png)

## Development

```bash
docker compose up -d db                   # PostgreSQL only, on localhost:5434

# API
cd backend
python -m venv .venv && .venv\Scripts\activate        # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env                      # then set DATABASE_URL (port 5434) and JWT_SECRET
alembic upgrade head
uvicorn app.main:app --reload             # http://localhost:8000/docs

# Web app (in a second terminal)
cd frontend
npm ci
npm run dev                               # http://localhost:5173, proxies /api to localhost:8000
```

## Tests

| Layer | Command | What it covers |
|---|---|---|
| Backend | `cd backend && pytest` | 50 tests on a real PostgreSQL: rules, concurrency, rollbacks, tenant isolation, migrations up/down/up |
| Backend lint | `cd backend && ruff check .` | unused code, import order |
| Frontend | `cd frontend && npm test` | 23 component and unit tests (sign-in, dashboard numbers, order screen permissions, idempotency keys) |
| Contract | `cd frontend && API_BASE=http://localhost:8000 npm run test:contract` | the UI's API client against the live API |
| Browser | `python e2e/browser_journey.py` | a new user runs the whole business cycle in Chromium, phone layout included |

The backend suite builds a throwaway `erp_test` database from `db/schema.sql` plus every migration, so it never
touches development data (it refuses to run against any database not named `*_test`). CI runs the backend and
frontend checks on every push, and a separate workflow starts the full Docker stack and runs the contract and
browser tests against it. Browser screenshots are kept as a build artifact.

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

Access is role-based (Admin, Sales, Warehouse, Accountant), checked on every request from the database, and the
web app only shows what the signed-in user's role allows.

## Design notes

- **Security**: Argon2id password hashes, short-lived JWTs, account lockout after 5 failures, identical responses for
  "wrong password" and "unknown user", an audit trail, a strict `Content-Security-Policy` on the web app, and a refusal
  to start with a weak signing secret. The access token lives in `sessionStorage` (cleared when the tab closes);
  httpOnly refresh cookies would be the next hardening step.
- **Transactional outbox**: domain events are written in the same transaction as the change that caused them, so an
  event is never lost and never emitted for something that rolled back. (The relay to a message broker is on the roadmap.)
- **Inventory** is an append-only movement log; `stock_levels` is a read model updated in the same transaction and
  verified against the log by the tests.
- **Gap-free document numbers** (`PO-2026-00001`) are allocated inside the transaction, so a rollback never burns one.
- **Schema changes** are versioned Alembic migrations, each tested to apply, roll back and re-apply.
- **Frontend**: React with TypeScript (strict), TanStack Query for server state, no UI framework. Every money or stock
  action generates an idempotency key per dialog, so a double click or a retry after a timeout cannot post twice.

## Project layout

```
backend/            FastAPI app (routers, ledger, stock service, auth), Alembic migrations, tests, demo scripts
frontend/           React + TypeScript web app (Vite), nginx config and Dockerfile
e2e/                Browser end-to-end test (Playwright)
db/schema.sql       Base schema (tables, constraints, triggers)
docker-compose.yml  Database, API and web app
.github/workflows/  CI (lint, tests, build) and Docker end-to-end
```

## Known limitations and roadmap

Single currency per company; no returns or credit notes (a posted entry is corrected by reversal, and a reversal
endpoint is not built yet); no fiscal-year close; refresh tokens; the outbox relay to Kafka or RabbitMQ; metrics and
tracing.
