import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import { useAction } from "../api/hooks";
import { Field, FormActions, Modal } from "./ui";

/** Without a userId it changes your own password; with one, an admin resets that person's. */
export function PasswordButton({ userId }: { userId?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="btn btn-small" onClick={() => setOpen(true)}>{userId ? "Reset password" : "Change password"}</button>
      {open && <PasswordForm userId={userId} onClose={() => setOpen(false)} />}
    </>
  );
}

export function PasswordForm({ userId, onClose }: { userId?: string; onClose: () => void }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const save = useAction(() => userId
    ? api.post(`/users/${userId}/reset-password`, { password: next })
    : api.post("/auth/change-password", { current_password: current, new_password: next }));
  const submit = (e: FormEvent) => { e.preventDefault(); save.mutate(undefined, { onSuccess: onClose }); };
  return (
    <Modal title={userId ? "Reset password" : "Change password"} onClose={onClose}>
      <form className="form" onSubmit={submit}>
        {!userId && <Field label="Current password"><input type="password" required value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" /></Field>}
        <Field label="New password" hint="At least 10 characters."><input type="password" required minLength={10} value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" /></Field>
        <FormActions error={save.error} pending={save.isPending} submitLabel="Save password" onCancel={onClose} />
      </form>
    </Modal>
  );
}
