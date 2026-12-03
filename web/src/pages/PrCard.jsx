import { Link } from "react-router-dom";
import { post } from "../api";
import { STAFF, useAuth } from "../auth";
import { Field, formToObject, Modal, money, PR_LABEL, PrChip, qty, useModal, useToast, when, words } from "../ui";

const TRACK = [["confirmed", "Confirmed"], ["dispatched", "Dispatched"], ["delivered", "Delivered"], ["installed", "Installed"]];
const NEXT = { sent: ["confirmed"], approved: ["confirmed"], confirmed: ["dispatched", "delivered"], dispatched: ["delivered"] };

export default function PrCard({ pr, onChange, showProperty = false, inGroup = false }) {
  const { can } = useAuth();
  const toast = useToast();
  const [modal, open] = useModal();
  const staff = can(...STAFF);
  const cur = pr.currency;
  const reached = new Set(pr.events.map((e) => e.status));
  const at = (s) => pr.events.filter((e) => e.status === s).pop()?.at;
  const quoted = pr.lines.some((l) => l.unit_price_quoted !== null);
  const done = (msg) => { toast(msg); onChange?.(); };
  const run = async (fn) => { try { await fn(); } catch (e) { toast(e.message, "error"); } };

  const approve = () => {
    const isQuote = pr.status === "quote_review";
    const total = isQuote ? pr.quoted_total : pr.estimate_total;
    const how = pr.channel === "online_store" ? "This places the order with the online store."
      : isQuote ? "This confirms the order with the vendor at the quoted price."
      : `This sends the request to ${pr.vendor_name}${pr.vendor_email ? ` (${pr.vendor_email})` : ""} by ${words(pr.channel)}.`;
    open((close) => (
      <Modal title={isQuote ? `Approve quote of ${money(total, cur)}?` : `Approve ${pr.number}?`} text={how}
        ok={isQuote ? "Approve quote" : "Approve and send"} onClose={close}
        onSubmit={async () => {
          const out = await post(`/purchase-requests/${pr.id}/approve`, {});
          done(out.status === "approved" ? "Approved, but it couldn't be sent. Share the vendor link from the request." : "Approved");
        }}>
        <div className="approve-lines">
          {pr.lines.map((l) => <div key={l.id}><span>{l.name} × {qty(l.qty)}</span><span>{money(l.qty * (isQuote ? l.unit_price_quoted ?? 0 : l.unit_price_estimate), cur)}</span></div>)}
          <div className="total"><span>Total</span><span>{money(total, cur)}</span></div>
        </div>
      </Modal>
    ));
  };

  const rejectOrCancel = (kind) => open((close) => (
    <Modal title={kind === "reject" ? `Reject ${pr.number}?` : `Cancel ${pr.number}?`} danger onClose={close}
      text="The items go back to the list so they can be requested again." ok={kind === "reject" ? "Reject" : "Cancel request"}
      onSubmit={async (fd) => { await post(`/purchase-requests/${pr.id}/${kind}`, { reason: fd.get("reason") || null }); done(kind === "reject" ? "Rejected" : "Cancelled"); }}>
      <Field name="reason" label="Reason" />
    </Modal>
  ));

  const quote = () => open((close) => (
    <Modal title={`Quote from ${pr.vendor_name}`} text="Enter the vendor's price for one unit, or mark items not available." ok="Save quote" wide onClose={close}
      onSubmit={async (fd) => {
        const lines = pr.lines.map((l) => {
          const available = fd.get(`a_${l.id}`) === "1";
          const price = fd.get(`p_${l.id}`);
          if (available && price === "") throw new Error(`Enter a price for ${l.name}`);
          if (available && Number(price) <= 0) throw new Error(`Price for ${l.name} must be above 0, or mark it not available`);
          return { line_id: l.id, available, unit_price: available ? Number(price) : null };
        });
        const out = await post(`/purchase-requests/${pr.id}/quote`, { lines, eta: fd.get("eta") || null, note: fd.get("note") || null });
        done(out.status === "confirmed" ? "Quote within estimate, order confirmed" : out.status === "quote_review" ? "Quote is above the estimate and needs approval" : "Quote saved");
      }}>
      <div className="table-wrap"><table>
        <thead><tr><th>Item</th><th className="num">Qty</th><th>Price each</th><th>Available</th></tr></thead>
        <tbody>{pr.lines.map((l) => (
          <tr key={l.id}><td>{l.name}<div className="muted">Estimate {money(l.unit_price_estimate, cur)}</div></td><td className="num">{qty(l.qty)}</td>
            <td><input name={`p_${l.id}`} type="number" min="0.01" step="0.01" defaultValue={l.unit_price_quoted ?? ""} aria-label={`Price for ${l.name}`} /></td>
            <td><select name={`a_${l.id}`} defaultValue={l.available === false ? "0" : "1"}><option value="1">Yes</option><option value="0">No</option></select></td></tr>))}
        </tbody></table></div>
      <div className="grid"><Field name="eta" label="Expected delivery" type="date" /><Field name="note" label="Note" /></div>
    </Modal>
  ));

  const status = () => open((close) => (
    <Modal title={`Update ${pr.number}`} ok="Save update" onClose={close}
      onSubmit={async (fd) => { await post(`/purchase-requests/${pr.id}/status`, formToObject(fd)); done("Delivery updated"); }}>
      <div className="grid">
        <Field name="status" label="Status" options={(NEXT[pr.status] || []).map((s) => [s, PR_LABEL[s]])} wide />
        <Field name="carrier" label="Courier" value={pr.carrier} />
        <Field name="tracking_number" label="Tracking number" value={pr.tracking_number} />
        <Field name="tracking_url" label="Tracking link" type="url" value={pr.tracking_url} wide />
        <Field name="eta" label="Expected delivery" value={pr.eta} />
        <Field name="note" label="Note" />
      </div>
    </Modal>
  ));

  const install = () => open((close) => (
    <Modal title="Mark everything installed?" text="Confirms the items are set up at the property. Its checklist updates." ok="Mark installed" onClose={close}
      onSubmit={async () => { await post(`/purchase-requests/${pr.id}/status`, { status: "installed" }); done("Marked installed"); }} />
  ));

  const B = ({ onClick, children, kind = "ghost" }) => <button className={`btn ${kind} sm`} onClick={onClick}>{children}</button>;
  const actions = staff && !(inGroup && ["pending_approval", "quote_review"].includes(pr.status)) && {
    pending_approval: <><B kind="primary" onClick={approve}>Approve and send</B><B kind="danger" onClick={() => rejectOrCancel("reject")}>Reject</B></>,
    quote_review: <><B kind="primary" onClick={approve}>Approve quote</B><B kind="danger" onClick={() => rejectOrCancel("reject")}>Reject quote</B></>,
    approved: <><B kind="primary" onClick={() => run(async () => { const o = await post(`/purchase-requests/${pr.id}/resend`, {}); done(o.status === "sent" ? "Sent to vendor" : "Still couldn't send. Check the email/WhatsApp settings."); })}>Send again</B>
      <B onClick={quote}>Enter quote</B><B kind="danger" onClick={() => rejectOrCancel("cancel")}>Cancel</B></>,
    sent: <><B onClick={quote}>Enter vendor's quote</B><B onClick={status}>Mark confirmed</B><B kind="danger" onClick={() => rejectOrCancel("cancel")}>Cancel</B></>,
    confirmed: <>{pr.channel === "online_store" && <B onClick={() => run(async () => { await post(`/purchase-requests/${pr.id}/refresh`); done("Store status checked"); })}>Check store</B>}
      <B kind="primary" onClick={status}>Update delivery</B><B kind="danger" onClick={() => rejectOrCancel("cancel")}>Cancel</B></>,
    dispatched: <>{pr.channel === "online_store" && <B onClick={() => run(async () => { await post(`/purchase-requests/${pr.id}/refresh`); done("Store status checked"); })}>Check store</B>}
      <B kind="primary" onClick={status}>Update delivery</B></>,
    delivered: <B kind="primary" onClick={install}>Mark installed</B>,
  }[pr.status];

  return (
    <article className={`pr ${["pending_approval", "quote_review", "approved"].includes(pr.status) ? "attention" : ""}`}>
      <div className="pr-head">
        <div>
          <h3>{pr.number} · {pr.vendor_name}</h3>
          <div className="pr-meta">
            {pr.channel === "online_store" ? "Online store" : <>To {pr.vendor_name}{(pr.vendor_email || pr.vendor_whatsapp) && ` (${[pr.vendor_email, pr.vendor_whatsapp].filter(Boolean).join(", ")})`} by {words(pr.channel)}</>}
            {pr.external_order_id && ` · Order ${pr.external_order_id}`}
            {pr.carrier && ` · ${pr.carrier}`}{pr.tracking_number && ` ${pr.tracking_number}`}
            {pr.tracking_url && <> · <a href={pr.tracking_url} target="_blank" rel="noopener noreferrer">Track</a></>}
            {pr.eta && ` · ETA ${pr.eta}`}
            {pr.approved_by && ` · Approved by ${pr.approved_by}`}
            {showProperty && <> · <Link to={`/properties/${pr.property_id}`}>View property</Link></>}
          </div>
        </div>
        <PrChip status={pr.status} />
      </div>

      {["confirmed", "dispatched", "delivered", "installed"].includes(pr.status) && (
        <ol className="track">{TRACK.map(([k, l]) => <li key={k} className={reached.has(k) ? "on" : ""}><b>{l}</b>{reached.has(k) && when(at(k))}</li>)}</ol>
      )}

      <div className="table-wrap"><table>
        <thead><tr><th>Item</th><th className="num">Qty</th><th className="num">Estimate</th>{quoted && <th className="num">Quoted</th>}</tr></thead>
        <tbody>{pr.lines.map((l) => (
          <tr key={l.id}>
            <td>{l.name}{l.available === false && <> <span className="chip bad">Not available</span></>}{l.note && <div className="muted">{l.note}</div>}</td>
            <td className="num">{qty(l.qty)} {l.unit}</td>
            <td className="num">{money(l.qty * l.unit_price_estimate, cur)}</td>
            {quoted && <td className="num">{l.unit_price_quoted !== null ? money(l.qty * l.unit_price_quoted, cur) : "—"}</td>}
          </tr>))}</tbody>
        <tfoot><tr><td><strong>Total</strong></td><td /><td className="num"><strong>{money(pr.estimate_total, cur)}</strong></td>
          {quoted && <td className="num"><strong>{money(pr.quoted_total, cur)}</strong></td>}</tr></tfoot>
      </table></div>
      {pr.vendor_note && <p className="muted">Vendor: {pr.vendor_note}</p>}

      <div className="pr-foot">
        {staff && pr.channel !== "online_store" && pr.status !== "pending_approval" ? (
          <span className="link-row">Vendor link <code>{pr.vendor_link}</code>
            <button className="btn ghost sm" onClick={() => navigator.clipboard.writeText(pr.vendor_link).then(() => toast("Link copied"), () => toast("Couldn't copy", "error"))}>Copy</button></span>
        ) : <span />}
        <div className="pr-actions">{actions}</div>
      </div>

      <details className="events"><summary>History ({pr.events.length})</summary>
        <ol>{pr.events.map((e, i) => <li key={i}><strong>{words(e.status)}</strong> · {when(e.at)} · {e.actor}{e.note && ` · ${e.note}`}</li>)}</ol>
      </details>
      {modal}
    </article>
  );
}
