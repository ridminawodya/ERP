import { useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { useAction, useProducts, usePurchaseOrders, useSuppliers } from "../api/hooks";
import type { PurchaseOrder } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { PartyModal } from "../components/QuickForms";
import { useToast } from "../components/Toast";
import { ExportCsv } from "../components/Extras";
import { Card, Empty, ErrorBox, Field, Forbidden, Loading, Money, PageHeader, StatusBadge } from "../components/ui";
import { formatDate, formatMoney, toNumber } from "../lib/format";

const PO_STATUSES = ["DRAFT", "APPROVED", "PARTIALLY_RECEIVED", "RECEIVED", "CANCELLED"];

export function PurchasingList() {
  const { can } = useAuth();
  const [status, setStatus] = useState("");
  const [find, setFind] = useState("");
  const orders = usePurchaseOrders({ status });
  const shown = orders.data?.filter((o) => `${o.po_number} ${o.supplier_code} ${o.supplier_name}`.toLowerCase().includes(find.trim().toLowerCase()));
  if (!can("purchasing.order.read")) return <Forbidden />;
  return (
    <>
      <PageHeader
        title="Purchase orders"
        subtitle="Order from suppliers, then receive the goods into your warehouse"
        actions={can("purchasing.order.create") && <Link className="btn btn-primary" to="/purchasing/new">New purchase order</Link>}
      />
      <Card>
        <ExportCsv name="purchase-orders" />
        <input className="search" aria-label="Search orders" placeholder="Search number or supplier" value={find} onChange={(e) => setFind(e.target.value)} />{" "}
        <select aria-label="Filter by status" value={status} onChange={(e) => setStatus(e.target.value)} className="filter">
          <option value="">All statuses</option>
          {PO_STATUSES.map((s) => <option key={s} value={s}>{s.replaceAll("_", " ").toLowerCase()}</option>)}
        </select>
        {orders.isLoading && <Loading />}
        {orders.error ? <ErrorBox error={orders.error} /> : null}
        {shown && (shown.length === 0 ? <Empty>{find ? "No orders match your search." : "No purchase orders yet."}</Empty> : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Order</th><th>Supplier</th><th>Date</th><th>Status</th><th className="num">Total</th></tr></thead>
              <tbody>
                {shown.map((o) => (
                  <tr key={o.id}>
                    <td><Link to={`/purchasing/${o.id}`}><strong>{o.po_number}</strong></Link></td>
                    <td>{o.supplier_code} - {o.supplier_name}</td><td>{formatDate(o.order_date)}</td>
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

interface DraftLine { productId: string; qty: string; price: string }
const blankLine = (): DraftLine => ({ productId: "", qty: "1", price: "" });

export function PurchasingNew() {
  const { can } = useAuth();
  const navigate = useNavigate();
  const toast = useToast();
  const suppliers = useSuppliers();
  const products = useProducts();
  const [params] = useSearchParams();
  const [supplierId, setSupplierId] = useState("");
  const [expected, setExpected] = useState("");
  const [lines, setLines] = useState<DraftLine[]>([{ ...blankLine(), productId: params.get("product") ?? "" }]);
  const [dialog, setDialog] = useState(false);
  const create = useAction((body: object) => api.post<PurchaseOrder>("/purchase-orders", body));
  if (!can("purchasing.order.create")) return <Forbidden />;

  const update = (i: number, patch: Partial<DraftLine>) => setLines(lines.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));
  const costFor = (l: DraftLine) => l.price || products.data?.find((p) => p.id === l.productId)?.standard_cost || "0";
  const total = lines.reduce((sum, l) => sum + toNumber(l.qty) * toNumber(costFor(l)), 0);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate(
      {
        supplier_id: supplierId, expected_date: expected || undefined,
        lines: lines.map((l) => ({ product_id: l.productId, quantity: l.qty, unit_price: costFor(l) })),
      },
      { onSuccess: (o) => { toast.success(`Purchase order ${o.po_number} created`); navigate(`/purchasing/${o.id}`); } },
    );
  };

  return (
    <>
      <PageHeader title="New purchase order" subtitle="Unit prices default to each product's standard cost." />
      <form onSubmit={submit}>
        <Card>
          <div className="form-row">
            <Field label="Supplier">
              <div className="inline">
                <select value={supplierId} onChange={(e) => setSupplierId(e.target.value)} required>
                  <option value="">Choose a supplier</option>
                  {suppliers.data?.map((s) => <option key={s.id} value={s.id}>{s.code} - {s.name}</option>)}
                </select>
                <button type="button" className="btn" onClick={() => setDialog(true)}>New</button>
              </div>
            </Field>
            <Field label="Expected delivery (optional)"><input type="date" value={expected} onChange={(e) => setExpected(e.target.value)} /></Field>
          </div>
        </Card>
        <Card title="Lines">
          <div className="table-wrap">
            <table className="lines">
              <thead><tr><th>Product</th><th className="num">Quantity</th><th className="num">Unit price</th><th /></tr></thead>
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
                      </td>
                      <td className="num"><input aria-label={`Quantity for line ${i + 1}`} type="number" min="0.0001" step="any" value={l.qty} onChange={(e) => update(i, { qty: e.target.value })} required /></td>
                      <td className="num"><input aria-label={`Unit price for line ${i + 1}`} type="number" min="0" step="0.01" value={l.price} placeholder={product ? formatMoney(product.standard_cost) : "0.00"} onChange={(e) => update(i, { price: e.target.value })} /></td>
                      <td>{lines.length > 1 && <button type="button" className="icon-btn" aria-label={`Remove line ${i + 1}`} onClick={() => setLines(lines.filter((_, idx) => idx !== i))}>×</button>}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <button type="button" className="btn" onClick={() => setLines([...lines, blankLine()])}>Add line</button>
          <div className="totals"><div className="grand"><span>Total</span><Money value={total} strong /></div></div>
        </Card>
        {create.error ? <ErrorBox error={create.error} /> : null}
        <div className="form-actions">
          <Link className="btn" to="/purchasing">Cancel</Link>
          <button className="btn btn-primary" disabled={create.isPending}>{create.isPending ? "Creating..." : "Create purchase order"}</button>
        </div>
      </form>
      {dialog && <PartyModal kind="supplier" onClose={() => setDialog(false)} onCreated={(s) => setSupplierId(s.id)} />}
    </>
  );
}
