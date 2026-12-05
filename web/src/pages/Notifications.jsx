import { useEffect } from "react";
import { Link } from "react-router-dom";
import { get, post } from "../api";
import Icon from "../icons";
import { ago, Loading, useLoad } from "../ui";

const KIND = {
  approval: ["check", "Approval"],
  quote: ["store", "Vendor"],
  decide: ["store", "Pick suppliers"],
  problem: ["alert", "Problem"],
  delivery: ["truck", "Delivery"],
  ready: ["sparkle", "Guest-ready"],
  reinspect: ["clipboard", "Inspection due"],
  inspection: ["clipboard", "Inspection"],
};

export default function Notifications() {
  const { data, error, reload } = useLoad(() => get("/notifications?limit=60"), []);

  // Reading the page marks everything read. The "new" marks stay until you leave.
  useEffect(() => {
    if (!data?.unread) return;
    post("/notifications/seen").then(() => window.dispatchEvent(new Event("notifications-seen"))).catch(() => {});
  }, [data]);

  const items = data?.items || [];
  const fresh = items.filter((n) => n.unread), older = items.filter((n) => !n.unread);
  const row = (n) => {
    const [icon, tag] = KIND[n.kind] || ["bell", "Update"];
    const inner = <>
      <i className={`note-icon k-${n.kind}`}><Icon name={icon} size={18} /></i>
      <span className="note-body">
        <small>{tag} · {ago(n.created_at)}</small>
        <b>{n.title}</b>
        {n.body && <span className="muted">{n.body}</span>}
      </span>
      {n.link && <Icon name="right" className="t-go" />}
    </>;
    return <li key={n.id} className={n.unread ? "unread" : ""}>{n.link ? <Link to={n.link}>{inner}</Link> : <div>{inner}</div>}</li>;
  };

  return (
    <>
      <div className="page-head">
        <div><p className="eyebrow">Updates</p><h1>Notifications</h1>
          <p className="muted">What the agent did and what needs you: vendor replies, deliveries, reminders and inspections due.</p></div>
      </div>
      {!data ? <Loading error={error} retry={reload} /> : !items.length ? (
        <div className="panel"><div className="calm"><Icon name="bell" size={28} /><p>Nothing yet. Updates show here as orders and inspections move along.</p></div></div>
      ) : <>
        {fresh.length > 0 && <section className="card notes-card"><header className="card-head"><h2>New</h2></header><ul className="notes">{fresh.map(row)}</ul></section>}
        {older.length > 0 && <section className="card notes-card"><header className="card-head"><h2>{fresh.length ? "Earlier" : "All caught up"}</h2></header><ul className="notes">{older.map(row)}</ul></section>}
      </>}
    </>
  );
}
