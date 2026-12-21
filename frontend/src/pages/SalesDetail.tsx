import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../api/client";
import { useAction, useSalesOrder } from "../api/hooks";
import type { Invoice, SalesOrder, Shipment } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useIdempotencyKey } from "../components/QuickForms";
import { useToast } from "../components/Toast";
import { Card, Empty, ErrorBox, FormActions, Loading, Modal, Money, PageHeader, StatusBadge } from "../components/ui";
import { formatDate, formatQty, toNumber } from "../lib/format";

export function SalesDetail() {
  const { id = "" } = useParams();
  const { can } = useAuth();
  const toast = useToast();
  const navigate = useNavigate();
  const order = useSalesOrder(id);
  const invoiceKey = useIdempotencyKey();
  const [shipping, setShipping] = useState(false);

  const confirm = useAction(() => api.post<SalesOrder>(`/sales-orders/${id}/confirm`));
  const cancel = useAction(() => api.post<SalesOrder>(`/sales-orders/${id}/cancel`));
  const invoice = useAction(() => api.post<Invoice>(`/sales-orders/${id}/invoice`, undefined, invoiceKey.current()));

  if (order.isLoading) return <Loading />;
  if (order.error) return <ErrorBox error={order.error} />;
  const o = order.data;
  if (!o) return null;

  const canShipMore = ["CONFIRMED", "PARTIALLY_SHIPPED"].includes(o.status);
  const hasUninvoiced = ["PARTIALLY_SHIPPED", "SHIPPED"].includes(o.status) && o.lines.some((l) => toNumber(l.to_invoice) > 0);
  const failure = confirm.error ?? cancel.error ?? invoice.error;

  return (
    <>
      <PageHeader
        title={o.so_number}
        subtitle={<><StatusBadge status={o.status} /> {o.customer_code} - {o.customer_name}, ships from {o.warehouse_code}, ordered {formatDate(o.order_date)}</>}
        actions={
          <>
            {o.status === "DRAFT" && can("sales.order.confirm") && (
              <button className="btn btn-primary" disabled={confirm.isPending}
                onClick={() => confirm.mutate(undefined, { onSuccess: () => toast.success("Order confirmed. Stock is now reserved.") })}>Confirm order</button>
            )}
            {canShipMore && can("sales.shipment.create") && <button className="btn btn-primary" onClick={() => setShipping(true)}>Ship goods</button>}
            {hasUninvoiced && can("sales.invoice.issue") && (
              <button className="btn btn-primary" disabled={invoice.isPending}
                onClick={() => invoice.mutate(undefined, { onSuccess: (inv) => { invoiceKey.renew(); toast.success(`Invoice ${inv.invoice_number} issued`); navigate(`/invoices/${inv.id}`); } })}>Create invoice</button>
            )}
            {["DRAFT", "CONFIRMED"].includes(o.status) && can("sales.order.confirm") && (
              <button className="btn btn-danger" disabled={cancel.isPending}
                onClick={() => window.confirm("Cancel this order? Reserved stock will be released.") && cancel.mutate(undefined, { onSuccess: () => toast.success("Order cancelled") })}>Cancel order</button>
            )}
          </>
        }
      />
      {failure ? <ErrorBox error={failure} /> : null}

      <Card title="Lines">
        <div className="table-wrap">
          <table>
            <thead><tr><th>Product</th><th className="num">Qty</th><th className="num">Unit price</th><th className="num">Disc %</th><th className="num">Tax %</th><th className="num">Shipped</th><th className="num">Invoiced</th></tr></thead>
            <tbody>
              {o.lines.map((l) => (
                <tr key={l.id}>
                  <td><strong>{l.sku}</strong> {l.product_name}</td><td className="num">{formatQty(l.quantity)}</td>
                  <td className="num"><Money value={l.unit_price} /></td><td className="num">{formatQty(l.discount_pct)}</td><td className="num">{formatQty(l.tax_rate)}</td>
                  <td className="num">{formatQty(l.shipped_qty)}</td><td className="num">{formatQty(l.invoiced_qty)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="totals">
          <div><span>Subtotal</span><Money value={o.subtotal} /></div>
          <div><span>Tax</span><Money value={o.tax_total} /></div>
          <div className="grand"><span>Total</span><Money value={o.total_amount} strong /></div>
        </div>
      </Card>

      <div className="grid-2">
        <Card title="Shipments">
          {o.shipments.length === 0 ? <Empty>Nothing shipped yet.</Empty> : (
            <ul className="plain">{o.shipments.map((s) => <li key={s.id}><strong>{s.shipment_number}</strong> <span className="muted">{formatDate(s.shipped_at)}</span></li>)}</ul>
          )}
        </Card>
        <Card title="Invoices">
          {o.invoices.length === 0 ? <Empty>No invoices yet.</Empty> : (
            <ul className="plain">
              {o.invoices.map((i) => (
                <li key={i.id}><Link to={`/invoices/${i.id}`}><strong>{i.invoice_number}</strong></Link> <StatusBadge status={i.status} /> <Money value={i.total_amount} /></li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      {shipping && <ShipDialog order={o} onClose={() => setShipping(false)} />}
    </>
  );
}

function ShipDialog({ order, onClose }: { order: SalesOrder; onClose: () => void }) {
  const toast = useToast();
  const key = useIdempotencyKey();
  const open = order.lines.filter((l) => toNumber(l.to_ship) > 0);
  const [qty, setQty] = useState<Record<string, string>>(Object.fromEntries(open.map((l) => [l.id, String(toNumber(l.to_ship))])));
  const ship = useAction((lines: { so_line_id: string; quantity: string }[]) => api.post<Shipment>(`/sales-orders/${order.id}/ship`, { lines }, key.current()));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const lines = open.filter((l) => toNumber(qty[l.id]) > 0).map((l) => ({ so_line_id: l.id, quantity: qty[l.id] }));
    ship.mutate(lines, {
      onSuccess: (s) => { key.renew(); toast.success(`${s.shipment_number} shipped. Cost of goods sold ${formatQty(s.cost_of_goods_sold)}.`); onClose(); },
    });
  };
  return (
    <Modal title="Ship goods" onClose={onClose}>
      <form onSubmit={submit} className="form">
        <p className="muted small">Choose how much of each line leaves the warehouse now. Shipping uses the stock reserved for this order and records its cost.</p>
        <table>
          <thead><tr><th>Product</th><th className="num">Left to ship</th><th className="num">Ship now</th></tr></thead>
          <tbody>
            {open.map((l) => (
              <tr key={l.id}>
                <td><strong>{l.sku}</strong></td><td className="num">{formatQty(l.to_ship)}</td>
                <td className="num"><input aria-label={`Ship quantity for ${l.sku}`} type="number" min="0" max={l.to_ship} step="any" value={qty[l.id]} onChange={(e) => setQty({ ...qty, [l.id]: e.target.value })} /></td>
              </tr>
            ))}
          </tbody>
        </table>
        <FormActions error={ship.error} pending={ship.isPending} submitLabel="Ship" onCancel={onClose} />
      </form>
    </Modal>
  );
}
