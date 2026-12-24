import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { useAction, useCustomers, useProducts, useSalesOrders, useWarehouses } from "../api/hooks";
import type { SalesOrder } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { PartyModal, WarehouseModal } from "../components/QuickForms";
import { useToast } from "../components/Toast";
import { ExportCsv } from "../components/Extras";
import { Card, Empty, ErrorBox, Field, Forbidden, Loading, Money, PageHeader, StatusBadge } from "../components/ui";
import { estimateLine, formatDate, formatMoney, formatQty } from "../lib/format";

const SO_STATUSES = ["DRAFT", "CONFIRMED", "PARTIALLY_SHIPPED", "SHIPPED", "INVOICED", "CANCELLED"];

export function SalesList() {
  const { can } = useAuth();
  const [status, setStatus] = useState("");
  const [find, setFind] = useState("");
  const orders = useSalesOrders({ status });
  const shown = orders.data?.filter((o) => `${o.so_number} ${o.customer_code} ${o.customer_name}`.toLowerCase().includes(find.trim().toLowerCase()));
  if (!can("sales.order.read")) return <Forbidden />;
  return (
    <>
      <PageHeader
        title="Sales orders"
        subtitle="From quote to cash: confirm, ship, invoice and collect payment"
        actions={can("sales.order.create") && <Link className="btn btn-primary" to="/sales/new">New sales order</Link>}
      />
      <Card>
        <ExportCsv name="sales-orders" />
        <input className="search" aria-label="Search orders" placeholder="Search number or customer" value={find} onChange={(e) => setFind(e.target.value)} />{" "}
        <select aria-label="Filter by status" value={status} onChange={(e) => setStatus(e.target.value)} className="filter">
          <option value="">All statuses</option>
          {SO_STATUSES.map((s) => <option key={s} value={s}>{s.replaceAll("_", " ").toLowerCase()}</option>)}
        </select>
        {orders.isLoading && <Loading />}
        {orders.error ? <ErrorBox error={orders.error} /> : null}
        {shown && (shown.length === 0 ? <Empty>{find ? "No orders match your search." : "No sales orders yet."}</Empty> : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Order</th><th>Customer</th><th>Date</th><th>Status</th><th className="num">Total</th></tr></thead>
              <tbody>
                {shown.map((o) => (
                  <tr key={o.id}>
                    <td><Link to={`/sales/${o.id}`}><strong>{o.so_number}</strong></Link></td>
                    <td>{o.customer_code} - {o.customer_name}</td><td>{formatDate(o.order_date)}</td>
                    <td><StatusBadge status={o.status} /></td><td className="num"><Money value={o.total_amount} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
      </Card>
    </>
  );
}

interface DraftLine { productId: string; qty: string; price: string; discount: string; tax: string }
const blankLine = (): DraftLine => ({ productId: "", qty: "1", price: "", discount: "", tax: "" });

export function SalesNew() {
  const { can } = useAuth();
  const navigate = useNavigate();
  const toast = useToast();
  const customers = useCustomers();
  const warehouses = useWarehouses();
  const products = useProducts();
  const [customerId, setCustomerId] = useState("");
  const [warehouseId, setWarehouseId] = useState("");
  const [lines, setLines] = useState<DraftLine[]>([blankLine()]);
  const [dialog, setDialog] = useState<null | "customer" | "warehouse">(null);

  const create = useAction((body: object) => api.post<SalesOrder>("/sales-orders", body));
  if (!can("sales.order.create")) return <Forbidden />;

  const update = (i: number, patch: Partial<DraftLine>) => setLines(lines.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));
  const priceFor = (l: DraftLine) => l.price || products.data?.find((p) => p.id === l.productId)?.sale_price || "0";
  const totals = lines.reduce((acc, l) => {
    const { net, tax } = estimateLine(l.qty, priceFor(l), l.discount || "0", l.tax || "0");
    return { net: acc.net + net, tax: acc.tax + tax };
  }, { net: 0, tax: 0 });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate(
      {
        customer_id: customerId, warehouse_id: warehouseId,
        lines: lines.map((l) => ({
          product_id: l.productId, quantity: l.qty, unit_price: l.price || undefined,
          discount_pct: l.discount || "0", tax_rate: l.tax || "0",
        })),
      },
      { onSuccess: (o) => { toast.success(`Order ${o.so_number} created`); navigate(`/sales/${o.id}`); } },
    );
  };

  return (
    <>
      <PageHeader title="New sales order" subtitle="Prices default to the product's sale price. Stock is reserved when you confirm the order." />
      <form onSubmit={submit}>
        <Card>
          <div className="form-row">
            <Field label="Customer">
              <div className="inline">
                <select value={customerId} onChange={(e) => setCustomerId(e.target.value)} required>
                  <option value="">Choose a customer</option>
                  {customers.data?.map((c) => <option key={c.id} value={c.id}>{c.code} - {c.name}</option>)}
                </select>
                <button type="button" className="btn" onClick={() => setDialog("customer")}>New</button>
              </div>
            </Field>
            <Field label="Ship from warehouse">
              <div className="inline">
                <select value={warehouseId} onChange={(e) => setWarehouseId(e.target.value)} required>
                  <option value="">Choose a warehouse</option>
                  {warehouses.data?.map((w) => <option key={w.id} value={w.id}>{w.code} - {w.name}</option>)}
                </select>
                <button type="button" className="btn" onClick={() => setDialog("warehouse")}>New</button>
              </div>
            </Field>
          </div>
        </Card>

        <Card title="Lines">
          <div className="table-wrap">
            <table className="lines">
              <thead><tr><th>Product</th><th className="num">Quantity</th><th className="num">Unit price</th><th className="num">Discount %</th><th className="num">Tax %</th><th /></tr></thead>
              <tbody>
                {lines.map((l, i) => {
                  const product = products.data?.find((p) => p.id === l.productId);
                  return (
                    <tr key={i}>
                      <td>
                        <select aria-label={`Product for line ${i + 1}`} value={l.productId} onChange={(e) => update(i, { productId: e.target.value })} required>
                          <option value="">Choose a product</option>
                          {products.data?.map((p) => <option key={p.id} value={p.id}>{p.sku} - {p.name}</option>)}
                        </select>
                        {product && <small className="muted">{formatQty(product.total_on_hand)} on hand</small>}
                      </td>
                      <td className="num"><input aria-label={`Quantity for line ${i + 1}`} type="number" min="0.0001" step="any" value={l.qty} onChange={(e) => update(i, { qty: e.target.value })} required /></td>
                      <td className="num"><input aria-label={`Unit price for line ${i + 1}`} type="number" min="0" step="0.01" value={l.price} placeholder={product ? formatMoney(product.sale_price) : "default"} onChange={(e) => update(i, { price: e.target.value })} /></td>
                      <td className="num"><input aria-label={`Discount for line ${i + 1}`} type="number" min="0" max="100" step="0.01" value={l.discount} placeholder="0" onChange={(e) => update(i, { discount: e.target.value })} /></td>
                      <td className="num"><input aria-label={`Tax for line ${i + 1}`} type="number" min="0" max="100" step="0.01" value={l.tax} placeholder="0" onChange={(e) => update(i, { tax: e.target.value })} /></td>
                      <td>{lines.length > 1 && <button type="button" className="icon-btn" aria-label={`Remove line ${i + 1}`} onClick={() => setLines(lines.filter((_, idx) => idx !== i))}>×</button>}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <button type="button" className="btn" onClick={() => setLines([...lines, blankLine()])}>Add line</button>
          <div className="totals">
            <div><span>Subtotal</span><Money value={totals.net} /></div>
            <div><span>Tax</span><Money value={totals.tax} /></div>
            <div className="grand"><span>Estimated total</span><Money value={totals.net + totals.tax} strong /></div>
          </div>
        </Card>

        {create.error ? <ErrorBox error={create.error} /> : null}
        <div className="form-actions">
          <Link className="btn" to="/sales">Cancel</Link>
          <button className="btn btn-primary" disabled={create.isPending}>{create.isPending ? "Creating..." : "Create order"}</button>
        </div>
      </form>
      {dialog === "customer" && <PartyModal kind="customer" onClose={() => setDialog(null)} onCreated={(c) => setCustomerId(c.id)} />}
      {dialog === "warehouse" && <WarehouseModal onClose={() => setDialog(null)} onCreated={(w) => setWarehouseId(w.id)} />}
    </>
  );
}
