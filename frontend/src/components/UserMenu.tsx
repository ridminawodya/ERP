import { useEffect, useRef, useState } from "react";
import { useAuth } from "../auth/AuthContext";
import { ThemeToggle } from "./Extras";
import { PasswordForm } from "./Password";

export function UserMenu() {
  const { user, logout } = useAuth();
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", esc); };
  }, [open]);
  const initials = (user?.full_name ?? "").split(" ").map((w) => w[0]).slice(0, 2).join("").toUpperCase();

  return (
    <div className="user-menu" ref={box}>
      <button className="user-trigger" aria-label="Account menu" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span className="avatar">{initials}</span>{user?.full_name} <span aria-hidden="true">▾</span>
      </button>
      {/* hidden, not removed, so the saved theme still applies on page load */}
      <div className="menu-list" hidden={!open}>
        <div className="menu-head"><strong>{user?.full_name}</strong><span className="muted">{user?.email}</span></div>
        <ThemeToggle />
        <button className="btn" onClick={() => { setOpen(false); setPassword(true); }}>Change password</button>
        <button className="btn" onClick={() => logout()}>Sign out</button>
      </div>
      {password && <PasswordForm onClose={() => setPassword(false)} />}
    </div>
  );
}
