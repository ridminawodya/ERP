import { Link, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useAuth } from "./auth/AuthContext";
import { Layout } from "./components/Layout";
import { Loading } from "./components/ui";
import { Dashboard } from "./pages/Dashboard";
import { Finance } from "./pages/Finance";
import { Inventory } from "./pages/Inventory";
import { InvoiceDetail } from "./pages/InvoiceDetail";
import { Login } from "./pages/Login";
import { PurchaseDetail } from "./pages/PurchaseDetail";
import { PurchasingList, PurchasingNew } from "./pages/Purchasing";
import { SalesList, SalesNew } from "./pages/Sales";
import { SalesDetail } from "./pages/SalesDetail";
import { Team } from "./pages/Team";

function RequireAuth({ children }: { children: React.ReactNode }) {
  const { status } = useAuth();
  const location = useLocation();
  if (status === "loading") return <div className="center-screen"><Loading /></div>;
  if (status === "anonymous") return <Navigate to="/login" replace state={{ from: location }} />;
  return <>{children}</>;
}

function NotFound() {
  return <p className="empty">That page does not exist. <Link to="/">Go to the dashboard</Link></p>;
}

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route element={<RequireAuth><Layout /></RequireAuth>}>
        <Route index element={<Dashboard />} />
        <Route path="inventory" element={<Inventory />} />
        <Route path="sales" element={<SalesList />} />
        <Route path="sales/new" element={<SalesNew />} />
        <Route path="sales/:id" element={<SalesDetail />} />
        <Route path="invoices/:id" element={<InvoiceDetail />} />
        <Route path="purchasing" element={<PurchasingList />} />
        <Route path="purchasing/new" element={<PurchasingNew />} />
        <Route path="purchasing/:id" element={<PurchaseDetail />} />
        <Route path="finance" element={<Finance />} />
        <Route path="team" element={<Team />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}
