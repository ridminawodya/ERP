import { useState, type FormEvent } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { api } from "../api/client";
import { lastTenant, useAuth } from "../auth/AuthContext";
import { ErrorBox, Field } from "../components/ui";
import { slugify } from "../lib/format";

export function Login() {
  const { status, login, notice } = useAuth();
  const location = useLocation();
  const from = (location.state as { from?: { pathname: string } } | null)?.from?.pathname ?? "/";

  const [mode, setMode] = useState<"signin" | "register">("signin");
  const [tenant, setTenant] = useState(lastTenant());
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [companyName, setCompanyName] = useState("");
  const [fullName, setFullName] = useState("");
  const [slugEdited, setSlugEdited] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [pending, setPending] = useState(false);

  if (status === "authenticated") return <Navigate to={from} replace />;

  const run = async (action: () => Promise<void>) => {
    setError(null);
    setPending(true);
    try {
      await action();
    } catch (e) {
      setError(e);
    } finally {
      setPending(false);
    }
  };

  const signIn = (e: FormEvent) => {
    e.preventDefault();
    void run(() => login(tenant.trim().toLowerCase(), email.trim(), password));
  };

  const register = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const slug = tenant.trim().toLowerCase();
      await api.post("/auth/register-tenant", {
        company_name: companyName.trim(), slug, admin_email: email.trim(),
        admin_full_name: fullName.trim(), password,
      });
      await login(slug, email.trim(), password);
    });
  };

  return (
    <div className="login-page">
      <div className="login-card">
        <h1>Mini ERP</h1>
        <p className="muted">{mode === "signin" ? "Sign in to your company" : "Create a company and its first admin user"}</p>
        {notice && <p className="notice" role="status">{notice}</p>}

        {mode === "signin" ? (
          <form onSubmit={signIn} className="form">
            <Field label="Company" hint="The short name you chose at sign-up, e.g. acme">
              <input value={tenant} onChange={(e) => setTenant(e.target.value)} required autoFocus autoCapitalize="none" />
            </Field>
            <Field label="Email"><input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="username" /></Field>
            <Field label="Password"><input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required autoComplete="current-password" /></Field>
            {error ? <ErrorBox error={error} /> : null}
            <button className="btn btn-primary btn-block" disabled={pending}>{pending ? "Signing in..." : "Sign in"}</button>
            <p className="muted center">New here? <button type="button" className="link" onClick={() => { setMode("register"); setError(null); }}>Create a company</button></p>
          </form>
        ) : (
          <form onSubmit={register} className="form">
            <Field label="Company name">
              <input value={companyName} required autoFocus
                onChange={(e) => { setCompanyName(e.target.value); if (!slugEdited) setTenant(slugify(e.target.value)); }} />
            </Field>
            <Field label="Company short name" hint="Used to sign in. Lowercase letters, numbers and hyphens, 3 to 40 characters.">
              <input value={tenant} required pattern="[a-z0-9][a-z0-9\-]{1,38}[a-z0-9]" onChange={(e) => { setSlugEdited(true); setTenant(e.target.value); }} />
            </Field>
            <Field label="Your name"><input value={fullName} onChange={(e) => setFullName(e.target.value)} required /></Field>
            <Field label="Email"><input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="username" /></Field>
            <Field label="Password" hint="At least 10 characters"><input type="password" value={password} onChange={(e) => setPassword(e.target.value)} required minLength={10} autoComplete="new-password" /></Field>
            {error ? <ErrorBox error={error} /> : null}
            <button className="btn btn-primary btn-block" disabled={pending}>{pending ? "Creating..." : "Create company"}</button>
            <p className="muted center">Already have one? <button type="button" className="link" onClick={() => { setMode("signin"); setError(null); }}>Sign in</button></p>
          </form>
        )}
      </div>
    </div>
  );
}
