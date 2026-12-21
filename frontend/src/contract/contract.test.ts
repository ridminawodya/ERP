// @vitest-environment node
/**
 * Contract test: runs the UI's real API client against a live backend and checks that
 * every response has the fields the screens read. It is skipped unless API_BASE is set:
 *
 *   API_BASE=http://localhost:8080/api npm test -- contract     (through the nginx proxy)
 *   API_BASE=http://localhost:8000     npm test -- contract     (straight to the API)
 */
import { describe, expect, it } from "vitest";
import { ApiError, api, configureApi } from "../api/client";
import type {
  BalanceSheet, GoodsReceipt, Invoice, InvoiceSummary, JournalEntry, JournalSummary, Payment, ProfitAndLoss, Product,
  PurchaseOrder, PurchaseOrderSummary, SalesOrder, SalesOrderSummary, Shipment, StockLevel, StockMovement, TrialBalance,
  Warehouse, Party, Me,
} from "../api/types";
import { uuid } from "../lib/format";

const BASE = process.env.API_BASE;
const has = (value: object, keys: string[]) => keys.forEach((k) => expect(value, `missing "${k}"`).toHaveProperty(k));

describe.skipIf(!BASE)("UI API client against the live backend", () => {
  const ctx = {} as {
    slug: string; email: string; warehouse: Warehouse; product: Product; supplier: Party; customer: Party;
    po: PurchaseOrder; so: SalesOrder; invoice: Invoice; token: string;
  };
  configureApi({ baseUrl: BASE, getToken: () => ctx.token ?? null });

  it("registers a company and signs in", async () => {
    ctx.slug = `ct-${uuid().slice(0, 8)}`;
    ctx.email = "contract@example.com";
    await api.post("/auth/register-tenant", {
      company_name: "Contract Ltd", slug: ctx.slug, admin_email: ctx.email, admin_full_name: "Contract Test", password: "CorrectHorse-42",
    });
    const login = await api.post<{ access_token: string }>("/auth/login", { tenant: ctx.slug, email: ctx.email, password: "CorrectHorse-42" });
    ctx.token = login.access_token;
    const me = await api.get<Me>("/auth/me");
    has(me, ["id", "tenant_id", "email", "full_name", "permissions"]);
    expect(me.permissions).toEqual(expect.arrayContaining(["finance.journal.read", "sales.shipment.create", "inventory.stock.adjust"]));
  });

  it("creates master data", async () => {
    ctx.warehouse = await api.post<Warehouse>("/warehouses", { code: "MAIN", name: "Main warehouse" });
    ctx.supplier = await api.post<Party>("/suppliers", { code: "SUP", name: "Supplier", payment_terms_days: 30 });
    ctx.customer = await api.post<Party>("/customers", { code: "CUS", name: "Customer", payment_terms_days: 14 });
    ctx.product = await api.post<Product>("/products", { sku: "WIDGET-1", name: "Widget", unit: "pcs", sale_price: "25", standard_cost: "10", reorder_level: "20" });
    has(ctx.product, ["id", "sku", "name", "unit", "is_active", "sale_price", "standard_cost", "reorder_level", "total_on_hand"]);
    has((await api.get<Warehouse[]>("/warehouses"))[0], ["id", "code", "name"]);
    has((await api.get<Party[]>("/customers"))[0], ["id", "code", "name", "payment_terms_days"]);
    has((await api.get<Party[]>("/suppliers"))[0], ["id", "code", "name"]);
  });

  it("buys stock: purchase order, approval, receipt (idempotent)", async () => {
    ctx.po = await api.post<PurchaseOrder>("/purchase-orders", {
      supplier_id: ctx.supplier.id, lines: [{ product_id: ctx.product.id, quantity: "100", unit_price: "10" }],
    });
    has(ctx.po, ["id", "po_number", "status", "total_amount", "supplier_code", "supplier_name", "lines", "receipts"]);
    has(ctx.po.lines[0], ["id", "sku", "product_name", "quantity", "received_qty", "outstanding", "unit_price", "line_total"]);
    await api.post("/purchase-orders/" + ctx.po.id + "/approve");
    const key = uuid();
    const body = { warehouse_id: ctx.warehouse.id, lines: [{ po_line_id: ctx.po.lines[0].id, quantity: "100" }] };
    const first = await api.post<GoodsReceipt>(`/purchase-orders/${ctx.po.id}/receive`, body, key);
    const again = await api.post<GoodsReceipt>(`/purchase-orders/${ctx.po.id}/receive`, body, key);
    has(first, ["id", "receipt_number", "po_status", "total_value", "journal_entry", "duplicate"]);
    expect([first.duplicate, again.duplicate, again.id]).toEqual([false, true, first.id]);
    expect(first.total_value).toBe("1000.0000");

    const list = await api.get<PurchaseOrderSummary[]>("/purchase-orders", { status: "RECEIVED" });
    has(list[0], ["id", "po_number", "status", "total_amount", "supplier_code", "supplier_name", "order_date"]);
    const levels = await api.get<StockLevel[]>("/stock/levels");
    has(levels[0], ["product_id", "sku", "warehouse_code", "on_hand", "reserved", "available", "avg_cost", "stock_value", "below_reorder"]);
    expect(levels[0].on_hand).toBe("100.0000");
    has((await api.get<StockMovement[]>("/stock/movements"))[0], ["id", "occurred_at", "sku", "warehouse_code", "movement_type", "quantity", "unit_cost", "source_type"]);
  });

  it("sells it: order totals, reservation, a clear refusal, shipping", async () => {
    ctx.so = await api.post<SalesOrder>("/sales-orders", {
      customer_id: ctx.customer.id, warehouse_id: ctx.warehouse.id,
      lines: [{ product_id: ctx.product.id, quantity: "40", discount_pct: "10", tax_rate: "15" }],
    });
    has(ctx.so, ["id", "so_number", "status", "subtotal", "tax_total", "total_amount", "customer_code", "warehouse_code", "lines", "shipments", "invoices"]);
    has(ctx.so.lines[0], ["id", "sku", "quantity", "unit_price", "discount_pct", "tax_rate", "shipped_qty", "invoiced_qty", "to_ship", "to_invoice"]);
    expect([ctx.so.subtotal, ctx.so.tax_total, ctx.so.total_amount]).toEqual(["900.0000", "135.0000", "1035.0000"]);
    await api.post(`/sales-orders/${ctx.so.id}/confirm`);

    const greedy = await api.post<SalesOrder>("/sales-orders", {
      customer_id: ctx.customer.id, warehouse_id: ctx.warehouse.id, lines: [{ product_id: ctx.product.id, quantity: "1000" }],
    });
    const refusal = await api.post(`/sales-orders/${greedy.id}/confirm`).catch((e: unknown) => e);
    expect(refusal).toBeInstanceOf(ApiError);
    expect((refusal as ApiError).status).toBe(409);
    expect((refusal as ApiError).message).toBe("Insufficient available stock for WIDGET-1: 60 available, 1000 needed");

    const shipment = await api.post<Shipment>(`/sales-orders/${ctx.so.id}/ship`, { lines: [{ so_line_id: ctx.so.lines[0].id, quantity: "40" }] }, uuid());
    has(shipment, ["id", "shipment_number", "so_status", "cost_of_goods_sold", "journal_entry", "duplicate"]);
    expect(shipment.cost_of_goods_sold).toBe("400.0000");
    const list = await api.get<SalesOrderSummary[]>("/sales-orders", { status: "SHIPPED" });
    has(list[0], ["id", "so_number", "status", "total_amount", "customer_code", "customer_name", "order_date"]);
  });

  it("invoices and collects payment (both idempotent)", async () => {
    const invoiceKey = uuid();
    ctx.invoice = await api.post<Invoice>(`/sales-orders/${ctx.so.id}/invoice`, undefined, invoiceKey);
    const replay = await api.post<Invoice>(`/sales-orders/${ctx.so.id}/invoice`, undefined, invoiceKey);
    expect([ctx.invoice.duplicate, replay.duplicate, replay.id]).toEqual([false, true, ctx.invoice.id]);
    has(ctx.invoice, ["id", "invoice_number", "status", "issue_date", "due_date", "total_amount", "amount_paid", "balance_due", "customer_code", "lines", "payments", "journal_entry"]);
    expect(ctx.invoice.balance_due).toBe("1035.0000");
    has((await api.get<InvoiceSummary[]>("/invoices"))[0], ["id", "invoice_number", "status", "due_date", "total_amount", "balance_due", "customer_code"]);

    const key = uuid();
    const body = { amount: "1035", method: "BANK", reference: "TRX" };
    const paid = await api.post<Payment>(`/invoices/${ctx.invoice.id}/payments`, body, key);
    const replayed = await api.post<Payment>(`/invoices/${ctx.invoice.id}/payments`, body, key);
    expect([paid.invoice_status, paid.duplicate, replayed.duplicate]).toEqual(["PAID", false, true]);
    const overpay = await api.post(`/invoices/${ctx.invoice.id}/payments`, { amount: "1", method: "BANK" }).catch((e: unknown) => e);
    expect((overpay as ApiError).status).toBe(409);
  });

  it("produces books the dashboard can show", async () => {
    const pnl = await api.get<ProfitAndLoss>("/finance/profit-and-loss");
    has(pnl, ["revenue", "total_revenue", "expenses", "total_expenses", "gross_margin_pct", "net_income"]);
    expect([pnl.total_revenue, pnl.total_expenses, pnl.net_income]).toEqual(["900.0000", "400.0000", "500.0000"]);

    const bs = await api.get<BalanceSheet>("/finance/balance-sheet");
    has(bs, ["assets", "total_assets", "liabilities", "total_liabilities", "equity", "total_equity", "balanced"]);
    expect(bs.balanced).toBe(true);
    has(bs.assets[0], ["code", "name", "amount"]);
    const asset = (code: string) => bs.assets.find((a) => a.code === code)?.amount;
    expect([asset("1000"), asset("1100"), asset("1300")]).toEqual(["1035.0000", "0.0000", "600.0000"]);

    const tb = await api.get<TrialBalance>("/finance/trial-balance");
    has(tb, ["accounts", "total_debit", "total_credit", "balanced"]);
    has(tb.accounts[0], ["code", "name", "type", "debit", "credit"]);
    expect(tb.balanced).toBe(true);

    const journal = await api.get<JournalSummary[]>("/finance/journal-entries");
    has(journal[0], ["id", "entry_number", "entry_date", "description", "status", "source_type", "total"]);
    expect(journal).toHaveLength(4);   // receipt, cost of goods sold, invoice, payment
    const entry = await api.get<JournalEntry>(`/finance/journal-entries/${journal[0].id}`);
    has(entry, ["entry_number", "description", "status", "lines"]);
    has(entry.lines[0], ["line_no", "account_code", "account_name", "debit", "credit", "partner_code", "memo"]);
  });

  it("explains validation problems in words", async () => {
    const error = await api.post("/products", { sku: "bad sku!", name: "x" }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).status).toBe(422);
    expect((error as ApiError).message).toMatch(/^sku: /);
  });
}, 60_000);
