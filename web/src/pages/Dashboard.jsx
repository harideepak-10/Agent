import { Link } from "react-router-dom";
import { get } from "../api";
import { STAFF, useAuth } from "../auth";
import Icon from "../icons";
import { ago, Cover, day, Loading, money, useLoad } from "../ui";

const greet = () => { const h = new Date().getHours(); return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening"; };
const SOON = 7 * 24 * 3600 * 1000;   // show re-inspections a week before they are due
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export default function Dashboard() {
  const { user, can } = useAuth();
  const staff = can(...STAFF);
  const { data, error, reload } = useLoad(async () => {
    const [props, prs] = await Promise.all([get("/properties?limit=200"), staff ? get("/purchase-requests") : []]);
    return { props, prs };
  }, [staff]);
  if (!data) return <Loading error={error} retry={reload} />;

  const { props, prs } = data;
  const byId = Object.fromEntries(props.map((p) => [p.id, p]));
  const count = (...stages) => props.filter((p) => stages.includes(p.stage)).length;
  const ready = count("ready"), moving = count("in_transit", "awaiting_install"), toInspect = count("awaiting_inspection");
  const pctReady = props.length ? Math.round((ready / props.length) * 100) : 0;

  // One row per decision: grouped requests count once.
  const seen = new Set();
  const tasks = [];
  for (const pr of prs) {
    const key = pr.group_id || pr.id;
    const p = byId[pr.property_id];
    if (seen.has(key) || !p) continue;
    let t = null;
    if (pr.status === "pending_approval") t = { icon: "check", tag: "Approval", title: "Approve the buying plan", amount: money(pr.estimate_total, pr.currency) };
    else if (pr.status === "quote_review") t = { icon: "store", tag: "Vendor replied", title: `Confirm ${pr.vendor_name}'s order`, amount: money(pr.quoted_total ?? pr.estimate_total, pr.currency) };
    else if (pr.status === "approved" && pr.buy_online) t = { icon: "cart", tag: "Buy online", title: "Order the online items", amount: money(pr.estimate_total, pr.currency) };
    // Approved but the email/WhatsApp didn't go out: same as the Purchases page's "Needs action".
    else if (pr.status === "approved") t = { icon: "store", tag: "Not sent", title: `Send the order to ${pr.vendor_name}`, amount: money(pr.estimate_total, pr.currency) };
    if (t) { seen.add(key); tasks.push({ ...t, p, to: "/purchases", when: pr.created_at }); }
  }
  for (const p of props) {
    if (p.stage === "gaps_found" && staff) tasks.push({ icon: "sparkle", tag: "Needs found", title: "Create a buying plan", p, to: `/properties/${p.id}?tab=findings` });
    if (p.stage === "awaiting_inspection") tasks.push({ icon: "clipboard", tag: "Inspection", title: "Inspect the property", p, to: `/properties/${p.id}/inspect` });
    const due = p.next_inspection_due && new Date(p.next_inspection_due);
    if (due && due - Date.now() < SOON) {
      tasks.push({ icon: "clipboard", tag: "Re-inspection", p, to: `/properties/${p.id}/inspect`,
        title: due <= Date.now() ? "Inspect again: it's due" : `Inspect again by ${day(p.next_inspection_due)}` });
    }
  }
  const decisions = tasks.filter((t) => !["Inspection", "Re-inspection", "Needs found"].includes(t.tag)).length;

  // Properties that are fully set up, newest first.
  const readyList = props.filter((p) => p.stage === "ready")
    .sort((a, b) => new Date(b.updated_at) - new Date(a.updated_at)).slice(0, 7);
  const spent = prs.filter((p) => ["confirmed", "dispatched", "delivered", "installed"].includes(p.status))
    .reduce((s, p) => s + (p.quoted_total ?? p.estimate_total), 0);

  const summary = staff
    ? [decisions ? `${plural(decisions, "decision")} waiting on you` : "Nothing waiting on you",
       moving ? `${plural(moving, "property", "properties")} with orders on the way` : null,
       `${ready} of ${props.length} guest-ready`].filter(Boolean).join(" · ")
    : toInspect ? `${plural(toInspect, "property", "properties")} waiting for an inspection` : "Every property has been inspected.";

  return (
    <div className="dash">
      <section className="hero">
        <img className="hero-bg" src={`${import.meta.env.BASE_URL}img/home-hero.jpg`} alt="" />
        <div className="hero-in">
          <p className="eyebrow">{new Date().toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" })}</p>
          <h1>{greet()}, <em>{user.name.split(" ")[0]}</em>.</h1>
          <p className="lede">{summary}</p>
          <div className="hero-actions">
            {staff && decisions > 0 && <Link className="btn primary" to="/purchases">Review decisions</Link>}
            <Link className={`btn ${staff && decisions ? "glass" : "primary"}`} to="/properties">View properties</Link>
          </div>
        </div>
        <div className="ring" style={{ "--p": pctReady }} aria-label={`${pctReady}% of properties are guest-ready`}>
          <svg viewBox="0 0 120 120" aria-hidden="true"><circle cx="60" cy="60" r="52" /><circle cx="60" cy="60" r="52" className="arc" pathLength="100" /></svg>
          <b>{pctReady}<small>%</small></b><span>guest-ready</span>
        </div>
      </section>

      <div className="kpis">
        <Link to="/properties" className="kpi"><Icon name="building" /><b>{props.length}</b><span>Properties</span></Link>
        {staff
          ? <Link to="/purchases" className={`kpi ${decisions ? "hot" : ""}`}><Icon name="check" /><b>{decisions}</b><span>Need your decision</span></Link>
          : <Link to="/properties?stage=awaiting_inspection" className={`kpi ${toInspect ? "hot" : ""}`}><Icon name="clipboard" /><b>{toInspect}</b><span>To inspect</span></Link>}
        <Link to="/properties?stage=in_transit" className="kpi"><Icon name="truck" /><b>{moving}</b><span>On the way</span></Link>
        {staff
          ? <Link to="/purchases?status=all" className="kpi"><Icon name="cart" /><b>{money(spent)}</b><span>Ordered so far</span></Link>
          : <Link to="/properties?stage=ready" className="kpi"><Icon name="sparkle" /><b>{ready}</b><span>Guest-ready</span></Link>}
      </div>

      <div className="dash-grid">
        <section className="card">
          <header className="card-head"><div><p className="eyebrow">Today</p><h2>Needs your attention</h2></div>
            {tasks.length > 6 && <span className="muted">{tasks.length} in total</span>}</header>
          {tasks.length ? (
            <ul className="tasks">{tasks.slice(0, 6).map((t, i) => (
              <li key={i}><Link to={t.to}>
                <Cover p={t.p} className="thumb" />
                <span className="t-body"><small>{t.tag} · {t.p.name}</small><b>{t.title}</b></span>
                {t.amount && <span className="t-amt">{t.amount}</span>}
                <Icon name="right" className="t-go" />
              </Link></li>))}
            </ul>
          ) : <div className="calm"><Icon name="check" size={28} /><p>All clear. Nothing needs you right now.</p></div>}
        </section>

        <section className="card">
          <header className="card-head"><div><p className="eyebrow">Guest-ready</p><h2>Ready properties</h2></div></header>
          {readyList.length ? (
            <ol className="feed">{readyList.map((p) => (
              <li key={p.id}><i className="dot s-installed" />
                <Link to={`/properties/${p.id}`} className="feed-link"><b>{p.name}</b> <span className="muted">is ready for guests</span>
                  <small>{[p.city, p.code].filter(Boolean).join(" · ")} · {ago(p.updated_at)}</small></Link>
              </li>))}
            </ol>
          ) : <p className="muted pad">Properties show here once everything is installed and they're ready for guests.</p>}
        </section>
      </div>

    </div>
  );
}
