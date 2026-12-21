import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";

const NAV = [
  { to: "/", label: "Dashboard", permission: null, end: true },
  { to: "/inventory", label: "Inventory", permission: "inventory.product.read", end: false },
  { to: "/sales", label: "Sales", permission: "sales.order.read", end: false },
  { to: "/purchasing", label: "Purchasing", permission: "purchasing.order.read", end: false },
  { to: "/finance", label: "Finance", permission: "finance.journal.read", end: false },
];

export function Layout() {
  const { user, tenant, can, logout } = useAuth();
  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">Mini ERP</div>
        <nav aria-label="Main">
          {NAV.filter((n) => n.permission === null || can(n.permission)).map((n) => (
            <NavLink key={n.to} to={n.to} end={n.end} className={({ isActive }) => (isActive ? "nav-link active" : "nav-link")}>
              {n.label}
            </NavLink>
          ))}
        </nav>
      </aside>
      <div className="main">
        <header className="topbar">
          <span className="muted">Company: <strong>{tenant}</strong></span>
          <span className="spacer" />
          <span>{user?.full_name}</span>
          <button className="btn" onClick={() => logout()}>Sign out</button>
        </header>
        <main className="content">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
