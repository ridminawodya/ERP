import { useEffect, useState, type MouseEvent } from "react";
import { useNavigate } from "react-router-dom";
import { useProducts, usePurchaseOrders, useSalesOrders } from "../api/hooks";
import { useAuth } from "../auth/AuthContext";

export function ThemeToggle() {
  const [dark, setDark] = useState(() => {
    try { return localStorage.getItem("erp.theme") === "dark"; } catch { return false; }
  });
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    try { localStorage.setItem("erp.theme", dark ? "dark" : "light"); } catch { /* private mode */ }
  }, [dark]);
  return <button className="btn" onClick={() => setDark(!dark)}>{dark ? "Light mode" : "Dark mode"}</button>;
}

export function QuickSearch() {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setOpen((o) => !o); }
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  return (
    <>
      <button className="btn search-btn" onClick={() => setOpen(true)}>Search <kbd>Ctrl K</kbd></button>
      {open && <Palette close={() => setOpen(false)} />}
    </>
  );
}

function Palette({ close }: { close: () => void }) {
  const { can } = useAuth();
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const products = useProducts(undefined, can("inventory.product.read"));
  const sales = useSalesOrders(undefined, can("sales.order.read"));
  const purchases = usePurchaseOrders(undefined, can("purchasing.order.read"));
  const page = (label: string, to: string, permission?: string) => (!permission || can(permission) ? [{ label, to }] : []);
  const items = [
    ...page("Dashboard", "/"),
    ...page("Inventory", "/inventory", "inventory.product.read"),
    ...page("Sales orders", "/sales", "sales.order.read"),
    ...page("New sales order", "/sales/new", "sales.order.create"),
    ...page("Purchase orders", "/purchasing", "purchasing.order.read"),
    ...page("New purchase order", "/purchasing/new", "purchasing.order.create"),
    ...page("Finance", "/finance", "finance.journal.read"),
    ...(sales.data ?? []).map((o) => ({ label: `${o.so_number} · ${o.customer_name}`, to: `/sales/${o.id}` })),
    ...(purchases.data ?? []).map((o) => ({ label: `${o.po_number} · ${o.supplier_name}`, to: `/purchasing/${o.id}` })),
    ...(products.data ?? []).map((p) => ({ label: `${p.sku} · ${p.name}`, to: "/inventory" })),
  ].filter((i) => i.label.toLowerCase().includes(q.trim().toLowerCase())).slice(0, 8);
  const go = (to: string) => { close(); navigate(to); };

  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && close()}>
      <div className="modal" role="dialog" aria-modal="true" aria-label="Quick search">
        <input autoFocus aria-label="Search pages, orders and products" placeholder="Search pages, orders and products" value={q}
          onChange={(e) => { setQ(e.target.value); setActive(0); }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") { e.preventDefault(); setActive(Math.min(active + 1, items.length - 1)); }
            if (e.key === "ArrowUp") { e.preventDefault(); setActive(Math.max(active - 1, 0)); }
            if (e.key === "Enter" && items[active]) go(items[active].to);
          }} />
        <ul className="results">
          {items.map((i, n) => (
            <li key={i.label}><button className={n === active ? "active" : ""} onMouseEnter={() => setActive(n)} onClick={() => go(i.to)}>{i.label}</button></li>
          ))}
        </ul>
        {items.length === 0 && <p className="muted">Nothing matches “{q}”.</p>}
      </div>
    </div>
  );
}

/** Downloads the table in the same card, exactly as shown (filters included). */
export function ExportCsv({ name }: { name: string }) {
  const save = (e: MouseEvent<HTMLButtonElement>) => {
    const rows = e.currentTarget.closest(".card")?.querySelectorAll("table tr");
    if (!rows?.length) return;
    const cell = (text: string) => {
      // stop spreadsheet apps from running user text as a formula
      const safe = /^[=+@]|^-(?![\d.])/.test(text) ? `'${text}` : text;
      return `"${safe.replaceAll('"', '""')}"`;
    };
    const csv = [...rows].map((r) => [...r.querySelectorAll("th,td")].filter((c) => !c.querySelector("button")).map((c) => cell(c.textContent ?? "")).join(",")).join("\r\n");
    const url = URL.createObjectURL(new Blob(["\ufeff" + csv], { type: "text/csv" }));
    Object.assign(document.createElement("a"), { href: url, download: `${name}.csv` }).click();
    URL.revokeObjectURL(url);
  };
  return <button type="button" className="btn btn-small export" onClick={save}>Export CSV</button>;
}
