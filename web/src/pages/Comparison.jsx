import { get, post } from "../api";
import { STAFF, useAuth } from "../auth";
import Icon from "../icons";
import { useState } from "react";
import { Field, Loading, Modal, money, qty, useLoad, useModal, useToast } from "../ui";
import PrCard from "./PrCard";
import { AdminNote, ApprovalHistory, FlagChips, GapReport } from "./PlanChecks";

const CLOSED = ["cancelled", "rejected"];

/** One buying plan: every item at its catalog price, the price online, and who it's bought from.
 *  Online wins when it's the same or cheaper; otherwise the first vendor to accept gets the item. */
export default function Comparison({ prs, onChange }) {
  const { can } = useAuth();
  const staff = can(...STAFF);
  const isAdmin = can("admin");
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
  const bestPrice = vendorPrs.some((p) => p.pricing === "best_price");
  if (plan.deciding && !pending.length) return <Decide plan={plan} first={first} onDone={refresh} reload={reload} />;

  const approve = () => open((close) => (
    <Modal title="Approve this buying plan?" ok="Approve" onClose={close}
      text={bestPrice
        ? `The agent checks the online shops and asks ${vendorNames.join(", ")} for their prices. When they've replied (or the reply time is up), you see every price side by side and confirm who supplies what.`
        : "The agent checks the online shops first. Items there at the same or a lower price are listed for you to buy online. "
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
      onSubmit={async (fd) => { await post(`/purchase-requests/${pending[0].id}/reject`, { reason: fd.get("reason") || null }); toast("Rejected"); refresh(); }}>
      <Field name="reason" label="Reason" />
    </Modal>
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

      {pending.length > 0 && <><AdminNote pr={pending[0]} isAdmin={isAdmin} /><GapReport prId={pending[0].id} staff={staff} /></>}

      <div className="table-wrap"><table>
        <thead><tr><th>Item</th><th className="num">Qty</th><th className="num">Catalog price</th><th className="num">Online</th><th>Buying from</th></tr></thead>
        <tbody>{plan.rows.map((r) => (
          <tr key={r.name}>
            <td>{r.name}<FlagChips flags={r.flags} /></td><td className="num">{qty(r.qty)} {r.unit}</td>
            <td className="num">{money(r.estimate, cur)}</td>
            <td className={`num ${r.cheaper_online ? "best" : ""}`}>
              <OnlinePrices row={r} checked={plan.online_checked_at} cur={cur} />
            </td>
            <td className="src">{route(r)}</td>
          </tr>))}</tbody>
        <tfoot><tr><td><strong>Total</strong></td><td /><td className="num"><strong>{money(plan.estimate_total, cur)}</strong></td><td /><td /></tr></tfoot>
      </table></div>
      <p className="muted">Prices are per unit. Green: the same or cheaper online than the catalog price, so it's bought online.{plan.sites?.length > 0 && ` Shops checked: ${plan.sites.join(", ")}.`}
        {pending.length > 0 && !plan.online_checked_at && " Online prices are checked when you approve."}</p>

      {staff && pending.length > 0 && (
        <div className="pr-actions" style={{ marginTop: 12 }}>
          <button className="btn primary sm" onClick={approve} disabled={pending.some((p) => p.requires_admin) && !isAdmin}
            title={pending.some((p) => p.requires_admin) && !isAdmin ? "Only an admin can approve this plan" : undefined}>Approve</button>
          <button className="btn danger sm" onClick={rejectAll}>Reject</button>
          <button className="btn ghost sm" onClick={checkOnline}>{plan.online_checked_at ? "Check online prices again" : "Preview online prices"}</button>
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
      <ApprovalHistory prId={first.id} />
      {modal}
    </article>
  );
}

/** Every store's price for an item (Amazon, Walmart, Flipkart…), cheapest first; the cheapest is the one used. */
function OnlinePrices({ row, checked, cur }) {
  const all = row.online_all?.length ? row.online_all : row.online ? [row.online] : [];
  if (!all.length) return <span className="muted">{checked ? "Not found" : "—"}</span>;
  return (
    <span className="online-prices">{all.map((x, i) => (
      <span key={x.store + i} className={i ? "alt" : ""}>
        <b>{money(x.price, cur)} <span className="muted">{x.store}</span></b>
        {x.url ? <a href={x.url} target="_blank" rel="noopener noreferrer" className="product">{x.title || "View product"} <Icon name="external" size={12} /></a>
          : x.title && <span className="product">{x.title}</span>}
      </span>))}
    </span>
  );
}

const when = (iso) => new Date(iso).toLocaleString(undefined, { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });

/** Best price: every vendor's price and the online price per item; the team confirms who supplies what. */
function Decide({ plan, first, onDone, reload }) {
  const { can } = useAuth();
  const staff = can(...STAFF);
  const toast = useToast();
  const [modal, open] = useModal();
  const [choice, setChoice] = useState({});
  const cur = plan.currency;
  const cols = plan.vendor_columns.filter((v) => !["cancelled", "rejected"].includes(v.status) || plan.offers.some((o) => o.offers.some((x) => x.request_id === v.request_id && x.state === "cant")));
  const pickOf = (o) => choice[o.key] ?? o.recommended ?? "none";
  const priceOf = (o, c) => (c === "online" ? o.online?.price : c === "none" ? null : o.vendors[c]);
  const nameOf = (c) => (c === "online" ? "Online" : c === "none" ? "Don't buy now" : plan.vendor_columns.find((v) => String(v.request_id) === c)?.vendor);
  const total = plan.offers.reduce((t, o) => t + (priceOf(o, pickOf(o)) ?? 0) * o.qty, 0);
  const waiting = plan.vendor_columns.filter((v) => ["sent", "approved"].includes(v.status)).map((v) => v.vendor);

  const confirm = () => open((close) => (
    <Modal title="Confirm who supplies what?" ok="Confirm plan" onClose={close}
      text={(waiting.length ? `${waiting.join(", ")} haven't replied yet; their requests will be closed. ` : "")
        + "Chosen vendors get an order confirmation, the others are thanked and told, and online items go to your Buy online list."}
      onSubmit={async () => {
        await post(`/purchase-requests/${first.id}/decide`, { choices: choice });
        toast("Plan confirmed"); onDone();
      }}>
      <div className="approve-lines">
        {plan.offers.map((o) => { const c = pickOf(o); const p = priceOf(o, c); return (
          <div key={o.key}><span>{o.name} × {qty(o.qty)}: <strong>{nameOf(c)}</strong></span><span>{p != null ? money(p * o.qty, cur) : "—"}</span></div>); })}
        <div className="total"><span>Total</span><span>{money(total, cur)}</span></div>
      </div>
    </Modal>
  ));
  const checkOnline = async () => {
    toast("Checking online prices… this can take up to a minute");
    try { await post(`/purchase-requests/${first.id}/online-prices`); toast("Online prices updated"); reload(); }
    catch (e) { toast(e.message, "error"); }
  };

  return (
    <article className="pr plan attention">
      <div className="pr-head">
        <div>
          <h3>Compare prices · {plan.offers.length} item{plan.offers.length === 1 ? "" : "s"}</h3>
          <div className="pr-meta">
            {plan.ready ? (waiting.length ? `Reply time is up. ${waiting.join(", ")} didn't reply.` : "Every vendor has replied.")
              : `Waiting for ${waiting.join(", ")}${plan.reply_by ? `, replies due by ${when(plan.reply_by)}` : ""}`}
          </div>
        </div>
        <span className={`chip ${plan.ready ? "bad" : "wait"}`}>{plan.ready ? "Ready to decide" : "Collecting prices"}</span>
      </div>
      <div className="table-wrap"><table className="cmp">
        <thead><tr><th>Item</th><th className="num">Catalog</th>{cols.map((v) => <th key={v.request_id} className="num">{v.vendor}</th>)}
          <th className="num">Online</th><th>Buy from</th></tr></thead>
        <tbody>{plan.offers.map((o) => {
          const c = pickOf(o);
          return (
            <tr key={o.key}>
              <td>{o.name}<div className="muted">{qty(o.qty)} {o.unit}</div></td>
              <td className="num">{money(o.estimate, cur)}</td>
              {cols.map((v) => { const x = o.offers.find((y) => y.request_id === v.request_id);
                return <td key={v.request_id} className={`num ${c === String(v.request_id) ? "best" : ""}`}>
                  {!x ? "—" : x.state === "price" ? <>{money(x.price, cur)}{x.price > o.estimate && <div className="muted">above catalog</div>}</>
                    : <span className="muted">{x.state === "cant" ? "Can't supply" : x.state === "waiting" ? "Waiting" : "—"}</span>}</td>; })}
              <td className={`num ${c === "online" ? "best" : ""}`}><OnlinePrices row={o} checked={plan.online_checked_at} cur={cur} /></td>
              <td>
                {staff ? <select value={c} aria-label={`Buy ${o.name} from`} onChange={(e) => setChoice((m) => ({ ...m, [o.key]: e.target.value }))}>
                  {Object.entries(o.vendors).map(([id, p]) => <option key={id} value={id}>{nameOf(id)} · {money(p, cur)}</option>)}
                  {o.online && <option value="online">Online ({o.online.store}) · {money(o.online.price, cur)}</option>}
                  <option value="none">Don't buy now</option>
                </select> : nameOf(c)}
                {o.over_catalog && c === o.recommended && <div className="muted">Every price is above the catalog price</div>}
              </td>
            </tr>); })}</tbody>
        <tfoot><tr><td><strong>Total</strong></td><td className="num"><strong>{money(plan.estimate_total, cur)}</strong></td>
          {cols.map((v) => <td key={v.request_id} />)}<td /><td><strong>{money(total, cur)}</strong></td></tr></tfoot>
      </table></div>
      <p className="muted">Prices are per unit. The cheapest price at or below the catalog price is chosen for you (a vendor wins a tie with online). Change any choice before confirming.</p>
      {staff && (
        <div className="pr-actions" style={{ marginTop: 12 }}>
          <button className="btn primary sm" onClick={confirm}>{plan.ready ? "Confirm plan" : "Decide now"}</button>
          <button className="btn ghost sm" onClick={checkOnline}>Check online prices again</button>
        </div>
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
