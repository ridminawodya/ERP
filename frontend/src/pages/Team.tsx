import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import { useAction } from "../api/hooks";
import { useAuth } from "../auth/AuthContext";
import { ExportCsv } from "../components/Extras";
import { PasswordButton } from "../components/Password";
import { Card, ErrorBox, Field, Forbidden, FormActions, Loading, Modal, PageHeader } from "../components/ui";
import { formatDate, statusLabel } from "../lib/format";

interface Member { id: string; email: string; full_name: string; is_active: boolean; role: string | null }
interface Activity { id: number; occurred_at: string; action: string; entity_type: string; user_name: string | null }
const ROLES = ["Admin", "Sales", "Warehouse", "Accountant"];

export function Team() {
  const { can, user } = useAuth();
  const manage = can("admin.user.manage");
  const audit = can("audit.log.read");
  const users = useQuery({ queryKey: ["/users"], queryFn: () => api.get<Member[]>("/users"), enabled: manage });
  const log = useQuery({ queryKey: ["/audit-log"], queryFn: () => api.get<Activity[]>("/audit-log"), enabled: audit });
  const update = useAction((v: { id: string; role?: string; is_active?: boolean }) => api.patch(`/users/${v.id}`, { role: v.role, is_active: v.is_active }));
  const [adding, setAdding] = useState(false);
  if (!manage && !audit) return <Forbidden />;

  return (
    <>
      <PageHeader title="Team" subtitle="Who can do what, and what has happened"
        actions={manage && <button className="btn btn-primary" onClick={() => setAdding(true)}>Add user</button>} />
      {update.error ? <ErrorBox error={update.error} /> : null}
      {manage && (
        <Card title="Users">
          {users.isLoading && <Loading />}
          {users.error ? <ErrorBox error={users.error} /> : null}
          <div className="table-wrap">
            <table>
              <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Access</th></tr></thead>
              <tbody>
                {users.data?.map((m) => (
                  <tr key={m.id}>
                    <td>{m.full_name}</td><td>{m.email}</td>
                    <td>
                      <select aria-label={`Role for ${m.full_name}`} value={m.role ?? ""} disabled={m.id === user?.id || update.isPending}
                        onChange={(e) => update.mutate({ id: m.id, role: e.target.value })}>
                        {!m.role && <option value="">No role</option>}
                        {ROLES.map((r) => <option key={r}>{r}</option>)}
                      </select>
                    </td>
                    <td>{m.id === user?.id ? "You" : (<>
                      <button className={m.is_active ? "btn btn-small btn-danger" : "btn btn-small"} disabled={update.isPending}
                        onClick={() => update.mutate({ id: m.id, is_active: !m.is_active })}>{m.is_active ? "Deactivate" : "Reactivate"}</button>{" "}<PasswordButton userId={m.id} /></>
                    )}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
      {audit && (
        <Card title="Recent activity">
          <ExportCsv name="activity" />
          {log.isLoading && <Loading />}
          {log.error ? <ErrorBox error={log.error} /> : null}
          <div className="table-wrap">
            <table>
              <thead><tr><th>When</th><th>Who</th><th>Action</th><th>Record</th></tr></thead>
              <tbody>{log.data?.map((a) => <tr key={a.id}><td>{formatDate(a.occurred_at)}</td><td>{a.user_name}</td><td>{statusLabel(a.action)}</td><td>{a.entity_type}</td></tr>)}</tbody>
            </table>
          </div>
        </Card>
      )}
      {adding && <AddUser onClose={() => setAdding(false)} />}
    </>
  );
}

function AddUser({ onClose }: { onClose: () => void }) {
  const [f, setF] = useState({ full_name: "", email: "", password: "", role: "Sales" });
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });
  const create = useAction((body: typeof f) => api.post("/users", body));
  const submit = (e: FormEvent) => { e.preventDefault(); create.mutate(f, { onSuccess: onClose }); };
  return (
    <Modal title="Add user" onClose={onClose}>
      <form onSubmit={submit} className="form">
        <Field label="Name"><input value={f.full_name} onChange={set("full_name")} required minLength={2} autoFocus /></Field>
        <Field label="Email"><input type="email" value={f.email} onChange={set("email")} required /></Field>
        <Field label="Temporary password" hint="At least 10 characters. Share it with them privately."><input type="password" value={f.password} onChange={set("password")} required minLength={10} autoComplete="new-password" /></Field>
        <Field label="Role"><select value={f.role} onChange={set("role")}>{ROLES.map((r) => <option key={r}>{r}</option>)}</select></Field>
        <FormActions error={create.error} pending={create.isPending} submitLabel="Add user" onCancel={onClose} />
      </form>
    </Modal>
  );
}
