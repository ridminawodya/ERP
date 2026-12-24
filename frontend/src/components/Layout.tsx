import { NavLink, Outlet, useLocation } from "react-router-dom";
import { QuickSearch } from "./Extras";
import { UserMenu } from "./UserMenu";
import { useAuth } from "../auth/AuthContext";

const NAV = [
  { to: "/", label: "Dashboard", permission: null, end: true },
  { to: "/inventory", label: "Inventory", permission: "inventory.product.read", end: false },
  { to: "/sales", label: "Sales", permission: "sales.order.read", end: false },
  { to: "/purchasing", label: "Purchasing", permission: "purchasing.order.read", end: false },
  { to: "/finance", label: "Finance", permission: "finance.journal.read", end: false },
  { to: "/team", label: "Team", permission: "audit.log.read", end: false },
];

export function Layout() {
  const { tenant, can } = useAuth();
  const { pathname } = useLocation();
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
          <QuickSearch />
          <UserMenu />
        </header>
        <main className="content">
          <div className="page" key={pathname}><Outlet /></div>
        </main>
      </div>
    </div>
  );
}
