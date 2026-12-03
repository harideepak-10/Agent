import { get, post } from "../api";
import { STAFF, useAuth } from "../auth";
import { Loading, Modal, money, qty, useLoad, useModal, useToast } from "../ui";
import PrCard from "./PrCard";

const CLOSED = ["cancelled", "rejected"];

/** One buying plan: every item at its catalog price, the price online, and who it's bought from.
 *  Online wins when it's the same or cheaper; otherwise the first vendor to accept gets the item. */
export default function Comparison({ prs, onChange }) {
  const { can } = useAuth();
  const staff = can(...STAFF);
  const toast = useToast();
  const [modal, open] = useModal();
  const first = prs[0];
  // Load the whole group, even when the list we were given is filtered.
  const { data: loaded, error, reload } = useLoad(async () => {
    const plan = await get(`/purchase-requests/${first.id}/plan`);
    const members = await Promise.all(plan.vendors.map((v) => get(`/purchase-requests/${v.request_id}`)));
    return { plan, members };
  }, [first.id, prs.map((p) => p.status).join()]);
  const refresh = () => { reload(); onChange?.(); };
  if (!loaded) return <div className="pr"><Loading error={error} retry={reload} /></div>;

  const { plan, members } = loaded;
  const cur = plan.currency;
  const pending = members.filter((p) => p.status === "pending_approval");
  const vendorPrs = members.filter((p) => !p.buy_online);
  const onlinePr = members.find((p) => p.buy_online && !CLOSED.includes(p.status));
  const vendorNames = vendorPrs.map((p) => p.vendor_name);

  const approve = () => open((close) => (
    <Modal title="Approve this buying plan?" ok="Approve" onClose={close}
      text={"The agent checks Amazon and Flipkart first. Items there at the same or a lower price are listed for you to buy online. "
        + (vendorNames.length ? `Everything else goes to ${vendorNames.join(", ")} at the catalog price, and the first vendor to accept an item gets it.`
          : "No vendor serves this city, so items that aren't cheaper online go back on the list.")}
      onSubmit={async () => {
        toast("Checking online prices… this can take up to a minute");
        await post(`/purchase-requests/${pending[0].id}/approve`, {});
        toast("Approved"); refresh();
      }}>
      <div className="approve-lines">
        {plan.rows.map((r) => <div key={r.name}><span>{r.name} × {qty(r.qty)}</span><span>{money(r.qty * r.estimate, cur)}</span></div>)}
        <div className="total"><span>Total at catalog prices</span><span>{money(plan.estimate_total, cur)}</span></div>
      </div>
    </Modal>
  ));
  const rejectAll = () => open((close) => (
    <Modal title="Reject this buying plan?" danger ok="Reject" onClose={close} text="Nothing is sent. The items go back to the list."
      onSubmit={async () => { await post(`/purchase-requests/${pending[0].id}/reject`, {}); toast("Rejected"); refresh(); }} />
  ));
  const checkOnline = async () => {
    toast("Checking online prices… this can take up to a minute");
    try { await post(`/purchase-requests/${first.id}/online-prices`); toast("Online prices updated"); reload(); }
    catch (e) { toast(e.message, "error"); }
  };

  const route = (r) => {
    if (r.state === "draft") return r.cheaper_online ? <span className="chip ok">Online</span>
      : <span className="muted">{vendorNames.length ? "Vendors" : "No vendor"}</span>;
    if (r.state === "to_buy") return <span className="chip bad">Buy online</span>;
    if (r.state === "bought") return <span className="chip move">{r.source.replace(" (online)", "")} · bought</span>;
    if (r.state === "ordered") return <span className="chip ok">{r.source}</span>;
    if (r.state === "accepted") return <span className="chip wait">{r.source} accepted{r.price !== r.estimate ? ` at ${money(r.price, cur)}` : ""}. Confirm it</span>;
    if (r.state === "waiting") return <span className="chip wait">Waiting for a vendor{r.declined_by.length ? ` (${r.declined_by.join(", ")} can't)` : ""}</span>;
    return <span className="chip bad">Nobody had it. Back on the list</span>;
  };

  const status = pending.length ? <span className="chip wait">Waiting for approval</span>
    : plan.rows.some((r) => r.state === "accepted") ? <span className="chip wait">Confirm vendor orders</span>
    : plan.rows.every((r) => ["ordered", "bought"].includes(r.state)) ? <span className="chip done">All ordered</span>
    : <span className="chip">In progress</span>;

  return (
    <article className={`pr plan ${pending.length || onlinePr?.status === "approved" || vendorPrs.some((p) => p.status === "quote_review") ? "attention" : ""}`}>
      <div className="pr-head">
        <div>
          <h3>Buying plan · {plan.rows.length} item{plan.rows.length === 1 ? "" : "s"}</h3>
          <div className="pr-meta">
            {vendorNames.length ? `Vendors: ${vendorNames.join(", ")}` : "No vendor in this city"}
            {plan.online_saving > 0 && ` · ${money(plan.online_saving, cur)} saved online`}
            {plan.waiting_for.length > 0 && ` · waiting for ${plan.waiting_for.join(", ")}`}
          </div>
        </div>
        {status}
      </div>

      <div className="table-wrap"><table>
        <thead><tr><th>Item</th><th className="num">Qty</th><th className="num">Catalog price</th><th className="num">Online</th><th>Buying from</th></tr></thead>
        <tbody>{plan.rows.map((r) => (
          <tr key={r.name}>
            <td>{r.name}</td><td className="num">{qty(r.qty)} {r.unit}</td>
            <td className="num">{money(r.estimate, cur)}</td>
            <td className={`num ${r.cheaper_online ? "best" : ""}`}>
              {r.online ? <a href={r.online.url} target="_blank" rel="noopener noreferrer" title={r.online.title}>{money(r.online.price, cur)} <span className="muted">{r.online.store}</span></a>
                : <span className="muted">{plan.online_checked_at ? "Not found" : "—"}</span>}
            </td>
            <td className="src">{route(r)}</td>
          </tr>))}</tbody>
        <tfoot><tr><td><strong>Total</strong></td><td /><td className="num"><strong>{money(plan.estimate_total, cur)}</strong></td><td /><td /></tr></tfoot>
      </table></div>
      <p className="muted">Prices are per unit. Green: the same or cheaper online than the catalog price, so it's bought online.
        {pending.length > 0 && !plan.online_checked_at && " Online prices are checked when you approve."}</p>

      {staff && pending.length > 0 && (
        <div className="pr-actions" style={{ marginTop: 12 }}>
          <button className="btn primary sm" onClick={approve}>Approve</button>
          <button className="btn danger sm" onClick={rejectAll}>Reject</button>
          <button className="btn ghost sm" onClick={checkOnline}>{plan.online_checked_at ? "Check online prices again" : "Preview Amazon / Flipkart prices"}</button>
        </div>
      )}

      {onlinePr && onlinePr.status !== "pending_approval" && (
        <div style={{ marginTop: 14 }}><h3 style={{ marginBottom: 8 }}>Buy online</h3><PrCard pr={onlinePr} onChange={refresh} inGroup /></div>
      )}
      {vendorPrs.filter((p) => ["quote_review", "confirmed", "dispatched", "delivered", "installed"].includes(p.status)).map((p) => (
        <div key={p.id} style={{ marginTop: 14 }}><h3 style={{ marginBottom: 8 }}>{p.status === "quote_review" ? `${p.vendor_name} accepted. Confirm the order` : `Order with ${p.vendor_name}`}</h3>
          <PrCard pr={p} onChange={refresh} inGroup /></div>
      ))}
      {!pending.length && vendorPrs.some((p) => !["quote_review", "confirmed", "dispatched", "delivered", "installed"].includes(p.status)) && (
        <details className="events" style={{ marginTop: 14 }}>
          <summary>Requests to vendors ({vendorPrs.filter((p) => !["quote_review", "confirmed", "dispatched", "delivered", "installed"].includes(p.status)).length})</summary>
          <div style={{ marginTop: 10 }}>{vendorPrs.filter((p) => !["quote_review", "confirmed", "dispatched", "delivered", "installed"].includes(p.status))
            .map((p) => <PrCard key={p.id} pr={p} onChange={refresh} inGroup />)}</div>
        </details>
      )}
      {modal}
    </article>
  );
}

/** Split a list of requests into buying plans (several requests) and single requests. */
export function groupRequests(prs) {
  const groups = new Map();
  for (const p of prs) {
    const k = p.group_id || `single-${p.id}`;
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(p);
  }
  return [...groups.values()].map((list) => (list[0].group_size > 1 || list[0].buy_online ? { kind: "group", prs: list } : { kind: "single", pr: list[0] }));
}
