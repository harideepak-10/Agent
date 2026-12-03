import { useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { get } from "./api";
import { STAFF, useAuth } from "./auth";
import { APP_NAME, Logo } from "./brand";
import Account from "./pages/Account";
import Catalog from "./pages/Catalog";
import Inspect from "./pages/Inspect";
import Login from "./pages/Login";
import Properties from "./pages/Properties";
import PropertyDetail from "./pages/PropertyDetail";
import Purchases from "./pages/Purchases";
import Users from "./pages/Users";
import Vendors from "./pages/Vendors";

function PendingBadge() {
  const [n, setN] = useState(0);
  const loc = useLocation();
  useEffect(() => {
    Promise.all(["pending_approval", "quote_review", "approved"].map((s) => get(`/purchase-requests?status=${s}`)))
      .then((xs) => setN(new Set(xs.flat().map((p) => p.group_id || p.id)).size)).catch(() => {});
  }, [loc.pathname]);
  return n ? <span className="nav-badge">{n}</span> : null;
}

function Shell({ children }) {
  const { user, logout, can } = useAuth();
  return (
    <>
      <header className="topbar">
        <NavLink className="brand" to="/"><Logo /><span>{APP_NAME}</span></NavLink>
        <nav className="nav" aria-label="Main">
          <NavLink to="/properties">Properties</NavLink>
          {can(...STAFF) && <NavLink to="/purchases">Purchases <PendingBadge /></NavLink>}
          {can(...STAFF) && <NavLink to="/vendors">Vendors</NavLink>}
          {can(...STAFF) && <NavLink to="/catalog">Catalog</NavLink>}
          {can("admin") && <NavLink to="/users">Team</NavLink>}
        </nav>
        <div className="user-menu">
          <NavLink to="/account">{user.name}</NavLink>
          <span className="role-tag">{user.role}</span>
          <button onClick={logout}>Sign out</button>
        </div>
      </header>
      <main className="view">{children}</main>
    </>
  );
}

function Guard({ roles, children }) {
  const { can } = useAuth();
  return roles && !can(...roles) ? <Navigate to="/properties" replace /> : children;
}

export default function App() {
  const { user, ready } = useAuth();
  if (!ready) return <div className="spinner">Loading…</div>;
  if (!user) return <Login />;
  return (
    <Shell>
      <Routes>
        <Route path="/" element={<Navigate to="/properties" replace />} />
        <Route path="/properties" element={<Properties />} />
        <Route path="/properties/:id" element={<PropertyDetail />} />
        <Route path="/properties/:id/inspect" element={<Inspect />} />
        <Route path="/purchases" element={<Guard roles={STAFF}><Purchases /></Guard>} />
        <Route path="/vendors" element={<Guard roles={STAFF}><Vendors /></Guard>} />
        <Route path="/catalog" element={<Guard roles={STAFF}><Catalog /></Guard>} />
        <Route path="/users" element={<Guard roles={["admin"]}><Users /></Guard>} />
        <Route path="/account" element={<Account />} />
        <Route path="*" element={<Navigate to="/properties" replace />} />
      </Routes>
    </Shell>
  );
}
