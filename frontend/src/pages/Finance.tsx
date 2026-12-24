import { useState } from "react";
import { useBalanceSheet, useJournal, useJournalEntry, useProfitAndLoss, useTrialBalance } from "../api/hooks";
import type { StatementRow } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ExportCsv } from "../components/Extras";
import { Card, Empty, ErrorBox, Forbidden, Loading, Modal, Money, PageHeader, StatusBadge, Tabs } from "../components/ui";
import { formatDate } from "../lib/format";

type Tab = "statements" | "trial" | "journal";

function StatementTable({ rows, totalLabel, total }: { rows: StatementRow[]; totalLabel: string; total: string }) {
  return (
    <table className="statement">
      <tbody>
        {rows.map((r) => <tr key={r.code + r.name}><td className="muted">{r.code}</td><td>{r.name}</td><td className="num"><Money value={r.amount} /></td></tr>)}
        <tr className="total-row"><td /><td>{totalLabel}</td><td className="num"><Money value={total} strong /></td></tr>
      </tbody>
    </table>
  );
}

export function Finance() {
  const { can } = useAuth();
  const [tab, setTab] = useState<Tab>("statements");
  if (!can("finance.journal.read")) return <Forbidden />;
  return (
    <>
      <PageHeader title="Finance" subtitle="Financial statements computed live from the double-entry ledger" />
      <Tabs<Tab> value={tab} onChange={setTab} tabs={[{ id: "statements", label: "Statements" }, { id: "trial", label: "Trial balance" }, { id: "journal", label: "Journal" }]} />
      {tab === "statements" && <Statements />}
      {tab === "trial" && <Trial />}
      {tab === "journal" && <Journal />}
    </>
  );
}

function Statements() {
  const pnl = useProfitAndLoss();
  const bs = useBalanceSheet();
  if (pnl.isLoading || bs.isLoading) return <Loading />;
  if (pnl.error || bs.error) return <ErrorBox error={pnl.error ?? bs.error} />;
  if (!pnl.data || !bs.data) return null;
  return (
    <div className="grid-2">
      <Card title="Profit & loss">
        <h3>Revenue</h3>
        <StatementTable rows={pnl.data.revenue} totalLabel="Total revenue" total={pnl.data.total_revenue} />
        <h3>Expenses</h3>
        <StatementTable rows={pnl.data.expenses} totalLabel="Total expenses" total={pnl.data.total_expenses} />
        <table className="statement"><tbody><tr className="total-row"><td /><td>Net income</td><td className="num"><Money value={pnl.data.net_income} strong /></td></tr></tbody></table>
        {pnl.data.gross_margin_pct && <p className="muted small">Margin: {pnl.data.gross_margin_pct}%</p>}
      </Card>
      <Card title="Balance sheet" actions={<span className={bs.data.balanced ? "badge badge-green" : "badge badge-red"}>{bs.data.balanced ? "Balanced" : "Out of balance"}</span>}>
        <h3>Assets</h3>
        <StatementTable rows={bs.data.assets} totalLabel="Total assets" total={bs.data.total_assets} />
        <h3>Liabilities</h3>
        <StatementTable rows={bs.data.liabilities} totalLabel="Total liabilities" total={bs.data.total_liabilities} />
        <h3>Equity</h3>
        <StatementTable rows={bs.data.equity} totalLabel="Total equity" total={bs.data.total_equity} />
      </Card>
    </div>
  );
}

function Trial() {
  const tb = useTrialBalance();
  return (
    <Card actions={tb.data && <span className={tb.data.balanced ? "badge badge-green" : "badge badge-red"}>{tb.data.balanced ? "Debits equal credits" : "Out of balance"}</span>}>
      <ExportCsv name="trial-balance" />
      {tb.isLoading && <Loading />}
      {tb.error ? <ErrorBox error={tb.error} /> : null}
      {tb.data && (
        <div className="table-wrap">
          <table>
            <thead><tr><th>Code</th><th>Account</th><th>Type</th><th className="num">Debit</th><th className="num">Credit</th></tr></thead>
            <tbody>
              {tb.data.accounts.map((a) => <tr key={a.code}><td>{a.code}</td><td>{a.name}</td><td className="muted">{a.type.toLowerCase()}</td><td className="num"><Money value={a.debit} /></td><td className="num"><Money value={a.credit} /></td></tr>)}
              <tr className="total-row"><td /><td>Total</td><td /><td className="num"><Money value={tb.data.total_debit} strong /></td><td className="num"><Money value={tb.data.total_credit} strong /></td></tr>
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function Journal() {
  const journal = useJournal();
  const [open, setOpen] = useState<string | null>(null);
  return (
    <Card>
      {journal.isLoading && <Loading />}
      {journal.error ? <ErrorBox error={journal.error} /> : null}
      {journal.data && (journal.data.length === 0 ? <Empty>No journal entries yet. They appear automatically when goods are received, shipped, invoiced and paid.</Empty> : (
        <div className="table-wrap">
          <table>
            <thead><tr><th>Entry</th><th>Date</th><th>Description</th><th>Source</th><th>Status</th><th className="num">Amount</th></tr></thead>
            <tbody>
              {journal.data.map((j) => (
                <tr key={j.id}>
                  <td><button className="link" onClick={() => setOpen(j.id)}>{j.entry_number}</button></td>
                  <td>{formatDate(j.entry_date)}</td><td>{j.description}</td><td className="muted">{j.source_type}</td>
                  <td><StatusBadge status={j.status} /></td><td className="num"><Money value={j.total} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
      {open && <EntryModal id={open} onClose={() => setOpen(null)} />}
    </Card>
  );
}

function EntryModal({ id, onClose }: { id: string; onClose: () => void }) {
  const entry = useJournalEntry(id);
  return (
    <Modal title={entry.data?.entry_number ?? "Journal entry"} onClose={onClose} wide>
      {entry.isLoading && <Loading />}
      {entry.error ? <ErrorBox error={entry.error} /> : null}
      {entry.data && (
        <>
          <p className="muted">{entry.data.description}</p>
          <table>
            <thead><tr><th>Account</th><th>Memo</th><th className="num">Debit</th><th className="num">Credit</th></tr></thead>
            <tbody>
              {entry.data.lines.map((l) => (
                <tr key={l.line_no}>
                  <td>{l.account_code} {l.account_name}{l.partner_code ? <span className="muted"> ({l.partner_code})</span> : null}</td>
                  <td className="muted">{l.memo}</td>
                  <td className="num">{Number(l.debit) > 0 ? <Money value={l.debit} /> : ""}</td>
                  <td className="num">{Number(l.credit) > 0 ? <Money value={l.credit} /> : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted small">Posted entries are locked: the database refuses edits and deletions. Corrections are made with a reversing entry.</p>
        </>
      )}
    </Modal>
  );
}
