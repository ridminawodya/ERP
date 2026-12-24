import { Link } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import {
  useBalanceSheet, useInvoices, useProfitAndLoss, usePurchaseOrders, useSalesOrders, useStockLevels,
} from "../api/hooks";
import type { StatementRow } from "../api/types";
import { Card, Empty, ErrorBox, Loading, Money, PageHeader, StatusBadge } from "../components/ui";
import { formatQty, toNumber } from "../lib/format";

const amountOf = (rows: StatementRow[] | undefined, code: string) => rows?.find((r) => r.code === code)?.amount ?? "0";

function Kpi({ label, value, tone = "" }: { label: string; value: string; tone?: string }) {
  return (
    <div className={`kpi ${tone}`}>
      <span className="kpi-label">{label}</span>
      <span className="kpi-value"><Money value={value} /></span>
    </div>
  );
}

function Bars({ rows }: { rows: { label: string; value: string; tone: string }[] }) {
  const max = Math.max(1, ...rows.map((r) => Math.abs(toNumber(r.value))));
  return (
    <div className="bars">
      {rows.map((r) => (
        <div key={r.label} className="bar-row">
          <span className="bar-label">{r.label}</span>
          <div className="bar-track"><div className={`bar-fill ${r.tone}`} style={{ width: `${(Math.abs(toNumber(r.value)) / max) * 100}%` }} /></div>
          <Money value={r.value} />
        </div>
      ))}
    </div>
  );
}

export function Dashboard() {
  const { can, user } = useAuth();
  const finance = can("finance.journal.read");
  const salesAccess = can("sales.order.read");
  const purchasingAccess = can("purchasing.order.read");
  const inventoryAccess = can("inventory.product.read");

  const pnl = useProfitAndLoss(finance);
  const bs = useBalanceSheet(finance);
  const stock = useStockLevels(inventoryAccess);
  const invoices = useInvoices(salesAccess);
  const salesOrders = useSalesOrders(undefined, salesAccess);
  const purchaseOrders = usePurchaseOrders(undefined, purchasingAccess);

  const today = new Date().toISOString().slice(0, 10);
  const unpaid = (invoices.data ?? []).filter((i) => toNumber(i.balance_due) > 0);
  const overdue = unpaid.filter((i) => i.due_date < today);
  const toShip = (salesOrders.data ?? []).filter((s) => ["CONFIRMED", "PARTIALLY_SHIPPED"].includes(s.status));
  const draftSales = (salesOrders.data ?? []).filter((s) => s.status === "DRAFT");
  const toReceive = (purchaseOrders.data ?? []).filter((p) => ["APPROVED", "PARTIALLY_RECEIVED"].includes(p.status));
  const draftPurchases = (purchaseOrders.data ?? []).filter((p) => p.status === "DRAFT");
  const lowStock = (stock.data ?? []).filter((l) => l.below_reorder);
  const nothingToDo = !unpaid.length && !toShip.length && !draftSales.length && !toReceive.length && !draftPurchases.length && !lowStock.length;

  return (
    <>
      <PageHeader title="Dashboard" subtitle={`Welcome back, ${user?.full_name ?? ""}`} />

      {inventoryAccess && salesAccess && purchasingAccess && stock.data && purchaseOrders.data && salesOrders.data
        && !(stock.data.length && purchaseOrders.data.length && salesOrders.data.length) && (
        <Card title="Getting started">
          <ul className="steps">
            {[
              { done: stock.data.length > 0, to: "/inventory", text: "Add a warehouse, a product and some stock" },
              { done: purchaseOrders.data.length > 0, to: "/purchasing/new", text: "Create your first purchase order" },
              { done: salesOrders.data.length > 0, to: "/sales/new", text: "Create your first sales order" },
            ].map((s) => <li key={s.to} className={s.done ? "done" : ""}><span aria-label={s.done ? "Done" : "To do"}>{s.done ? "✓" : "○"}</span> <Link to={s.to}>{s.text}</Link></li>)}
          </ul>
        </Card>
      )}

      {finance && (
        <>
          {(pnl.isLoading || bs.isLoading) && <Loading />}
          {(pnl.error || bs.error) ? <ErrorBox error={pnl.error ?? bs.error} /> : null}
          {pnl.data && bs.data && (
            <>
              <div className="kpis">
                <Kpi label="Revenue" value={pnl.data.total_revenue} />
                <Kpi label="Net income" value={pnl.data.net_income} tone={toNumber(pnl.data.net_income) < 0 ? "negative" : "positive"} />
                <Kpi label="Cash at bank" value={amountOf(bs.data.assets, "1000")} />
                <Kpi label="Receivables" value={amountOf(bs.data.assets, "1100")} />
                <Kpi label="Inventory value" value={amountOf(bs.data.assets, "1300")} />
                <Kpi label="Payables" value={amountOf(bs.data.liabilities, "2000")} />
              </div>
              <div className="grid-2">
                <Card title="Profit & loss">
                  <Bars rows={[
                    { label: "Revenue", value: pnl.data.total_revenue, tone: "green" },
                    { label: "Expenses", value: pnl.data.total_expenses, tone: "amber" },
                    { label: "Net income", value: pnl.data.net_income, tone: "blue" },
                  ]} />
                </Card>
                <Card title="Balance sheet" actions={<span className={bs.data.balanced ? "badge badge-green" : "badge badge-red"}>{bs.data.balanced ? "Balanced" : "Out of balance"}</span>}>
                  <Bars rows={[
                    { label: "Assets", value: bs.data.total_assets, tone: "blue" },
                    { label: "Liabilities", value: bs.data.total_liabilities, tone: "amber" },
                    { label: "Equity", value: bs.data.total_equity, tone: "green" },
                  ]} />
                  <p className="muted small">Assets = Liabilities + Equity, checked on every load.</p>
                </Card>
              </div>
            </>
          )}
        </>
      )}

      <Card title="Needs your attention">
        {nothingToDo ? <Empty>All caught up.</Empty> : (
          <ul className="todo">
            {draftSales.map((s) => <li key={s.id}><StatusBadge status="DRAFT" /> <Link to={`/sales/${s.id}`}>{s.so_number}</Link> for {s.customer_name} is waiting to be confirmed</li>)}
            {toShip.map((s) => <li key={s.id}><StatusBadge status={s.status} /> <Link to={`/sales/${s.id}`}>{s.so_number}</Link> for {s.customer_name} is ready to ship</li>)}
            {unpaid.map((i) => (
              <li key={i.id}>
                {i.due_date < today ? <span className="badge badge-red">Overdue</span> : <StatusBadge status={i.status} />}{" "}
                <Link to={`/invoices/${i.id}`}>{i.invoice_number}</Link> from {i.customer_code}: <Money value={i.balance_due} /> due {i.due_date}
              </li>
            ))}
            {draftPurchases.map((p) => <li key={p.id}><StatusBadge status="DRAFT" /> <Link to={`/purchasing/${p.id}`}>{p.po_number}</Link> to {p.supplier_name} needs approval</li>)}
            {toReceive.map((p) => <li key={p.id}><StatusBadge status={p.status} /> <Link to={`/purchasing/${p.id}`}>{p.po_number}</Link> from {p.supplier_name} is waiting for goods</li>)}
            {lowStock.map((l) => <li key={`${l.product_id}${l.warehouse_id}`}><span className="badge badge-red">Low stock</span> {l.sku} {l.name}: {formatQty(l.on_hand)} left in {l.warehouse_code}{can("purchasing.order.create") && <> <Link className="btn btn-small" to={`/purchasing/new?product=${l.product_id}`}>Reorder</Link></>}</li>)}
          </ul>
        )}
        {overdue.length > 0 && <p className="muted small">{overdue.length} overdue invoice{overdue.length > 1 ? "s" : ""}.</p>}
      </Card>
    </>
  );
}
