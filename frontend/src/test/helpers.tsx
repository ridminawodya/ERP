import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";
import { App } from "../App";
import { AuthContext, type AuthState } from "../auth/AuthContext";
import { ToastProvider } from "../components/Toast";

export interface MockRequest { method: string; path: string; query: URLSearchParams; headers: Headers; body: any }
class MockResponse { constructor(public status: number, public body: unknown) {} }
export const respond = (status: number, body: unknown) => new MockResponse(status, body);
type Handler = unknown | ((req: MockRequest) => unknown);

/** Replace fetch with an in-memory API. Keys look like "GET /products". Returns every request made. */
export function mockApi(routes: Record<string, Handler>) {
  const calls: MockRequest[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const req: MockRequest = {
      method: (init?.method ?? "GET").toUpperCase(),
      path: url.pathname.replace(/^\/api/, ""),
      query: url.searchParams,
      headers: new Headers(init?.headers),
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    };
    calls.push(req);
    const handler = routes[`${req.method} ${req.path}`];
    const out = handler === undefined ? respond(404, { detail: `unmocked ${req.method} ${req.path}` })
      : typeof handler === "function" ? (handler as (r: MockRequest) => unknown)(req) : handler;
    const res = out instanceof MockResponse ? out : new MockResponse(200, out);
    return new Response(JSON.stringify(res.body), { status: res.status, headers: { "content-type": "application/json" } });
  }));
  return calls;
}

export const ALL_PERMISSIONS = [
  "inventory.product.read", "inventory.product.write", "inventory.stock.adjust",
  "purchasing.order.read", "purchasing.order.create", "purchasing.order.approve", "purchasing.receipt.create",
  "sales.order.read", "sales.order.create", "sales.order.confirm", "sales.shipment.create", "sales.invoice.issue", "sales.payment.record",
  "finance.journal.read", "finance.account.read",
];

export function renderAs(path: string, permissions: string[], routes: Record<string, Handler> = {}) {
  const calls = mockApi({
    "GET /stock/levels": [], "GET /invoices": [], "GET /sales-orders": [], "GET /purchase-orders": [], ...routes,
  });
  const auth: AuthState = {
    status: "authenticated", tenant: "acme", notice: null, login: vi.fn(), logout: vi.fn(),
    user: { id: "u1", tenant_id: "t1", email: "tester@example.com", full_name: "Tess Tester", permissions },
    can: (p) => permissions.includes(p),
  };
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <AuthContext.Provider value={auth}>
        <ToastProvider>
          <MemoryRouter initialEntries={[path]}><App /></MemoryRouter>
        </ToastProvider>
      </AuthContext.Provider>
    </QueryClientProvider>,
  );
  return { calls, auth, ...view };
}

export const salesOrder = (status: string, over: Record<string, unknown> = {}, line: Record<string, unknown> = {}) => ({
  id: "so-1", so_number: "SO-2026-00001", status, order_date: "2026-12-19", currency: "USD",
  subtotal: "900.0000", tax_total: "135.0000", total_amount: "1035.0000",
  customer_id: "c1", customer_code: "BIGCO", customer_name: "Big Customer", warehouse_code: "MAIN",
  lines: [{
    id: "l1", line_no: 1, sku: "WIDGET-1", product_name: "Widget", quantity: "40.0000", unit_price: "25.0000",
    discount_pct: "10.00", tax_rate: "15.00", shipped_qty: "0.0000", invoiced_qty: "0.0000",
    to_ship: "40.0000", to_invoice: "0.0000", ...line,
  }],
  shipments: [], invoices: [], ...over,
});
