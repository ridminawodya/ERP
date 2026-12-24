import { useEffect, type ReactNode } from "react";
import { formatMoney, statusLabel } from "../lib/format";

const STATUS_TONE: Record<string, string> = {
  DRAFT: "gray",
  CONFIRMED: "blue", APPROVED: "blue", ISSUED: "blue",
  PARTIALLY_SHIPPED: "amber", PARTIALLY_RECEIVED: "amber", PARTIALLY_PAID: "amber", REVERSED: "amber",
  SHIPPED: "green", RECEIVED: "green", INVOICED: "green", PAID: "green", POSTED: "green",
  CANCELLED: "red", VOID: "red",
};

export function StatusBadge({ status }: { status: string }) {
  return <span className={`badge badge-${STATUS_TONE[status] ?? "gray"}`}>{statusLabel(status)}</span>;
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="page-header">
      <div>
        <h1>{title}</h1>
        {subtitle && <p className="muted">{subtitle}</p>}
      </div>
      {actions && <div className="actions">{actions}</div>}
    </div>
  );
}

export function Card({ title, children, actions, className = "" }: { title?: string; children: ReactNode; actions?: ReactNode; className?: string }) {
  return (
    <section className={`card ${className}`}>
      {(title || actions) && (
        <div className="card-head">
          {title && <h2>{title}</h2>}
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

export function Loading({ text = "Loading..." }: { text?: string }) {
  return <div className="skeleton" role="status"><span className="sr-only">{text}</span></div>;
}

export function ErrorBox({ error }: { error: unknown }) {
  const message = error instanceof Error ? error.message : "Something went wrong";
  return <p className="error" role="alert">{message}</p>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="empty">{children}</p>;
}

export function Forbidden() {
  return <p className="empty">Your role does not have access to this page.</p>;
}

export function Money({ value, strong = false }: { value: string | number; strong?: boolean }) {
  return <span className={`num ${strong ? "strong" : ""}`}>{formatMoney(value)}</span>;
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small className="muted">{hint}</small>}
    </label>
  );
}

export function Tabs<T extends string>({ tabs, value, onChange }: { tabs: { id: T; label: string }[]; value: T; onChange: (id: T) => void }) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map((t) => (
        <button key={t.id} role="tab" aria-selected={t.id === value} className={t.id === value ? "tab active" : "tab"} onClick={() => onChange(t.id)}>
          {t.label}
        </button>
      ))}
    </div>
  );
}

export function Modal({ title, onClose, children, wide = false }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={wide ? "modal modal-wide" : "modal"} role="dialog" aria-modal="true" aria-label={title}>
        <div className="modal-head">
          <h2>{title}</h2>
          <button className="icon-btn" aria-label="Close" onClick={onClose}>×</button>
        </div>
        {children}
      </div>
    </div>
  );
}

/** Shared bottom row of a form: error text, Cancel and the submit button. */
export function FormActions({ error, pending, submitLabel, onCancel }: { error?: unknown; pending: boolean; submitLabel: string; onCancel: () => void }) {
  return (
    <>
      {error ? <ErrorBox error={error} /> : null}
      <div className="form-actions">
        <button type="button" className="btn" onClick={onCancel}>Cancel</button>
        <button type="submit" className="btn btn-primary" disabled={pending}>{pending ? "Saving..." : submitLabel}</button>
      </div>
    </>
  );
}
