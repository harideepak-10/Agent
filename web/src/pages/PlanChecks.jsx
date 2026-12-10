
import { useState } from "react";
import { del, get, post } from "../api";
import Icon from "../icons";
import { Field, Loading, Modal, money, qty, useLoad, useModal, useToast, when, words } from "../ui";

// ---------------------------------------------------------------- warning flags on items

const FLAGS = {
  price_high: ["Price high", "wait", "Online price is well above the usual price"],
  no_online_price: ["No online price", "", "No price was found online"],
  out_of_stock: ["Out of stock", "bad", "Out of stock where the agent looked"],
  duplicate: ["Possible duplicate", "bad", "Same kind of item is already ordered or listed twice"],
  not_on_checklist: ["Not on checklist", "wait", "Added by hand or by the AI; not a catalog item"],
};

/** Small warning chips for one item. Shows nothing when the item is clean. */
export function FlagChips({ flags }) {
  if (!flags?.length) return null;

  return (
    <span className="flags">
      {flags.map((f) => (
        <span
          key={f}
          className={`chip ${(FLAGS[f] || [])[1] || ""}`}
          title={(FLAGS[f] || [])[2]}
        >
          {(FLAGS[f] || [words(f)])[0]}
        </span>
      ))}
    </span>
  );
}

// ---------------------------------------------------------------- gap report

/** Show checklist issues only; don't display a success message when everything matches. */
export function GapReport({ prId, staff }) {
  const toast = useToast();
  const { data, error, reload } = useLoad(
    () => get(`/purchase-requests/${prId}/gaps`),
    [prId]
  );
  const [busy, setBusy] = useState(false);

  if (!data) {
    return error
      ? null
      : <div className="gap muted">Checking the plan against the checklist…</div>;
  }

  const save = async () => {
    setBusy(true);

    try {
      await post(`/purchase-requests/${prId}/gap-check`);
      toast("Check saved on the plan");
      reload();
    } catch (e) {
      toast(e.message, "error");
    }

    setBusy(false);
  };

  const n = data.missing.length + data.duplicates.length;

  const hasDetails =
    n > 0 ||
    data.blocks_approval ||
    data.not_on_checklist?.length > 0 ||
    data.decor_to_pick?.length > 0;

  // Nothing to report: don't show a success message or an empty box.
  if (!hasDetails) return null;

  return (
    <div className={`gap ${data.blocks_approval ? "block" : "warn"}`}>
      {(n > 0 || data.blocks_approval) && (
        <div className="gap-head">
          <strong>
            <Icon name="alert" size={16} />
            {n > 0
              ? `${n} issue${n === 1 ? "" : "s"} to review`
              : "Review required"}
          </strong>

          {staff && (
            <button
              className="btn ghost sm"
              disabled={busy}
              onClick={save}
            >
              {busy ? "Saving…" : "Check again and save"}
            </button>
          )}
        </div>
      )}

      {data.blocks_approval && (
        <p className="gap-block">{data.blocks_approval}</p>
      )}

      {data.missing.length > 0 && (
        <div>
          <b>Not on any order yet</b>
          <ul>
            {data.missing.map((m) => (
              <li key={m.item}>
                {m.item} × {qty(m.qty)}
                {m.store && (
                  <span className="muted"> · {m.store}</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {data.duplicates.length > 0 && (
        <div>
          <b>Possible duplicates</b>
          <ul>
            {data.duplicates.map((d, i) => (
              <li key={i}>
                {d.item}
                <span className="muted"> · {d.reason}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {data.not_on_checklist?.length > 0 && (
        <div>
          <b>Not on the checklist</b>
          <ul>
            {data.not_on_checklist.map((x) => (
              <li key={x}>{x}</li>
            ))}
          </ul>
        </div>
      )}

      {data.decor_to_pick?.length > 0 && (
        <details>
          <summary>
            Decor to pick by hand ({data.decor_to_pick.length})
          </summary>
          <ul>
            {data.decor_to_pick.map((x) => (
              <li key={x.item}>{x.item}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- approval history

function ApprovalRows({ prId }) {
  const { data, error, reload } = useLoad(
    () => get(`/purchase-requests/${prId}/approvals`),
    [prId]
  );

  if (!data) return <Loading error={error} retry={reload} />;
  if (!data.length) return <p className="muted">No decisions yet.</p>;

  return (
    <ol className="approvals">
      {data.map((a) => (
        <li key={a.id}>
          <span
            className={`chip ${
              a.decision === "approved"
                ? "ok"
                : a.decision === "escalated"
                  ? "wait"
                  : "bad"
            }`}
          >
            {words(a.decision)}
          </span>
          {" "}
          <strong>{a.by}</strong> · {words(a.step)} · {when(a.at)}
          {a.amount != null && (
            <> · {money(a.amount, a.currency || undefined)}</>
          )}
          {a.request && (
            <span className="muted"> · {a.request}</span>
          )}
          {a.reason && (
            <div className="muted">"{a.reason}"</div>
          )}
        </li>
      ))}
    </ol>
  );
}

/** Who approved, rejected or cancelled this plan, and why. Loaded when opened. */
export function ApprovalHistory({ prId }) {
  const [shown, setShown] = useState(false);

  return (
    <details
      className="events"
      onToggle={(e) => setShown(e.currentTarget.open)}
    >
      <summary>Approval history</summary>
      {shown && <ApprovalRows prId={prId} />}
    </details>
  );
}

/** A banner for plans over the admin limit. */
export function AdminNote({ pr, isAdmin }) {
  if (!pr.requires_admin || pr.status !== "pending_approval") return null;

  return (
    <p className={`gap-note ${isAdmin ? "" : "block"}`}>
      <Icon name="key" size={14} />
      {" "}
      {isAdmin
        ? "This plan is above the approval limit. As an admin you can approve it."
        : "This plan is above the approval limit. Only an admin can approve it."}
    </p>
  );
}

// ---------------------------------------------------------------- shipments

const SHIP_CHIP = {
  delivered: "ok",
  dispatched: "move",
  exception: "bad",
  pending: "",
};

const COVER_CHIP = {
  delivered: ["Arrived", "ok"],
  short: ["Short", "bad"],
  shipped: ["On the way", "move"],
  partly_shipped: ["Partly shipped", "wait"],
  not_shipped: ["Not shipped", ""],
};

/** Packages for one order: add a package, refresh the courier, count what arrived. */
export function Shipments({ pr, staff, onChange }) {
  const toast = useToast();
  const [modal, open] = useModal();

  const { data, error, reload } = useLoad(
    () => get(`/purchase-requests/${pr.id}/delivery`),
    [pr.id, pr.status, pr.updated_at]
  );

  if (!data) return <Loading error={error} retry={reload} />;

  const changed = () => {
    reload();
    onChange?.();
  };

  const run = async (fn, msg) => {
    try {
      await fn();
      if (msg) toast(msg);
      changed();
    } catch (e) {
      toast(e.message, "error");
    }
  };

  const add = () => open((close) => (
    <Modal
      title="Add a package"
      ok="Add package"
      wide
      onClose={close}
      text="Add the courier's tracking number. Leave the quantities empty if everything not yet shipped is in this package."
      onSubmit={async (fd) => {
        const items = data.lines
          .map((l) => ({
            line_id: l.line_id,
            qty: Number(fd.get(`q_${l.line_id}`)),
          }))
          .filter((x) => x.qty > 0);

        await post(`/purchase-requests/${pr.id}/shipments`, {
          tracking_number: fd.get("tracking_number") || null,
          carrier: fd.get("carrier") || null,
          tracking_url: fd.get("tracking_url") || null,
          note: fd.get("note") || null,
          items: items.length ? items : null,
        });

        toast("Package added");
        changed();
      }}
    >
      <div className="grid">
        <Field name="tracking_number" label="Tracking number" />
        <Field name="carrier" label="Courier" />
        <Field name="tracking_url" label="Tracking link" type="url" wide />
      </div>

      {data.lines.length > 0 && (
        <div className="table-wrap" style={{ marginTop: 12 }}>
          <table>
            <thead>
              <tr>
                <th>Item</th>
                <th className="num">Ordered</th>
                <th className="num">Already in packages</th>
                <th>In this package</th>
              </tr>
            </thead>
            <tbody>
              {data.lines.map((l) => (
                <tr key={l.line_id}>
                  <td>{l.item}</td>
                  <td className="num">{qty(l.ordered)}</td>
                  <td className="num">{qty(l.shipped)}</td>
                  <td>
                    <input
                      name={`q_${l.line_id}`}
                      type="number"
                      min="0"
                      step="any"
                      placeholder="0"
                      aria-label={`Quantity of ${l.item} in this package`}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="grid" style={{ marginTop: 12 }}>
        <Field name="note" label="Note" wide />
      </div>
    </Modal>
  ));

  const count = (sh) => open((close) => (
    <Modal
      title="Count what arrived"
      ok="Save count"
      wide
      onClose={close}
      text="Open the package and enter how many of each item you counted."
      onSubmit={async (fd) => {
        const res = await post(`/shipments/${sh.id}/receive`, {
          items: sh.items.map((i) => ({
            line_id: i.line_id,
            received_qty: Number(fd.get(`r_${i.line_id}`)),
            note: fd.get(`n_${i.line_id}`) || null,
          })),
        });

        toast(
          res?.short?.length
            ? "Saved. Some items were short."
            : "Package counted"
        );
        changed();
      }}
    >
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Item</th>
              <th className="num">Expected</th>
              <th>Counted</th>
              <th>Note</th>
            </tr>
          </thead>
          <tbody>
            {sh.items.map((i) => (
              <tr key={i.id}>
                <td>{i.name}</td>
                <td className="num">{qty(i.qty)}</td>
                <td>
                  <input
                    name={`r_${i.line_id}`}
                    type="number"
                    min="0"
                    max={i.qty}
                    step="any"
                    required
                    defaultValue={i.received_qty ?? i.qty}
                    aria-label={`Counted ${i.name}`}
                  />
                </td>
                <td>
                  <input
                    name={`n_${i.line_id}`}
                    defaultValue={i.note || ""}
                    placeholder="e.g. one cracked"
                    aria-label={`Note for ${i.name}`}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Modal>
  ));

  const remove = (sh) => open((close) => (
    <Modal
      title="Remove this package?"
      danger
      ok="Remove"
      onClose={close}
      text="Its items go back to not shipped."
      onSubmit={async () => {
        await del(`/shipments/${sh.id}`);
        toast("Package removed");
        changed();
      }}
    />
  ));

  const open_ = ["confirmed", "dispatched"].includes(pr.status);

  return (
    <div className="ship">
      <div className="ship-head">
        <strong>
          <Icon name="truck" size={16} />
          {" "}
          Packages {data.shipments.length ? `(${data.shipments.length})` : ""}
        </strong>

        {staff && open_ && (
          <span className="pr-actions">
            {data.shipments.some((s) => s.status !== "delivered") && (
              <button
                className="btn ghost sm"
                onClick={() =>
                  run(
                    () => post(`/purchase-requests/${pr.id}/shipments/refresh`),
                    "Courier checked"
                  )
                }
              >
                Refresh tracking
              </button>
            )}
            <button className="btn ghost sm" onClick={add}>
              Add package
            </button>
          </span>
        )}
      </div>

      {data.short_items.length > 0 && (
        <p className="gap-note block">
          <Icon name="alert" size={14} />
          {" "}
          Short on arrival: {data.short_items.join(", ")}
        </p>
      )}

      {data.shipments.length === 0 && (
        <p className="muted">
          No packages recorded yet. Add one when the courier sends a tracking number.
        </p>
      )}

      {data.shipments.map((sh) => (
        <div key={sh.id} className="ship-row">
          <div>
            <span className={`chip ${SHIP_CHIP[sh.status] || ""}`}>
              {words(sh.status)}
            </span>
            {" "}
            {sh.carrier && <strong>{sh.carrier} </strong>}

            {sh.tracking_number &&
              (sh.tracking_url ? (
                <a
                  href={sh.tracking_url}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {sh.tracking_number}
                </a>
              ) : (
                sh.tracking_number
              ))}

            {sh.eta && (
              <span className="muted"> · ETA {sh.eta}</span>
            )}

            {sh.tracking_status && (
              <div className="muted">{sh.tracking_status}</div>
            )}

            <div className="muted">
              {sh.items
                .map(
                  (i) =>
                    `${i.name} × ${qty(i.qty)}${
                      i.received_qty != null
                        ? ` (counted ${qty(i.received_qty)})`
                        : ""
                    }`
                )
                .join(" · ")}
            </div>
          </div>

          {staff && (
            <span className="pr-actions">
              {sh.items.length > 0 &&
                ["dispatched", "delivered"].includes(sh.status) && (
                  <button
                    className="btn ghost sm"
                    onClick={() => count(sh)}
                  >
                    {sh.items.some((i) => i.received_qty != null)
                      ? "Recount"
                      : "Count arrival"}
                  </button>
                )}

              {sh.status !== "delivered" && (
                <button
                  className="btn ghost sm"
                  onClick={() => remove(sh)}
                  aria-label="Remove package"
                >
                  <Icon name="trash" size={14} />
                </button>
              )}
            </span>
          )}
        </div>
      ))}

      {data.lines.length > 0 && data.shipments.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Item</th>
                <th className="num">Ordered</th>
                <th className="num">Arrived</th>
                <th className="num">Waiting for</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {data.lines.map((l) => {
                const [label, cls] = COVER_CHIP[l.state] || [
                  words(l.state),
                  "",
                ];

                return (
                  <tr key={l.line_id}>
                    <td>{l.item}</td>
                    <td className="num">{qty(l.ordered)}</td>
                    <td className="num">{qty(l.delivered)}</td>
                    <td className="num">{qty(l.outstanding)}</td>
                    <td>
                      <span className={`chip ${cls}`}>{label}</span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {modal}
    </div>
  );
}
