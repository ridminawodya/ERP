import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api/client";
import { useAction, useInvoice } from "../api/hooks";
import type { Payment } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useIdempotencyKey } from "../components/QuickForms";
import { useToast } from "../components/Toast";
import { Card, Empty, ErrorBox, Field, FormActions, Loading, Modal, Money, PageHeader, StatusBadge } from "../components/ui";
import { formatDate, formatQty, toNumber } from "../lib/format";

export function InvoiceDetail() {
  const { id = "" } = useParams();
  const { can } = useAuth();
  const invoice = useInvoice(id);
  const [paying, setPaying] = useState(false);

  if (invoice.isLoading) return <Loading />;
  if (invoice.error) return <ErrorBox error={invoice.error} />;
  const inv = invoice.data;
  if (!inv) return null;
  const canPay = can("sales.payment.record") && toNumber(inv.balance_due) > 0 && ["ISSUED", "PARTIALLY_PAID"].includes(inv.status);

  return (
    <>
      <PageHeader
        title={inv.invoice_number}
        subtitle={<><StatusBadge status={inv.status} /> {inv.customer_code} - {inv.customer_name}. Issued {formatDate(inv.issue_date)}, due {formatDate(inv.due_date)}.</>}
        actions={<>
          <button className="btn" onClick={() => window.print()}>Print / save PDF</button>
          {can("sales.invoice.issue") && inv.status === "ISSUED" && toNumber(inv.amount_paid) === 0 && <VoidButton id={id} />}
          {canPay && <button className="btn btn-primary" onClick={() => setPaying(true)}>Record payment</button>}
        </>}
      />
      <div className="kpis">
        <div className="kpi"><span className="kpi-label">Total</span><span className="kpi-value"><Money value={inv.total_amount} /></span></div>
        <div className="kpi"><span className="kpi-label">Paid</span><span className="kpi-value"><Money value={inv.amount_paid} /></span></div>
        <div className={`kpi ${toNumber(inv.balance_due) > 0 ? "negative" : "positive"}`}><span className="kpi-label">Balance due</span><span className="kpi-value"><Money value={inv.balance_due} /></span></div>
      </div>

      <Card title="Lines">
        <div className="table-wrap">
          <table>
            <thead><tr><th>Description</th><th className="num">Qty</th><th className="num">Unit price</th><th className="num">Tax %</th><th className="num">Net amount</th></tr></thead>
            <tbody>
              {inv.lines.map((l) => (
                <tr key={l.line_no}><td>{l.description}</td><td className="num">{formatQty(l.quantity)}</td><td className="num"><Money value={l.unit_price} /></td><td className="num">{formatQty(l.tax_rate)}</td><td className="num"><Money value={l.line_total} /></td></tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="totals">
          <div><span>Subtotal</span><Money value={inv.subtotal} /></div>
          <div><span>Tax</span><Money value={inv.tax_total} /></div>
          <div className="grand"><span>Total</span><Money value={inv.total_amount} strong /></div>
        </div>
        {inv.so_number && <p className="muted small">Sales order: {inv.so_number}. {inv.journal_entry && <>Ledger entry {inv.journal_entry}.</>}</p>}
      </Card>

      <Card title="Payments">
        {inv.payments.length === 0 ? <Empty>No payments yet.</Empty> : (
          <table>
            <thead><tr><th>Received</th><th>Method</th><th>Reference</th><th className="num">Amount</th></tr></thead>
            <tbody>{inv.payments.map((p) => <tr key={p.id}><td>{formatDate(p.paid_at)}</td><td>{p.method}</td><td>{p.reference}</td><td className="num"><Money value={p.amount} /></td></tr>)}</tbody>
          </table>
        )}
      </Card>
      <p><Link to="/sales">Back to sales orders</Link></p>
      {paying && <PaymentDialog invoiceId={inv.id} balance={inv.balance_due} onClose={() => setPaying(false)} />}
    </>
  );
}

function PaymentDialog({ invoiceId, balance, onClose }: { invoiceId: string; balance: string; onClose: () => void }) {
  const toast = useToast();
  const key = useIdempotencyKey();
  const [amount, setAmount] = useState(String(toNumber(balance)));
  const [method, setMethod] = useState("BANK");
  const [reference, setReference] = useState("");
  const pay = useAction((body: object) => api.post<Payment>(`/invoices/${invoiceId}/payments`, body, key.current()));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    pay.mutate({ amount, method, reference: reference || undefined }, {
      onSuccess: (p) => { key.renew(); toast.success(p.invoice_status === "PAID" ? "Invoice paid in full" : "Payment recorded"); onClose(); },
    });
  };
  return (
    <Modal title="Record payment" onClose={onClose}>
      <form onSubmit={submit} className="form">
        <p className="muted small">Balance due: <Money value={balance} />. You can record part of it now and the rest later.</p>
        <Field label="Amount"><input type="number" min="0.01" max={toNumber(balance)} step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} required autoFocus /></Field>
        <Field label="Method">
          <select value={method} onChange={(e) => setMethod(e.target.value)}><option value="BANK">Bank transfer</option><option value="CASH">Cash</option><option value="CARD">Card</option></select>
        </Field>
        <Field label="Reference (optional)"><input value={reference} onChange={(e) => setReference(e.target.value)} placeholder="e.g. transfer reference" /></Field>
        <FormActions error={pay.error} pending={pay.isPending} submitLabel="Record payment" onCancel={onClose} />
      </form>
    </Modal>
  );
}

function VoidButton({ id }: { id: string }) {
  const [open, setOpen] = useState(false);
  const voiding = useAction(() => api.post(`/invoices/${id}/void`));
  return (
    <>
      <button className="btn btn-danger" onClick={() => setOpen(true)}>Void invoice</button>
      {open && (
        <Modal title="Void this invoice?" onClose={() => setOpen(false)}>
          <form className="form" onSubmit={(e) => { e.preventDefault(); voiding.mutate(undefined, { onSuccess: () => setOpen(false) }); }}>
            <p>Its ledger posting is reversed and the shipped goods can be invoiced again. This cannot be undone.</p>
            <FormActions error={voiding.error} pending={voiding.isPending} submitLabel="Void invoice" onCancel={() => setOpen(false)} />
          </form>
        </Modal>
      )}
    </>
  );
}
