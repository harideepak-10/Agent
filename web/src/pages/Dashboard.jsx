import { Link } from "react-router-dom";
import { get } from "../api";
import { STAFF, useAuth } from "../auth";
import Icon from "../icons";
import { ago, Cover, Loading, money, PR_LABEL, STAGES, useLoad, words } from "../ui";

const EVENT_LABEL = { approved: "Approved", sent: "Sent to vendor", pending_approval: "Plan created", quote_review: "Vendor accepted" };
const greet = () => { const h = new Date().getHours(); return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening"; };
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
    if (t) { seen.add(key); tasks.push({ ...t, p, to: "/purchases", when: pr.created_at }); }
  }
  for (const p of props) {
    if (p.stage === "gaps_found" && staff) tasks.push({ icon: "sparkle", tag: "Needs found", title: "Create a buying plan", p, to: `/properties/${p.id}?tab=findings` });
    if (p.stage === "awaiting_inspection") tasks.push({ icon: "clipboard", tag: "Inspection", title: "Inspect the property", p, to: `/properties/${p.id}/inspect` });
  }
  const decisions = tasks.filter((t) => !["Inspection", "Needs found"].includes(t.tag)).length;

  const activity = prs.flatMap((pr) => pr.events.map((e) => ({ ...e, pr, p: byId[pr.property_id] })))
    .sort((a, b) => new Date(b.at) - new Date(a.at)).slice(0, 7);
  const spent = prs.filter((p) => ["confirmed", "dispatched", "delivered", "installed"].includes(p.status))
    .reduce((s, p) => s + (p.quoted_total ?? p.estimate_total), 0);
  const heroPhoto = props.find((p) => p.cover_url);

  const summary = staff
    ? [decisions ? `${plural(decisions, "decision")} waiting on you` : "Nothing waiting on you",
       moving ? `${plural(moving, "property", "properties")} with orders on the way` : null,
       `${ready} of ${props.length} guest-ready`].filter(Boolean).join(" · ")
    : toInspect ? `${plural(toInspect, "property", "properties")} waiting for an inspection` : "Every property has been inspected.";

  return (
    <div className="dash">
      <section className="hero">
        {heroPhoto ? <Cover p={heroPhoto} className="hero-bg" /> : <div className="hero-bg hero-art" />}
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
          <header className="card-head"><div><p className="eyebrow">Latest</p><h2>Activity</h2></div></header>
          {activity.length ? (
            <ol className="feed">{activity.map((e, i) => (
              <li key={i}><i className={`dot s-${e.status}`} />
                <div><b>{EVENT_LABEL[e.status] || PR_LABEL[e.status] || words(e.status)}</b> <span className="muted">· {e.pr.number} · {e.pr.vendor_name}</span>
                  <small>{e.p?.name}{e.actor ? ` · ${e.actor}` : ""} · {ago(e.at)}</small></div>
              </li>))}
            </ol>
          ) : <p className="muted pad">Orders and deliveries will show here.</p>}
        </section>
      </div>

      <section className="card pipeline-card">
        <header className="card-head"><div><p className="eyebrow">Portfolio</p><h2>Where every property stands</h2></div>
          <Link className="link-arrow" to="/properties">All properties <Icon name="arrow" size={15} /></Link></header>
        <div className="pipeline">
          {STAGES.map(([k, label], i) => {
            const list = props.filter((p) => p.stage === k);
            return (
              <div key={k} className={`lane ${list.length ? "" : "empty"}`}>
                <Link to={`/properties?stage=${k}`} className="lane-head"><small>{String(i + 1).padStart(2, "0")}</small><span>{label}</span><b>{list.length}</b></Link>
                {list.slice(0, 3).map((p) => <Link key={p.id} to={`/properties/${p.id}`} className="lane-item"><Cover p={p} className="dot-cover" /><span>{p.name}<small>{p.city || p.code}</small></span></Link>)}
                {list.length > 3 && <Link className="lane-more" to={`/properties?stage=${k}`}>+{list.length - 3} more</Link>}
              </div>);
          })}
        </div>
      </section>
    </div>
  );
}
