import { useRef, useState, type FormEvent } from "react";
import { api } from "../api/client";
import { useAction } from "../api/hooks";
import type { Party, Warehouse } from "../api/types";
import { uuid } from "../lib/format";
import { Field, FormActions, Modal } from "./ui";
import { useToast } from "./Toast";

/** Small "create it right here" dialogs, so a brand-new company can get going without leaving the page. */
export function WarehouseModal({ onClose, onCreated }: { onClose: () => void; onCreated?: (w: Warehouse) => void }) {
  const toast = useToast();
  const [code, setCode] = useState("MAIN");
  const [name, setName] = useState("Main warehouse");
  const create = useAction((v: { code: string; name: string }) => api.post<Warehouse>("/warehouses", v));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate({ code, name }, {
      onSuccess: (w) => { toast.success(`Warehouse ${w.code} created`); onCreated?.(w); onClose(); },
    });
  };
  return (
    <Modal title="New warehouse" onClose={onClose}>
      <form onSubmit={submit} className="form">
        <Field label="Code"><input value={code} onChange={(e) => setCode(e.target.value)} required maxLength={20} /></Field>
        <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} required /></Field>
        <FormActions error={create.error} pending={create.isPending} submitLabel="Create warehouse" onCancel={onClose} />
      </form>
    </Modal>
  );
}

export function PartyModal({ kind, onClose, onCreated }: { kind: "customer" | "supplier"; onClose: () => void; onCreated?: (p: Party) => void }) {
  const toast = useToast();
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [terms, setTerms] = useState("30");
  const path = kind === "customer" ? "/customers" : "/suppliers";
  const create = useAction((v: object) => api.post<Party>(path, v));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate(
      { code, name, email: email || undefined, payment_terms_days: Number(terms) },
      { onSuccess: (p) => { toast.success(`${kind === "customer" ? "Customer" : "Supplier"} ${p.code} created`); onCreated?.(p); onClose(); } },
    );
  };
  const label = kind === "customer" ? "customer" : "supplier";
  return (
    <Modal title={`New ${label}`} onClose={onClose}>
      <form onSubmit={submit} className="form">
        <Field label="Code" hint="Short unique code, e.g. ACME"><input value={code} onChange={(e) => setCode(e.target.value)} required maxLength={20} /></Field>
        <Field label="Name"><input value={name} onChange={(e) => setName(e.target.value)} required /></Field>
        <Field label="Email (optional)"><input type="email" value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
        <Field label="Payment terms (days)"><input type="number" min={0} max={365} value={terms} onChange={(e) => setTerms(e.target.value)} required /></Field>
        <FormActions error={create.error} pending={create.isPending} submitLabel={`Create ${label}`} onCancel={onClose} />
      </form>
    </Modal>
  );
}

/** One Idempotency-Key per dialog: pressing Submit twice (or retrying after a timeout) can never double-post. */
export function useIdempotencyKey() {
  const ref = useRef(uuid());
  return { current: () => ref.current, renew: () => { ref.current = uuid(); } };
}
