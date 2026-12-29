
import { Link } from "react-router-dom";
import { post } from "../api";
import { STAFF, useAuth } from "../auth";
import Icon from "../icons";
import { Field, formToObject, Modal, money, PR_LABEL, PrChip, qty, useModal, useToast, when, words } from "../ui";
import { AdminNote, ApprovalHistory, FlagChips, Shipments } from "./PlanChecks";

const TRACK = [["confirmed", "Confirmed"], ["dispatched", "Dispatched"], ["delivered", "Delivered"], ["installed", "Installed"]];
const NEXT = { confirmed: ["dispatched"] };

export default function PrCard({ pr, onChange, showProperty = false, inGroup = false, hideMarkBought = false }) {
  const { can } = useAuth();
  const toast = useToast();
  const [modal, open] = useModal();
  const staff = can(...STAFF);
  const isAdmin = can("admin");
  const needsAdmin = pr.requires_admin && !isAdmin;
  const cur = pr.currency;
  const reached = new Set(pr.events.map((e) => e.status));
  const at = (s) => pr.events.filter((e) => e.status === s).pop()?.at;
  const online = pr.buy_online;
  const directChoice = pr.pricing === "best_price";
  const quoted = pr.lines.some((l) => l.unit_price_quoted !== null);
  const done = (msg) => { toast(msg); onChange?.(); };
  const run = async (fn) => { try { await fn(); } catch (e) { toast(e.message, "error"); } };

  const approve = () => {
    const how = pr.channel === "online_store" && !online
      ? "This places the order with the online store."
      : "The agent first checks the online shops for this property's country. Items there at the same or a lower price are listed for you to buy online. "
        + `The rest go to ${pr.vendor_name}${pr.vendor_email ? ` (${pr.vendor_email})` : ""} at these catalog prices.`;

    open((close) => (
      <Modal title={`Approve ${pr.number}?`} text={how} ok="Approve" onClose={close}
        onSubmit={async () => {
          toast("Checking online prices… this can take up to a minute");
          const out = await post(`/purchase-requests/${pr.id}/approve`, {});
          done(out.status === "approved" && !out.buy_online
            ? "Approved, but it couldn't be sent. Share the vendor link from the request."
            : "Approved");
        }}>
        <div className="approve-lines">
          {pr.lines.map((l) => (
            <div key={l.id}>
              <span>{l.name} × {qty(l.qty)}</span>
              <span>{money(l.qty * l.unit_price_estimate, cur)}</span>
            </div>
          ))}
          <div className="total">
            <span>Total at catalog prices</span>
            <span>{money(pr.estimate_total, cur)}</span>
          </div>
        </div>
      </Modal>
    ));
  };

  const confirm = () => open((close) => (
    <Modal title={`Confirm the order with ${pr.vendor_name}?`} ok="Confirm order" onClose={close}
      text={`${pr.vendor_name} is told the order is confirmed and can then dispatch it.`}
      onSubmit={async () => {
        await post(`/purchase-requests/${pr.id}/approve`, {});
        done("Order confirmed");
      }}>
      <div className="approve-lines">
        {pr.lines.filter((l) => l.available).map((l) => (
          <div key={l.id}>
            <span>
              {l.name} × {qty(l.qty)}
              {l.unit_price_quoted !== l.unit_price_estimate &&
                <span className="muted"> (catalog {money(l.unit_price_estimate, cur)})</span>}
            </span>
            <span>{money(l.qty * l.unit_price_quoted, cur)}</span>
          </div>
        ))}
        <div className="total">
          <span>Total</span>
          <span>{money(pr.quoted_total, cur)}</span>
        </div>
      </div>
    </Modal>
  ));

  const decline = () => open((close) => (
    <Modal title={`Decline ${pr.vendor_name}'s reply?`} danger ok="Decline" onClose={close}
      text="Nothing is ordered from them. Other vendors who were asked can accept these items again."
      onSubmit={async (fd) => {
        await post(`/purchase-requests/${pr.id}/reject`, { reason: fd.get("reason") || null });
        done("Declined");
      }}>
      <Field name="reason" label="Reason" />
    </Modal>
  ));

  const bought = () => open((close) => (
    <Modal title="Mark as bought?" ok="Mark bought" onClose={close}
      text={pr.lines.some((line) => !line.buy_url)
        ? "Use the available product links where provided. Source any item without a link manually, then record the purchase. The order number and amount paid are optional."
        : "Buy each item from its link first. The order number and the amount paid are optional."}
      onSubmit={async (fd) => {
        const amount = fd.get("amount_paid");
        if (amount !== "" && Number(amount) <= 0) {
          throw new Error("Amount paid must be above 0");
        }

        await post(`/purchase-requests/${pr.id}/bought`, {
          order_id: fd.get("order_id") || null,
          amount_paid: amount === "" ? null : Number(amount),
          tracking_number: fd.get("tracking_number") || null,
          note: fd.get("note") || null,
        });
        done("Marked bought");
      }}>
      <div className="grid">
        <Field name="order_id" label="Order number" />
        <Field name="amount_paid" label="Amount paid" type="number" min={0.01} step="0.01" value={pr.quoted_total ?? ""} />
        <Field name="tracking_number" label="Courier tracking number" hint="In the order details once it ships. You can add it later with Update delivery." wide />
        <Field name="note" label="Note" wide />
      </div>
    </Modal>
  ));

  const rejectOrCancel = (kind) => open((close) => (
    <Modal title={kind === "reject" ? `Reject ${pr.number}?` : `Cancel ${pr.number}?`} danger onClose={close}
      text="The items go back to the list so they can be requested again."
      ok={kind === "reject" ? "Reject" : "Cancel request"}
      onSubmit={async (fd) => {
        await post(`/purchase-requests/${pr.id}/${kind}`, { reason: fd.get("reason") || null });
        done(kind === "reject" ? "Rejected" : "Cancelled");
      }}>
      <Field name="reason" label="Reason" />
    </Modal>
  ));

  const openLines = pr.lines.filter((l) => l.available === null);

  const accept = () => open((close) => (
    <Modal title={`${pr.vendor_name}'s reply`} ok="Save reply" wide onClose={close}
      text="Use this when the vendor replies by phone or message. Tick what they can supply. Their price is optional; leave it empty to use the catalog price. You confirm the order after this."
      onSubmit={async (fd) => {
        const chosen = openLines.filter((l) => fd.get(`a_${l.id}`));
        const prices = {};

        for (const l of chosen) {
          const v = fd.get(`p_${l.id}`);
          if (v !== "" && !(Number(v) > 0)) {
            throw new Error(`Price for ${l.name} must be above 0, or leave it empty`);
          }
          if (v !== "") prices[l.id] = Number(v);
        }

        const out = await post(`/purchase-requests/${pr.id}/accept`, {
          line_ids: chosen.map((l) => l.id),
          prices,
          eta: fd.get("eta") || null,
          note: fd.get("note") || null,
        });

        done(out.status === "quote_review"
          ? "Reply saved. Confirm the order when you're ready."
          : "Saved. The vendor can't supply these.");
      }}>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Can supply</th>
              <th>Item</th>
              <th className="num">Catalog price</th>
              <th>Vendor's price each (optional)</th>
            </tr>
          </thead>
          <tbody>
            {openLines.map((l) => (
              <tr key={l.id}>
                <td>
                  <input type="checkbox" name={`a_${l.id}`} defaultChecked
                    aria-label={`${pr.vendor_name} can supply ${l.name}`}
                    style={{ width: 18, height: 18 }} />
                </td>
                <td>{l.name} × {qty(l.qty)}</td>
                <td className="num">{money(l.unit_price_estimate, cur)}</td>
                <td>
                  <input name={`p_${l.id}`} type="number" min="0.01" step="0.01"
                    placeholder={l.unit_price_estimate}
                    aria-label={`Vendor's price for ${l.name}`} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="grid" style={{ marginTop: 12 }}>
        <Field name="eta" label="Expected delivery" type="date" />
        <Field name="note" label="Note" />
      </div>
    </Modal>
  ));

  // Courier details are collected once, when a confirmed order is dispatched.
  // After dispatch, the tracking agent updates delivery automatically; staff keep
  // a simple manual fallback if the courier never sends a final delivery scan.
  const status = () => open((close) => (
    <Modal title={`Dispatch ${pr.number}`} ok="Save dispatch details" onClose={close}
      onSubmit={async (fd) => {
        const payload = formToObject(fd);
        if (payload.status === "dispatched" && !payload.tracking_number) {
          throw new Error("Enter the courier tracking number (AWB) to enable automatic tracking.");
        }
        await post(`/purchase-requests/${pr.id}/status`, payload);
        done("Dispatch details saved. The tracking agent can now monitor this shipment.");
      }}>
      <div className="grid">
        <Field name="status" label="Status"
          options={[
            ["confirmed", "No change (Confirmed)"],
            ["dispatched", "Dispatched"],
          ]}
          value="dispatched" wide />
        <Field name="carrier" label="Courier" value={pr.carrier} required />
        <Field name="tracking_number" label="Courier tracking number (AWB)" value={pr.tracking_number} required />
        <Field name="tracking_url" label="Tracking link (optional)" type="url" value={pr.tracking_url} wide />
        <Field name="eta" label="Expected delivery (optional)" type="date" value={pr.eta} />
        <Field name="note" label="Note" />
      </div>
    </Modal>
  ));

  const markDelivered = () => open((close) => (
    <Modal title={`Mark ${pr.number} as delivered?`}
      text={`This is a manual fallback if courier tracking has not reported delivery. ${
        pr.carrier ? `Courier: ${pr.carrier}. ` : ""
      }${pr.tracking_number ? `Tracking number: ${pr.tracking_number}.` : ""} Existing tracking details will be kept.`}
      ok="Mark delivered" onClose={close}
      onSubmit={async () => {
        await post(`/purchase-requests/${pr.id}/status`, {
          status: "delivered",
          note: "Marked delivered manually",
        });
        done("Marked delivered");
      }} />
  ));

  const install = () => open((close) => (
    <Modal title="Mark everything installed?"
      text="Confirms the items are set up at the property. Its checklist updates."
      ok="Mark installed" onClose={close}
      onSubmit={async () => {
        await post(`/purchase-requests/${pr.id}/status`, { status: "installed" });
        done("Marked installed");
      }} />
  ));

  const B = ({ onClick, children, kind = "ghost", disabled = false }) => (
    <button className={`btn ${kind} sm`} onClick={onClick} disabled={disabled}
      title={disabled ? "Only an admin can approve this" : undefined}>
      {children}
    </button>
  );

  const refreshTracking = () => run(async () => {
    const o = await post(`/purchase-requests/${pr.id}/track`);
    done(o.status !== pr.status
      ? `Now ${PR_LABEL[o.status].toLowerCase()}`
      : "Tracking updated");
  });

  const trackBtn = pr.tracking_number &&
    ["confirmed", "dispatched"].includes(pr.status) &&
    <B onClick={refreshTracking}>Refresh tracking</B>;

  const actions =
    staff &&
    !(inGroup && pr.status === "pending_approval") &&
    !(inGroup && directChoice && pr.status === "quote_review") &&
    !(directChoice && ["pending_approval", "quote_review"].includes(pr.status)) &&
    (online
      ? {
          approved: (
            <>
              {!hideMarkBought && <B kind="primary" onClick={bought}>Mark bought</B>}
              <B kind="danger" onClick={() => rejectOrCancel("cancel")}>Cancel</B>
            </>
          ),
          confirmed: (
            <>
              {trackBtn}
              <B kind="primary" onClick={status}>Update delivery</B>
              <B kind="danger" onClick={() => rejectOrCancel("cancel")}>Cancel</B>
            </>
          ),
          dispatched: (
            <>
              {trackBtn}
              <B kind="primary" onClick={markDelivered}>Mark delivered</B>
            </>
          ),
          delivered: <B kind="primary" onClick={install}>Mark installed</B>,
        }
      : {
          pending_approval: (
            <>
              <B kind="primary" disabled={needsAdmin} onClick={approve}>Approve</B>
              <B kind="danger" onClick={() => rejectOrCancel("reject")}>Reject</B>
            </>
          ),
          quote_review: (
            <>
              <B kind="primary" disabled={needsAdmin} onClick={confirm}>Confirm order</B>
              <B kind="danger" onClick={decline}>Decline</B>
            </>
          ),
          approved: (
            <>
              <B kind="primary" onClick={() => run(async () => {
                const o = await post(`/purchase-requests/${pr.id}/resend`, {});
                done(o.status === "sent"
                  ? "Vendor request sent successfully."
                  : "The request still could not be sent. Check the vendor contact and email/WhatsApp settings.");
              })}>
                Send request to vendor
              </B>
              {openLines.length > 0 && <B onClick={accept}>Record vendor's reply</B>}
              <B kind="danger" onClick={() => rejectOrCancel("cancel")}>Cancel</B>
            </>
          ),
          sent: (
            <>
              {openLines.length > 0 && <B onClick={accept}>Record vendor's reply</B>}
              <B kind="danger" onClick={() => rejectOrCancel("cancel")}>Cancel</B>
            </>
          ),
          confirmed: (
            <>
              {pr.channel === "online_store" && (
                <B onClick={() => run(async () => {
                  await post(`/purchase-requests/${pr.id}/refresh`);
                  done("Store status checked");
                })}>
                  Check store
                </B>
              )}
              {trackBtn}
              <B kind="primary" onClick={status}>Update delivery</B>
              <B kind="danger" onClick={() => rejectOrCancel("cancel")}>Cancel</B>
            </>
          ),
          dispatched: (
            <>
              {pr.channel === "online_store" && (
                <B onClick={() => run(async () => {
                  await post(`/purchase-requests/${pr.id}/refresh`);
                  done("Store status checked");
                })}>
                  Check store
                </B>
              )}
              {trackBtn}
              <B kind="primary" onClick={markDelivered}>Mark delivered</B>
            </>
          ),
          delivered: <B kind="primary" onClick={install}>Mark installed</B>,
        })?.[pr.status];

  return (
    <article className={`pr ${["pending_approval", "quote_review", "approved"].includes(pr.status) ? "attention" : ""}`}>
      <div className="pr-head">
        <div>
          <h3>{pr.number} · {pr.vendor_name}</h3>
          <div className="pr-meta">
            {online
              ? "Buy from the links below"
              : pr.channel === "online_store"
                ? "Online store"
                : <>To {pr.vendor_name}{(pr.vendor_email || pr.vendor_whatsapp) && ` (${[pr.vendor_email, pr.vendor_whatsapp].filter(Boolean).join(", ")})`} by {words(pr.channel)}</>}
            {pr.external_order_id && ` · Order ${pr.external_order_id}`}
            {pr.carrier && ` · ${pr.carrier}`}
            {pr.tracking_number && ` ${pr.tracking_number}`}
            {pr.tracking_url && <> · <a href={pr.tracking_url} target="_blank" rel="noopener noreferrer">Track</a></>}
            {pr.eta && ` · ETA ${pr.eta}`}
            {pr.approved_by && ` · Approved by ${pr.approved_by}`}
            {showProperty && <> · <Link to={`/properties/${pr.property_id}`}>View property</Link></>}
          </div>
          {pr.tracking_status && (
            <div className="track-line">
              {pr.tracking_status}
              {pr.tracking_checked_at && (
                <span className="muted">
                  {" "}· checked {new Date(pr.tracking_checked_at).toLocaleString(undefined, {
                    day: "numeric",
                    month: "short",
                    hour: "numeric",
                    minute: "2-digit",
                  })}
                </span>
              )}
            </div>
          )}
        </div>
        <PrChip status={pr.status} online={online} />
      </div>

      <AdminNote pr={pr} isAdmin={isAdmin} />

      {pr.rejection_reason && ["rejected", "cancelled"].includes(pr.status) && (
        <p className="muted">Reason: {pr.rejection_reason}</p>
      )}

      {["confirmed", "dispatched", "delivered", "installed"].includes(pr.status) && (
        <ol className="track">
          {TRACK.map(([k, l]) => (
            <li key={k} className={reached.has(k) ? "on" : ""}>
              <b>{l}</b>
              {reached.has(k) && when(at(k))}
            </li>
          ))}
        </ol>
      )}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Item</th>
              <th className="num">Qty</th>
              <th className="num">Catalog price</th>
              {quoted && <th className="num">{online ? "Online" : "Vendor's price"}</th>}
            </tr>
          </thead>
          <tbody>
            {pr.lines.map((l) => (
              <tr key={l.id}>
                <td>
                  {l.name}
                  <FlagChips flags={l.flags} />

                  {online && l.buy_url && (
                    <div>
                      <a href={l.buy_url} target="_blank" rel="noopener noreferrer" className="product">
                        {l.note || "View product"} on {l.buy_store || "the store"} <Icon name="external" size={12} />
                      </a>
                    </div>
                  )}

                  {!online && l.available === true && <> <span className="chip ok">Accepted</span></>}
                  {!online && l.available === null && pr.status === "sent" && <> <span className="chip wait">Waiting</span></>}
                  {l.available === false && (
                    <> <span className="chip bad">
                      {l.note === "Supplied by another vendor"
                        ? "Taken by another vendor"
                        : l.note === "Another supplier was chosen"
                          ? "Cheaper elsewhere"
                          : "Can't supply"}
                    </span></>
                  )}
                </td>
                <td className="num">{qty(l.qty)} {l.unit}</td>
                <td className="num">{money(l.qty * l.unit_price_estimate, cur)}</td>
                {quoted && (
                  <td className="num">
                    {l.unit_price_quoted !== null
                      ? money(l.qty * l.unit_price_quoted, cur)
                      : "—"}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <td><strong>Total</strong></td>
              <td />
              <td className="num"><strong>{money(pr.estimate_total, cur)}</strong></td>
              {quoted && <td className="num"><strong>{money(pr.quoted_total, cur)}</strong></td>}
            </tr>
          </tfoot>
        </table>
      </div>

      {pr.vendor_note && <p className="muted">Vendor: {pr.vendor_note}</p>}

      {["confirmed", "dispatched", "delivered", "installed"].includes(pr.status) && (
        <Shipments pr={pr} staff={staff} onChange={onChange} />
      )}

      <div className="pr-foot">
        {staff && pr.channel !== "online_store" && !online && pr.status !== "pending_approval" ? (
          <span className="link-row">
            Vendor link <code>{pr.vendor_link}</code>
            <button className="btn ghost sm"
              onClick={() => navigator.clipboard.writeText(pr.vendor_link)
                .then(() => toast("Link copied"), () => toast("Couldn't copy", "error"))}>
              Copy
            </button>
          </span>
        ) : <span />}
        <div className="pr-actions">{actions}</div>
      </div>

      <ApprovalHistory prId={pr.id} />

      <details className="events">
        <summary>History ({pr.events.length})</summary>
        <ol>
          {pr.events.map((e, i) => (
            <li key={i}>
              <strong>{words(e.status)}</strong> · {when(e.at)} · {e.actor}{e.note && ` · ${e.note}`}
            </li>
          ))}
        </ol>
      </details>

      {modal}
    </article>
  );
}
