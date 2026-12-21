import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../App";
import { AuthProvider } from "../auth/AuthContext";
import { ToastProvider } from "../components/Toast";
import { ALL_PERMISSIONS, mockApi, renderAs, respond, salesOrder } from "../test/helpers";

afterEach(() => sessionStorage.clear());

const ME = { id: "u1", tenant_id: "t1", email: "a@b.com", full_name: "Tess Tester", permissions: ["finance.journal.read"] };
const FINANCE = {
  "GET /finance/profit-and-loss": { revenue: [], total_revenue: "900.0000", expenses: [], total_expenses: "400.0000", gross_margin_pct: "55.56", net_income: "500.0000" },
  "GET /finance/balance-sheet": {
    assets: [{ code: "1000", name: "Bank", amount: "1035.0000" }, { code: "1300", name: "Inventory", amount: "600.0000" }], total_assets: "1635.0000",
    liabilities: [{ code: "2000", name: "Accounts Payable", amount: "1000.0000" }], total_liabilities: "1135.0000",
    equity: [], total_equity: "500.0000", balanced: true,
  },
};

describe("signing in", () => {
  const renderRealAuth = () => render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={["/"]}><AuthProvider><ToastProvider><App /></ToastProvider></AuthProvider></MemoryRouter>
    </QueryClientProvider>,
  );

  it("sends visitors to the login page, signs in, and shows the dashboard", async () => {
    const calls = mockApi({
      "POST /auth/login": { access_token: "tok", token_type: "bearer", expires_in: 1800 },
      "GET /auth/me": ME, "GET /stock/levels": [], "GET /invoices": [], "GET /sales-orders": [], "GET /purchase-orders": [], ...FINANCE,
    });
    renderRealAuth();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/^Company/), "ACME");
    await user.type(screen.getByLabelText("Email"), "a@b.com");
    await user.type(screen.getByLabelText("Password"), "CorrectHorse-42");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("heading", { name: "Dashboard" })).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/auth/login")?.body).toEqual({ tenant: "acme", email: "a@b.com", password: "CorrectHorse-42" });
    expect(calls.find((c) => c.path === "/auth/me")?.headers.get("authorization")).toBe("Bearer tok");
    expect(JSON.parse(sessionStorage.getItem("erp.session")!)).toMatchObject({ token: "tok", tenant: "acme" });
  });

  it("shows the server's message when the password is wrong", async () => {
    mockApi({ "POST /auth/login": respond(401, { detail: "Invalid credentials" }) });
    renderRealAuth();
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText(/^Company/), "acme");
    await user.type(screen.getByLabelText("Email"), "a@b.com");
    await user.type(screen.getByLabelText("Password"), "nope-nope-nope");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid credentials");
  });
});

describe("dashboard", () => {
  it("shows the headline numbers and that the books balance", async () => {
    renderAs("/", ALL_PERMISSIONS, FINANCE);
    expect(await screen.findByText("Net income", { selector: ".kpi-label" })).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByText("500.00").length).toBeGreaterThan(0));
    expect(screen.getByText("Balanced")).toBeInTheDocument();
    expect(screen.getByText("Cash at bank").nextSibling).toHaveTextContent("1,035.00");
  });

  it("does not ask for finance data a sales-only user cannot see", async () => {
    const { calls } = renderAs("/", ["sales.order.read", "sales.order.create"]);
    await screen.findByRole("heading", { name: "Dashboard" });
    await waitFor(() => expect(calls.some((c) => c.path === "/sales-orders")).toBe(true));
    expect(calls.some((c) => c.path.startsWith("/finance/"))).toBe(false);
    const nav = within(screen.getByRole("navigation", { name: "Main" }));
    expect(nav.getByText("Sales")).toBeInTheDocument();
    expect(nav.queryByText("Finance")).not.toBeInTheDocument();
    expect(nav.queryByText("Inventory")).not.toBeInTheDocument();
  });

  it("lists work that needs attention, with links", async () => {
    renderAs("/", ALL_PERMISSIONS, {
      ...FINANCE,
      "GET /sales-orders": [{ id: "so-9", so_number: "SO-2026-00009", status: "CONFIRMED", order_date: "2026-12-01", total_amount: "10.0000", customer_code: "X", customer_name: "Xavier" }],
      "GET /stock/levels": [{ product_id: "p", sku: "BOLT", name: "Bolt", warehouse_id: "w", warehouse_code: "MAIN", on_hand: "3.0000", reserved: "0", available: "3", avg_cost: "1", stock_value: "3", below_reorder: true }],
    });
    expect(await screen.findByRole("link", { name: "SO-2026-00009" })).toHaveAttribute("href", "/sales/so-9");
    expect(await screen.findByText(/BOLT Bolt: 3 left in MAIN/)).toBeInTheDocument();
  });
});

describe("sales order screen", () => {
  const open = (status: string, permissions = ALL_PERMISSIONS, line = {}) =>
    renderAs("/sales/so-1", permissions, { "GET /sales-orders/so-1": salesOrder(status, {}, line) });

  it("offers Confirm and Cancel on a draft", async () => {
    open("DRAFT");
    expect(await screen.findByRole("button", { name: "Confirm order" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Cancel order" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Ship goods" })).not.toBeInTheDocument();
  });

  it("hides Confirm from users without permission", async () => {
    open("DRAFT", ["sales.order.read", "sales.order.create"]);
    await screen.findByRole("heading", { name: "SO-2026-00001" });
    expect(screen.queryByRole("button", { name: "Confirm order" })).not.toBeInTheDocument();
  });

  it("offers shipping once confirmed, and invoicing once goods have shipped", async () => {
    const { unmount } = open("CONFIRMED");
    expect(await screen.findByRole("button", { name: "Ship goods" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create invoice" })).not.toBeInTheDocument();
    unmount();
    open("SHIPPED", ALL_PERMISSIONS, { shipped_qty: "40.0000", to_ship: "0.0000", to_invoice: "40.0000" });
    expect(await screen.findByRole("button", { name: "Create invoice" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Ship goods" })).not.toBeInTheDocument();
  });

  it("ships only what was entered and sends an idempotency key", async () => {
    const { calls } = renderAs("/sales/so-1", ALL_PERMISSIONS, {
      "GET /sales-orders/so-1": salesOrder("CONFIRMED"),
      "POST /sales-orders/so-1/ship": { id: "sh1", shipment_number: "SH-2026-00001", so_number: "SO-2026-00001", so_status: "PARTIALLY_SHIPPED", cost_of_goods_sold: "200.0000", duplicate: false, journal_entry: null },
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Ship goods" }));
    const qty = within(screen.getByRole("dialog")).getByLabelText("Ship quantity for WIDGET-1");
    await user.clear(qty);
    await user.type(qty, "25");
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Ship" }));

    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path.endsWith("/ship"))).toBe(true));
    const ship = calls.find((c) => c.path.endsWith("/ship"))!;
    expect(ship.body).toEqual({ lines: [{ so_line_id: "l1", quantity: "25" }] });
    expect(ship.headers.get("idempotency-key")).toMatch(/^[0-9a-f-]{36}$/);
  });

  it("shows the server's explanation when confirming fails", async () => {
    renderAs("/sales/so-1", ALL_PERMISSIONS, {
      "GET /sales-orders/so-1": salesOrder("DRAFT"),
      "POST /sales-orders/so-1/confirm": respond(409, { detail: "Insufficient available stock for WIDGET-1: 60 available, 1000 needed" }),
    });
    await userEvent.setup().click(await screen.findByRole("button", { name: "Confirm order" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("60 available, 1000 needed");
  });
});
