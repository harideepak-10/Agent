import { useEffect, useState } from "react";
import { Navigate, NavLink, Route, Routes, useLocation } from "react-router-dom";
import { get } from "./api";
import { STAFF, useAuth } from "./auth";
import { APP_NAME, Logo } from "./brand";
import Icon from "./icons";
import { initials } from "./ui";
import Account from "./pages/Account";
import Catalog from "./pages/Catalog";
import Connections from "./pages/Connections";
import Dashboard from "./pages/Dashboard";
import Inspect from "./pages/Inspect";
import Login from "./pages/Login";
import Notifications from "./pages/Notifications";
import Properties from "./pages/Properties";
import PropertyDetail from "./pages/PropertyDetail";
import Reports from "./pages/Reports";
import Purchases from "./pages/Purchases";
import Users from "./pages/Users";
import Vendors from "./pages/Vendors";

function usePending() {
  const [n, setN] = useState(0);
  const loc = useLocation();
  const { can } = useAuth();
  const staff = can(...STAFF);
  useEffect(() => {
    if (!staff) return;
    Promise.all(["pending_approval", "quote_review", "approved"].map((s) => get(`/purchase-requests?status=${s}`)))
      .then((xs) => setN(new Set(xs.flat().map((p) => p.group_id || p.id)).size)).catch(() => {});
  }, [loc.pathname, staff]);
  return n;
}

/** Unread notifications, checked on every page change, every minute, and when the list is read. */
function useUnread() {
  const [n, setN] = useState(0);
  const loc = useLocation();
  useEffect(() => {
    const check = () => get("/notifications/unread").then((r) => setN(r.unread)).catch(() => {});
    check();
    const t = setInterval(check, 60000);
    const seen = () => setN(0);
    window.addEventListener("notifications-seen", seen);
    return () => { clearInterval(t); window.removeEventListener("notifications-seen", seen); };
  }, [loc.pathname]);
  return n;
}

function useOnline() {
  const [online, setOnline] = useState(navigator.onLine);
  useEffect(() => {
    const on = () => setOnline(true), off = () => setOnline(false);
    window.addEventListener("online", on); window.addEventListener("offline", off);
    return () => { window.removeEventListener("online", on); window.removeEventListener("offline", off); };
  }, []);
  return online;
}

function Shell({ children }) {
  const { user, logout, can } = useAuth();
  const pending = usePending();
  const unread = useUnread();
  const online = useOnline();
  const loc = useLocation();
  useEffect(() => { window.scrollTo(0, 0); }, [loc.pathname]);

  const groups = [
    ["", [["/", "home", "Home", true], ["/properties", "building", "Properties"],
      ...(can(...STAFF) ? [["/purchases", "cart", "Purchases", false, pending]] : [])]],
    ...(can(...STAFF) ? [["Setup", [["/vendors", "store", "Vendors"], ["/catalog", "book", "Catalog"],
      ...(can("admin") ? [["/users", "users", "Team"], ["/connections", "plug", "Connections"]] : [])]]] : []),
  ];
  const flat = groups.flatMap(([, items]) => items);   // the phone tab bar; the bell sits in the top bar there
  if (can(...STAFF)) groups[0][1].push(["/reports", "chart", "Reports"]);
  groups[0][1].push(["/notifications", "bell", "Notifications", false, unread]);
  const link = ([to, icon, label, end, badge]) => (
    <NavLink key={to} to={to} end={end}>
      <Icon name={icon} /><span>{label}</span>{badge ? <b className="badge">{badge}</b> : null}
    </NavLink>
  );

  return (
    <div className="shell">
      <aside className="side">
        <NavLink className="brand" to="/"><Logo /><span>{APP_NAME}</span></NavLink>
        <nav aria-label="Main">
          {groups.map(([title, items]) => (
            <div className="side-group" key={title || "main"}>{title && <small>{title}</small>}{items.map(link)}</div>
          ))}
        </nav>
        <div className="side-me">
          <NavLink to="/account" className="me-link">
            <i className="avatar">{initials(user.name)}</i>
            <span><b>{user.name}</b><small>{user.role}</small></span>
          </NavLink>
          <button className="icon-btn" onClick={logout} title="Sign out" aria-label="Sign out"><Icon name="logout" /></button>
        </div>
      </aside>

      <header className="mobile-top">
        <NavLink className="brand" to="/"><Logo /><span>{APP_NAME}</span></NavLink>
        <span className="mobile-top-r">
          <NavLink to="/notifications" className="icon-btn bell" aria-label={unread ? `Notifications, ${unread} new` : "Notifications"}>
            <Icon name="bell" />{unread ? <b className="badge">{unread > 9 ? "9+" : unread}</b> : null}
          </NavLink>
          <NavLink to="/account" className="avatar" aria-label="Your account">{initials(user.name)}</NavLink>
        </span>
      </header>

      <main className="view" key={loc.pathname}>
        {!online && <div className="offline" role="status"><Icon name="alert" size={16} />You're offline. You can still look around and fill in an inspection; saving and sending wait for a connection.</div>}
        {children}
      </main>

      <nav className="tabbar" aria-label="Main">{flat.slice(0, 5).map(link)}</nav>
    </div>
  );
}

function Guard({ roles, children }) {
  const { can } = useAuth();
  return roles && !can(...roles) ? <Navigate to="/" replace /> : children;
}

export default function App() {
  const { user, ready } = useAuth();
  if (!ready) return <div className="boot"><Logo /></div>;
  if (!user) return <Login />;
  return (
    <Shell>
      <Routes>
        <Route path="/" element={<Dashboard />} />
        <Route path="/properties" element={<Properties />} />
        <Route path="/properties/:id" element={<PropertyDetail />} />
        <Route path="/properties/:id/inspect" element={<Inspect />} />
        <Route path="/purchases" element={<Guard roles={STAFF}><Purchases /></Guard>} />
        <Route path="/reports" element={<Guard roles={STAFF}><Reports /></Guard>} />
        <Route path="/vendors" element={<Guard roles={STAFF}><Vendors /></Guard>} />
        <Route path="/catalog" element={<Guard roles={STAFF}><Catalog /></Guard>} />
        <Route path="/users" element={<Guard roles={["admin"]}><Users /></Guard>} />
        <Route path="/connections" element={<Guard roles={["admin"]}><Connections /></Guard>} />
        <Route path="/account" element={<Account />} />
        <Route path="/notifications" element={<Notifications />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Shell>
  );
}
