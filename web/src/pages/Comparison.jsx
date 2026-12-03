import { get, post } from "../api";
import { STAFF, useAuth } from "../auth";
import { Loading, Modal, money, qty, useLoad, useModal, useToast } from "../ui";
import PrCard from "./PrCard";

/** The same items asked from several vendors: their prices side by side with the
 *  catalog estimate and the best price online, plus a recommendation. */
export default function Comparison({ prs, onChange }) {
  const { can } = useAuth();
  const staff = can(...STAFF);
  const toast = useToast();
  const [modal, open] = useModal();
  const first = prs[0];
  // Load the whole group, even when the list we were given is filtered.
  const { data: loaded, error, reload } = useLoad(async () => {
    const cmp = await get(`/purchase-requests/${first.id}/comparison`);
    const members = await Promise.all(cmp.vendors.map((v) => get(`/purchase-requests/${v.request_id}`)));
    return { cmp, members };
  }, [first.id, prs.map((p) => p.status).join()]);
  const refresh = () => { reload(); onChange?.(); };
  if (!loaded) return <div className="pr"><Loading error={error} retry={reload} /></div>;

  const data = loaded.cmp;
  const members = loaded.members;
  const cur = data.currency;
  const pending = members.filter((p) => p.status === "pending_approval");
  const vendors = data.vendors;
  const chosen = vendors.find((v) => v.chosen);
  const rec = data.recommendation;

  const approveAll = () => open((close) => (
    <Modal title={`Ask ${pending.length} vendors for quotes?`} ok={`Approve and send to ${pending.length} vendors`} onClose={close}
      text="The same item list goes to each vendor. Nothing is bought until you choose one of their quotes."
      onSubmit={async () => { await post(`/purchase-requests/${pending[0].id}/approve`, {}); toast("Sent to vendors for quotes"); refresh(); }}>
      <div className="approve-lines">{pending.map((p) => <div key={p.id}><span>{p.vendor_name}</span><span>{p.vendor_email || p.vendor_whatsapp || "no contact"}</span></div>)}
        <div className="total"><span>Catalog estimate</span><span>{money(data.estimate_total, cur)}</span></div></div>
    </Modal>
  ));
  const rejectAll = () => open((close) => (
    <Modal title="Don't ask these vendors?" danger ok="Reject" onClose={close} text="The items go back to the list."
      onSubmit={async () => { for (const p of pending) await post(`/purchase-requests/${p.id}/reject`, {}); toast("Rejected"); refresh(); }} />
  ));
  const choose = (v) => open((close) => (
    <Modal title={`Choose ${v.vendor} for ${money(v.total, cur)}?`} ok={`Choose ${v.vendor}`} onClose={close}
      text={`${v.vendor}'s order is confirmed. The other vendors are told they weren't selected.${v.missing.length ? ` ${v.vendor} doesn't have: ${v.missing.join(", ")}. Those go back on the list.` : ""}`}
      onSubmit={async () => { await post(`/purchase-requests/${v.request_id}/choose`, {}); toast(`${v.vendor} chosen`); refresh(); }} />
  ));
  const checkOnline = async () => {
    toast("Checking online prices… this can take up to a minute");
    try { await post(`/purchase-requests/${first.id}/online-prices`); toast("Online prices added"); reload(); }
    catch (e) { toast(e.message, "error"); }
  };

  const cell = (row, v) => {
    const q = row.quotes[String(v.request_id)];
    if (!v.quoted) return <span className="muted">{v.status === "pending_approval" ? "Not sent" : ["cancelled", "rejected"].includes(v.status) ? "Closed" : "Waiting"}</span>;
    if (!q || q.available === false) return <span className="chip bad">Not available</span>;
    return money(q.price, cur);
  };
  const isBest = (row, v) => row.best && row.best.source === v.vendor && row.quotes[String(v.request_id)]?.price === row.best.price;

  return (
    <article className={`pr cmp ${chosen ? "" : "attention"}`}>
      <div className="pr-head">
        <div>
          <h3>Quote comparison · {vendors.length} vendors</h3>
          <div className="pr-meta">
            Same items asked from {vendors.map((v) => v.vendor).join(", ")}
            {data.waiting_for.length > 0 && ` · waiting for ${data.waiting_for.join(", ")}`}
          </div>
        </div>
        {chosen ? <span className="chip done">{chosen.vendor} chosen</span>
          : pending.length ? <span className="chip wait">Waiting for approval</span>
          : <span className="chip">Comparing</span>}
      </div>

      <div className="table-wrap"><table>
        <thead><tr>
          <th>Item</th><th className="num">Qty</th><th className="num">Catalog price</th>
          {vendors.map((v) => <th key={v.request_id} className="num">{v.vendor}</th>)}
          <th className="num">Online</th>
        </tr></thead>
        <tbody>{data.rows.map((r) => (
          <tr key={r.name}>
            <td>{r.name}</td><td className="num">{qty(r.qty)} {r.unit}</td>
            <td className="num">{r.estimate ? money(r.estimate, cur) : "—"}</td>
            {vendors.map((v) => <td key={v.request_id} className={`num ${isBest(r, v) ? "best" : ""}`}>{cell(r, v)}</td>)}
            <td className={`num ${r.best?.source?.endsWith("(online)") ? "best" : ""}`}>
              {r.online ? <a href={r.online.url} target="_blank" rel="noopener noreferrer" title={r.online.title}>{money(r.online.price, cur)} <span className="muted">{r.online.store}</span></a> : <span className="muted">—</span>}
            </td>
          </tr>))}</tbody>
        <tfoot><tr>
          <td><strong>Total</strong></td><td /><td className="num"><strong>{money(data.estimate_total, cur)}</strong></td>
          {vendors.map((v) => <td key={v.request_id} className="num"><strong>{v.quoted ? money(v.total, cur) : "—"}</strong>
            {v.quoted && v.missing.length > 0 && <div className="muted">missing {v.missing.length}</div>}</td>)}
          <td className="num"><strong>{data.online_total ? money(data.online_total, cur) : "—"}</strong></td>
        </tr></tfoot>
      </table></div>
      <p className="muted">Prices are per unit; totals are for the full quantity. Green marks the cheapest price for each item.</p>

      {rec && !chosen && (
        <p className="stage-note go">
          <strong>Recommended: {rec.vendor}</strong> at {money(rec.total, cur)}
          {rec.vs_estimate !== 0 && ` (${rec.vs_estimate > 0 ? "+" : "−"}${money(Math.abs(rec.vs_estimate), cur)} vs catalog)`}
          {!rec.complete && " — the cheapest quote, but it's missing some items"}
          {rec.cheaper_online.length > 0 && `. Cheaper online: ${rec.cheaper_online.join(", ")}.`}
        </p>
      )}

      {staff && (
        <div className="pr-actions" style={{ marginTop: 12 }}>
          {pending.length > 0 && <><button className="btn primary sm" onClick={approveAll}>Approve and send to {pending.length} vendors</button>
            <button className="btn danger sm" onClick={rejectAll}>Reject</button></>}
          {!chosen && vendors.filter((v) => v.can_choose).map((v) => (
            <button key={v.request_id} className={`btn ${rec?.request_id === v.request_id ? "primary" : "ghost"} sm`} onClick={() => choose(v)}>Choose {v.vendor}</button>))}
          {!chosen && <button className="btn ghost sm" onClick={checkOnline}>{data.online_checked ? "Check online prices again" : "Check Amazon / Flipkart prices"}</button>}
        </div>
      )}

      {chosen && (() => {
        const w = members.find((p) => p.id === chosen.request_id);
        return w ? <div style={{ marginTop: 14 }}><h3 style={{ marginBottom: 8 }}>Order with {w.vendor_name}</h3><PrCard pr={w} onChange={refresh} inGroup /></div> : null;
      })()}

      <details className="events" style={{ marginTop: 14 }}>
        <summary>{chosen ? "Other vendors' requests" : "Each vendor's request"} ({members.length - (chosen ? 1 : 0)})</summary>
        <div style={{ marginTop: 10 }}>{members.filter((p) => !chosen || p.id !== chosen.request_id).map((p) => <PrCard key={p.id} pr={p} onChange={refresh} inGroup />)}</div>
      </details>
      {modal}
    </article>
  );
}

/** Split a list of requests into comparison groups (several vendors) and single requests. */
export function groupRequests(prs) {
  const groups = new Map();
  for (const p of prs) {
    const k = p.group_id || `single-${p.id}`;
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(p);
  }
  return [...groups.values()].map((list) => (list[0].group_size > 1 ? { kind: "group", prs: list } : { kind: "single", pr: list[0] }));
}
