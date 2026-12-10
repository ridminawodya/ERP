-- =====================================================================
-- Mini ERP data model (PostgreSQL 15+)
-- Modules: platform, master data, inventory, purchasing, sales, finance
-- Conventions:
--   * every business table has tenant_id (multi-tenancy, enforced by RLS)
--   * money = numeric(18,4), quantities = numeric(18,4)
--   * ids are UUIDs, timestamps are timestamptz
--   * posted financial/stock records are immutable: corrections are reversals
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS "pgcrypto";   -- gen_random_uuid()

-- ---------------------------------------------------------------------
-- 1. PLATFORM: tenants, users, RBAC, audit, events
-- ---------------------------------------------------------------------
CREATE TABLE tenants (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name          text NOT NULL,
    base_currency char(3) NOT NULL DEFAULT 'USD',
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE users (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants(id),
    email         text NOT NULL,
    full_name     text NOT NULL,
    is_active     boolean NOT NULL DEFAULT true,
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, email)
);

CREATE TABLE roles (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants(id),
    name        text NOT NULL,
    UNIQUE (tenant_id, name)
);

CREATE TABLE permissions (
    id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    code  text NOT NULL UNIQUE            -- e.g. 'sales.order.create', 'finance.journal.post'
);

CREATE TABLE role_permissions (
    role_id        uuid NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    permission_id  uuid NOT NULL REFERENCES permissions(id),
    PRIMARY KEY (role_id, permission_id)
);

CREATE TABLE user_roles (
    user_id  uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role_id  uuid NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, role_id)
);

-- Who did what, when, to which record. Append-only.
CREATE TABLE audit_log (
    id           bigserial PRIMARY KEY,
    tenant_id    uuid NOT NULL,
    user_id      uuid,
    action       text NOT NULL,            -- 'CREATE','UPDATE','POST','REVERSE','LOGIN_FAILED'
    entity_type  text NOT NULL,
    entity_id    uuid,
    before_data  jsonb,
    after_data   jsonb,
    ip_address   inet,
    occurred_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_audit_entity ON audit_log (tenant_id, entity_type, entity_id);
CREATE INDEX idx_audit_time   ON audit_log (tenant_id, occurred_at DESC);

-- Transactional outbox: written in the same DB transaction as the business change,
-- then relayed to Kafka/RabbitMQ by a background publisher.
CREATE TABLE outbox_events (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      uuid NOT NULL,
    aggregate_type text NOT NULL,          -- 'SalesOrder'
    aggregate_id   uuid NOT NULL,
    event_type     text NOT NULL,          -- 'SalesOrderConfirmed'
    payload        jsonb NOT NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    published_at   timestamptz             -- NULL = not yet sent
);
CREATE INDEX idx_outbox_unpublished ON outbox_events (created_at) WHERE published_at IS NULL;

-- Idempotency for consumers: skip events already handled.
CREATE TABLE processed_events (
    consumer    text NOT NULL,
    event_id    uuid NOT NULL,
    processed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (consumer, event_id)
);

-- ---------------------------------------------------------------------
-- 2. MASTER DATA
-- ---------------------------------------------------------------------
CREATE TABLE partners (                    -- customers and suppliers in one table
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid NOT NULL REFERENCES tenants(id),
    code         text NOT NULL,
    name         text NOT NULL,
    is_customer  boolean NOT NULL DEFAULT false,
    is_supplier  boolean NOT NULL DEFAULT false,
    email        text,
    phone        text,
    billing_address  jsonb,
    payment_terms_days int NOT NULL DEFAULT 30,
    is_active    boolean NOT NULL DEFAULT true,
    created_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, code),
    CHECK (is_customer OR is_supplier)
);

CREATE TABLE products (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants(id),
    sku           text NOT NULL,
    name          text NOT NULL,
    unit          text NOT NULL DEFAULT 'pcs',
    is_stocked    boolean NOT NULL DEFAULT true,
    sale_price    numeric(18,4) NOT NULL DEFAULT 0 CHECK (sale_price >= 0),
    standard_cost numeric(18,4) NOT NULL DEFAULT 0 CHECK (standard_cost >= 0),
    reorder_level numeric(18,4) NOT NULL DEFAULT 0,
    is_active     boolean NOT NULL DEFAULT true,
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, sku)
);

CREATE TABLE warehouses (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  uuid NOT NULL REFERENCES tenants(id),
    code       text NOT NULL,
    name       text NOT NULL,
    UNIQUE (tenant_id, code)
);

-- Document numbering per tenant/type/year, no gaps (use SELECT ... FOR UPDATE)
CREATE TABLE number_sequences (
    tenant_id  uuid NOT NULL REFERENCES tenants(id),
    doc_type   text NOT NULL,              -- 'SO','PO','INV','JE'
    year       int  NOT NULL,
    last_value bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (tenant_id, doc_type, year)
);

-- ---------------------------------------------------------------------
-- 3. FINANCE: chart of accounts, periods, double-entry journal
-- ---------------------------------------------------------------------
CREATE TYPE account_type AS ENUM ('ASSET','LIABILITY','EQUITY','REVENUE','EXPENSE');

CREATE TABLE accounts (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants(id),
    code        text NOT NULL,             -- '1100'
    name        text NOT NULL,             -- 'Accounts Receivable'
    type        account_type NOT NULL,
    parent_id   uuid REFERENCES accounts(id),
    is_postable boolean NOT NULL DEFAULT true,   -- false for header accounts
    is_active   boolean NOT NULL DEFAULT true,
    UNIQUE (tenant_id, code)
);

CREATE TABLE fiscal_periods (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  uuid NOT NULL REFERENCES tenants(id),
    start_date date NOT NULL,
    end_date   date NOT NULL,
    is_closed  boolean NOT NULL DEFAULT false,
    UNIQUE (tenant_id, start_date),
    CHECK (end_date > start_date)
);

CREATE TYPE journal_status AS ENUM ('DRAFT','POSTED','REVERSED');

CREATE TABLE journal_entries (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants(id),
    entry_number  text,                    -- assigned on posting
    entry_date    date NOT NULL,
    description   text NOT NULL,
    status        journal_status NOT NULL DEFAULT 'DRAFT',
    source_type   text,                    -- 'SalesInvoice','GoodsReceipt','Manual'
    source_id     uuid,                    -- link back to originating document
    reverses_id   uuid REFERENCES journal_entries(id),
    created_by    uuid REFERENCES users(id),
    posted_by     uuid REFERENCES users(id),
    posted_at     timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, entry_number),
    -- one automatic entry per source document: prevents double-posting on event replay
    UNIQUE (tenant_id, source_type, source_id)
);

CREATE TABLE journal_lines (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL,
    entry_id    uuid NOT NULL REFERENCES journal_entries(id) ON DELETE CASCADE,
    line_no     int  NOT NULL,
    account_id  uuid NOT NULL REFERENCES accounts(id),
    partner_id  uuid REFERENCES partners(id),      -- sub-ledger link (AR/AP)
    debit       numeric(18,4) NOT NULL DEFAULT 0 CHECK (debit  >= 0),
    credit      numeric(18,4) NOT NULL DEFAULT 0 CHECK (credit >= 0),
    currency    char(3) NOT NULL,
    fx_rate     numeric(18,8) NOT NULL DEFAULT 1,  -- to tenant base currency
    memo        text,
    UNIQUE (entry_id, line_no),
    CHECK ((debit = 0) <> (credit = 0))            -- exactly one side per line
);
CREATE INDEX idx_jl_account ON journal_lines (tenant_id, account_id);

-- INVARIANT: total debits = total credits for every entry, checked at COMMIT.
CREATE OR REPLACE FUNCTION check_entry_balanced() RETURNS trigger AS $$
DECLARE
    diff numeric;
BEGIN
    SELECT COALESCE(SUM(debit - credit), 0) INTO diff
    FROM journal_lines WHERE entry_id = COALESCE(NEW.entry_id, OLD.entry_id);
    IF diff <> 0 THEN
        RAISE EXCEPTION 'Journal entry % is unbalanced by %',
            COALESCE(NEW.entry_id, OLD.entry_id), diff;
    END IF;
    RETURN NULL;
END $$ LANGUAGE plpgsql;

CREATE CONSTRAINT TRIGGER trg_entry_balanced
    AFTER INSERT OR UPDATE OR DELETE ON journal_lines
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION check_entry_balanced();

-- INVARIANT: posted entries cannot be edited or deleted; reverse them instead.
CREATE OR REPLACE FUNCTION block_posted_changes() RETURNS trigger AS $$
BEGIN
    IF TG_TABLE_NAME = 'journal_entries' THEN
        IF OLD.status = 'POSTED' AND TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'Posted journal entries cannot be deleted';
        END IF;
        IF OLD.status = 'POSTED' AND TG_OP = 'UPDATE'
           AND NEW.status NOT IN ('POSTED','REVERSED') THEN
            RAISE EXCEPTION 'Posted journal entries cannot be modified';
        END IF;
    ELSE  -- journal_lines
        IF EXISTS (SELECT 1 FROM journal_entries
                   WHERE id = COALESCE(OLD.entry_id, NEW.entry_id)
                     AND status <> 'DRAFT') THEN
            RAISE EXCEPTION 'Lines of a posted journal entry are immutable';
        END IF;
    END IF;
    RETURN COALESCE(NEW, OLD);
END $$ LANGUAGE plpgsql;

CREATE TRIGGER trg_je_immutable BEFORE UPDATE OR DELETE ON journal_entries
    FOR EACH ROW EXECUTE FUNCTION block_posted_changes();
CREATE TRIGGER trg_jl_immutable BEFORE UPDATE OR DELETE ON journal_lines
    FOR EACH ROW EXECUTE FUNCTION block_posted_changes();

-- ---------------------------------------------------------------------
-- 4. INVENTORY: append-only movement ledger + derived balances
-- ---------------------------------------------------------------------
CREATE TYPE movement_type AS ENUM
    ('RECEIPT','ISSUE','ADJUSTMENT','TRANSFER_IN','TRANSFER_OUT','RETURN_IN','RETURN_OUT');

-- Source of truth. quantity is signed: + in, - out.
CREATE TABLE stock_movements (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants(id),
    product_id    uuid NOT NULL REFERENCES products(id),
    warehouse_id  uuid NOT NULL REFERENCES warehouses(id),
    movement_type movement_type NOT NULL,
    quantity      numeric(18,4) NOT NULL CHECK (quantity <> 0),
    unit_cost     numeric(18,4) NOT NULL DEFAULT 0,
    source_type   text NOT NULL,           -- 'GoodsReceipt','SalesShipment','Adjustment'
    source_id     uuid NOT NULL,
    source_line_id uuid NOT NULL,
    occurred_at   timestamptz NOT NULL DEFAULT now(),
    created_by    uuid REFERENCES users(id),
    -- idempotency: a document line can only move stock once
    UNIQUE (tenant_id, source_type, source_line_id, movement_type)
);
CREATE INDEX idx_sm_product ON stock_movements (tenant_id, product_id, warehouse_id);

-- Fast read model, kept in sync in the same transaction as each movement.
-- Can always be rebuilt: SELECT SUM(quantity) FROM stock_movements GROUP BY ...
CREATE TABLE stock_levels (
    tenant_id     uuid NOT NULL,
    product_id    uuid NOT NULL REFERENCES products(id),
    warehouse_id  uuid NOT NULL REFERENCES warehouses(id),
    on_hand       numeric(18,4) NOT NULL DEFAULT 0,
    reserved      numeric(18,4) NOT NULL DEFAULT 0,   -- confirmed sales orders not yet shipped
    avg_cost      numeric(18,4) NOT NULL DEFAULT 0,   -- moving average
    version       int NOT NULL DEFAULT 0,             -- optimistic locking
    PRIMARY KEY (tenant_id, product_id, warehouse_id),
    CHECK (on_hand >= 0),                             -- no negative stock
    CHECK (reserved >= 0)
);

-- ---------------------------------------------------------------------
-- 5. PURCHASING
-- ---------------------------------------------------------------------
CREATE TYPE po_status AS ENUM ('DRAFT','APPROVED','PARTIALLY_RECEIVED','RECEIVED','CANCELLED');

CREATE TABLE purchase_orders (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants(id),
    po_number     text NOT NULL,
    supplier_id   uuid NOT NULL REFERENCES partners(id),
    status        po_status NOT NULL DEFAULT 'DRAFT',
    order_date    date NOT NULL DEFAULT current_date,
    expected_date date,
    currency      char(3) NOT NULL,
    total_amount  numeric(18,4) NOT NULL DEFAULT 0,
    approved_by   uuid REFERENCES users(id),
    created_by    uuid REFERENCES users(id),
    created_at    timestamptz NOT NULL DEFAULT now(),
    version       int NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, po_number)
);

CREATE TABLE purchase_order_lines (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid NOT NULL,
    po_id        uuid NOT NULL REFERENCES purchase_orders(id) ON DELETE CASCADE,
    line_no      int NOT NULL,
    product_id   uuid NOT NULL REFERENCES products(id),
    quantity     numeric(18,4) NOT NULL CHECK (quantity > 0),
    received_qty numeric(18,4) NOT NULL DEFAULT 0 CHECK (received_qty >= 0),
    unit_price   numeric(18,4) NOT NULL CHECK (unit_price >= 0),
    UNIQUE (po_id, line_no)
);

CREATE TABLE goods_receipts (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid NOT NULL REFERENCES tenants(id),
    receipt_number text NOT NULL,
    po_id        uuid NOT NULL REFERENCES purchase_orders(id),
    warehouse_id uuid NOT NULL REFERENCES warehouses(id),
    received_at  timestamptz NOT NULL DEFAULT now(),
    received_by  uuid REFERENCES users(id),
    UNIQUE (tenant_id, receipt_number)
);

CREATE TABLE goods_receipt_lines (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL,
    receipt_id  uuid NOT NULL REFERENCES goods_receipts(id) ON DELETE CASCADE,
    po_line_id  uuid NOT NULL REFERENCES purchase_order_lines(id),
    product_id  uuid NOT NULL REFERENCES products(id),
    quantity    numeric(18,4) NOT NULL CHECK (quantity > 0),
    unit_cost   numeric(18,4) NOT NULL CHECK (unit_cost >= 0)
);

-- ---------------------------------------------------------------------
-- 6. SALES: orders -> shipments -> invoices -> payments
-- ---------------------------------------------------------------------
CREATE TYPE so_status AS ENUM ('DRAFT','CONFIRMED','PARTIALLY_SHIPPED','SHIPPED','INVOICED','CANCELLED');

CREATE TABLE sales_orders (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid NOT NULL REFERENCES tenants(id),
    so_number    text NOT NULL,
    customer_id  uuid NOT NULL REFERENCES partners(id),
    warehouse_id uuid NOT NULL REFERENCES warehouses(id),
    status       so_status NOT NULL DEFAULT 'DRAFT',
    order_date   date NOT NULL DEFAULT current_date,
    currency     char(3) NOT NULL,
    subtotal     numeric(18,4) NOT NULL DEFAULT 0,
    tax_total    numeric(18,4) NOT NULL DEFAULT 0,
    total_amount numeric(18,4) NOT NULL DEFAULT 0,
    created_by   uuid REFERENCES users(id),
    created_at   timestamptz NOT NULL DEFAULT now(),
    version      int NOT NULL DEFAULT 0,
    UNIQUE (tenant_id, so_number)
);

CREATE TABLE sales_order_lines (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid NOT NULL,
    so_id        uuid NOT NULL REFERENCES sales_orders(id) ON DELETE CASCADE,
    line_no      int NOT NULL,
    product_id   uuid NOT NULL REFERENCES products(id),
    quantity     numeric(18,4) NOT NULL CHECK (quantity > 0),
    shipped_qty  numeric(18,4) NOT NULL DEFAULT 0 CHECK (shipped_qty >= 0),
    unit_price   numeric(18,4) NOT NULL CHECK (unit_price >= 0),
    discount_pct numeric(5,2) NOT NULL DEFAULT 0 CHECK (discount_pct BETWEEN 0 AND 100),
    tax_rate     numeric(5,2) NOT NULL DEFAULT 0,
    UNIQUE (so_id, line_no),
    CHECK (shipped_qty <= quantity)
);

CREATE TABLE shipments (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants(id),
    shipment_number text NOT NULL,
    so_id         uuid NOT NULL REFERENCES sales_orders(id),
    warehouse_id  uuid NOT NULL REFERENCES warehouses(id),
    shipped_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, shipment_number)
);

CREATE TABLE shipment_lines (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL,
    shipment_id uuid NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
    so_line_id  uuid NOT NULL REFERENCES sales_order_lines(id),
    product_id  uuid NOT NULL REFERENCES products(id),
    quantity    numeric(18,4) NOT NULL CHECK (quantity > 0)
);

CREATE TYPE invoice_status AS ENUM ('DRAFT','ISSUED','PARTIALLY_PAID','PAID','VOID');

CREATE TABLE invoices (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id     uuid NOT NULL REFERENCES tenants(id),
    invoice_number text NOT NULL,
    so_id         uuid REFERENCES sales_orders(id),
    customer_id   uuid NOT NULL REFERENCES partners(id),
    status        invoice_status NOT NULL DEFAULT 'DRAFT',
    issue_date    date NOT NULL DEFAULT current_date,
    due_date      date NOT NULL,
    currency      char(3) NOT NULL,
    subtotal      numeric(18,4) NOT NULL,
    tax_total     numeric(18,4) NOT NULL,
    total_amount  numeric(18,4) NOT NULL,
    amount_paid   numeric(18,4) NOT NULL DEFAULT 0,
    journal_entry_id uuid REFERENCES journal_entries(id),   -- ledger posting
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, invoice_number),
    CHECK (amount_paid <= total_amount)
);

CREATE TABLE invoice_lines (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL,
    invoice_id  uuid NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    line_no     int NOT NULL,
    product_id  uuid REFERENCES products(id),
    description text NOT NULL,
    quantity    numeric(18,4) NOT NULL CHECK (quantity > 0),
    unit_price  numeric(18,4) NOT NULL,
    tax_rate    numeric(5,2) NOT NULL DEFAULT 0,
    line_total  numeric(18,4) NOT NULL,
    UNIQUE (invoice_id, line_no)
);

CREATE TABLE payments (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants(id),
    invoice_id  uuid NOT NULL REFERENCES invoices(id),
    amount      numeric(18,4) NOT NULL CHECK (amount > 0),
    method      text NOT NULL,             -- 'BANK','CASH','CARD'
    paid_at     timestamptz NOT NULL DEFAULT now(),
    reference   text,
    journal_entry_id uuid REFERENCES journal_entries(id)
);

-- ---------------------------------------------------------------------
-- 7. MULTI-TENANT ISOLATION (Row-Level Security)
--    The app sets:  SET LOCAL app.tenant_id = '<uuid>';  per transaction.
--    Shown for a few tables; apply the same pattern to every tenant table.
-- ---------------------------------------------------------------------
ALTER TABLE products          ENABLE ROW LEVEL SECURITY;
ALTER TABLE sales_orders      ENABLE ROW LEVEL SECURITY;
ALTER TABLE journal_entries   ENABLE ROW LEVEL SECURITY;
ALTER TABLE stock_movements   ENABLE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation ON products
    USING (tenant_id = current_setting('app.tenant_id')::uuid);
CREATE POLICY tenant_isolation ON sales_orders
    USING (tenant_id = current_setting('app.tenant_id')::uuid);
CREATE POLICY tenant_isolation ON journal_entries
    USING (tenant_id = current_setting('app.tenant_id')::uuid);
CREATE POLICY tenant_isolation ON stock_movements
    USING (tenant_id = current_setting('app.tenant_id')::uuid);

-- ---------------------------------------------------------------------
-- 8. EXAMPLE: what "confirm and invoice a sale" posts to the ledger
--    (the event handler produces these lines; shown here as documentation)
--
--  Invoice issued (revenue recognition):
--     Dr 1100 Accounts Receivable      total_amount
--         Cr 4000 Sales Revenue            subtotal
--         Cr 2200 Sales Tax Payable        tax_total
--
--  Goods shipped (cost of goods sold):
--     Dr 5000 Cost of Goods Sold       qty * avg_cost
--         Cr 1300 Inventory                qty * avg_cost
--
--  Payment received:
--     Dr 1000 Bank                     amount
--         Cr 1100 Accounts Receivable      amount
--
--  Goods received from supplier:
--     Dr 1300 Inventory                qty * unit_cost
--         Cr 2000 Accounts Payable         qty * unit_cost
-- ---------------------------------------------------------------------
