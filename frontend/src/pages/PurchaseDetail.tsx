import { useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api/client";
import { useAction, usePurchaseOrder, useWarehouses } from "../api/hooks";
import type { GoodsReceipt, PurchaseOrder } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useIdempotencyKey, WarehouseModal } from "../components/QuickForms";
import { useToast } from "../components/Toast";
import { Card, Empty, ErrorBox, Field, FormActions, Loading, Modal, Money, PageHeader, StatusBadge } from "../components/ui";
import { formatDate, formatQty, toNumber } from "../lib/format";

export function PurchaseDetail() {
  const { id = "" } = useParams();
  const { can } = useAuth();
  const toast = useToast();
  const order = usePurchaseOrder(id);
  const [receiving, setReceiving] = useState(false);

  const approve = useAction(() => api.post<PurchaseOrder>(`/purchase-orders/${id}/approve`));
  const cancel = useAction(() => api.post<PurchaseOrder>(`/purchase-orders/${id}/cancel`));

  if (order.isLoading) return <Loading />;
  if (order.error) return <ErrorBox error={order.error} />;
  const o = order.data;
  if (!o) return null;
  const failure = approve.error ?? cancel.error;

  return (
    <>
      <PageHeader
        title={o.po_number}
        subtitle={<><StatusBadge status={o.status} /> {o.supplier_code} - {o.supplier_name}, ordered {formatDate(o.order_date)}{o.expected_date ? `, expected ${formatDate(o.expected_date)}` : ""}</>}
        actions={
          <>
            {o.status === "DRAFT" && can("purchasing.order.approve") && (
              <button className="btn btn-primary" disabled={approve.isPending} onClick={() => approve.mutate(undefined, { onSuccess: () => toast.success("Purchase order approved") })}>Approve</button>
            )}
            {["APPROVED", "PARTIALLY_RECEIVED"].includes(o.status) && can("purchasing.receipt.create") && (
              <button className="btn btn-primary" onClick={() => setReceiving(true)}>Receive goods</button>
            )}
            {["DRAFT", "APPROVED"].includes(o.status) && can("purchasing.order.create") && (
              <button className="btn btn-danger" disabled={cancel.isPending} onClick={() => window.confirm("Cancel this purchase order?") && cancel.mutate(undefined, { onSuccess: () => toast.success("Purchase order cancelled") })}>Cancel order</button>
            )}
          </>
        }
      />
      {failure ? <ErrorBox error={failure} /> : null}
      <Card title="Lines">
        <div className="table-wrap">
          <table>
            <thead><tr><th>Product</th><th className="num">Ordered</th><th className="num">Received</th><th className="num">Outstanding</th><th className="num">Unit price</th><th className="num">Line total</th></tr></thead>
            <tbody>
              {o.lines.map((l) => (
                <tr key={l.id}>
                  <td><strong>{l.sku}</strong> {l.product_name}</td><td className="num">{formatQty(l.quantity)}</td><td className="num">{formatQty(l.received_qty)}</td>
                  <td className="num">{formatQty(l.outstanding)}</td><td className="num"><Money value={l.unit_price} /></td><td className="num"><Money value={l.line_total} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="totals"><div className="grand"><span>Total</span><Money value={o.total_amount} strong /></div></div>
      </Card>
      <Card title="Goods receipts">
        {o.receipts.length === 0 ? <Empty>Nothing received yet.</Empty> : (
          <ul className="plain">{o.receipts.map((r) => <li key={r.id}><strong>{r.receipt_number}</strong> <span className="muted">{formatDate(r.received_at)}</span></li>)}</ul>
        )}
      </Card>
      {receiving && <ReceiveDialog order={o} onClose={() => setReceiving(false)} />}
    </>
  );
}

function ReceiveDialog({ order, onClose }: { order: PurchaseOrder; onClose: () => void }) {
  const toast = useToast();
  const key = useIdempotencyKey();
  const warehouses = useWarehouses();
  const open = order.lines.filter((l) => toNumber(l.outstanding) > 0);
  const [warehouseId, setWarehouseId] = useState("");
  const [qty, setQty] = useState<Record<string, string>>(Object.fromEntries(open.map((l) => [l.id, String(toNumber(l.outstanding))])));
  const [newWarehouse, setNewWarehouse] = useState(false);
  const receive = useAction((body: object) => api.post<GoodsReceipt>(`/purchase-orders/${order.id}/receive`, body, key.current()));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const lines = open.filter((l) => toNumber(qty[l.id]) > 0).map((l) => ({ po_line_id: l.id, quantity: qty[l.id] }));
    receive.mutate({ warehouse_id: warehouseId, lines }, {
      onSuccess: (r) => {
        key.renew();
        toast.success(`${r.receipt_number} received. Posted ${r.journal_entry?.entry_number ?? "no entry"} (Inventory / Accounts Payable).`);
        onClose();
      },
    });
  };
  return (
    <Modal title="Receive goods" onClose={onClose}>
      <form onSubmit={submit} className="form">
        <p className="muted small">Receiving adds the stock to your warehouse and records what you owe the supplier, in one step.</p>
        <Field label="Into warehouse">
          <div className="inline">
            <select value={warehouseId} onChange={(e) => setWarehouseId(e.target.value)} required>
              <option value="">Choose a warehouse</option>
              {warehouses.data?.map((w) => <option key={w.id} value={w.id}>{w.code} - {w.name}</option>)}
            </select>
            <button type="button" className="btn" onClick={() => setNewWarehouse(true)}>New</button>
          </div>
        </Field>
        <table>
          <thead><tr><th>Product</th><th className="num">Outstanding</th><th className="num">Receive now</th></tr></thead>
          <tbody>
            {open.map((l) => (
              <tr key={l.id}>
                <td><strong>{l.sku}</strong></td><td className="num">{formatQty(l.outstanding)}</td>
                <td className="num"><input aria-label={`Receive quantity for ${l.sku}`} type="number" min="0" max={l.outstanding} step="any" value={qty[l.id]} onChange={(e) => setQty({ ...qty, [l.id]: e.target.value })} /></td>
              </tr>
            ))}
          </tbody>
        </table>
        <FormActions error={receive.error} pending={receive.isPending} submitLabel="Receive goods" onCancel={onClose} />
      </form>
      {newWarehouse && <WarehouseModal onClose={() => setNewWarehouse(false)} onCreated={(w) => setWarehouseId(w.id)} />}
    </Modal>
  );
}
