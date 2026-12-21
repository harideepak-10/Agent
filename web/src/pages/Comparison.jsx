
import { get, post } from "../api";
import { STAFF, useAuth } from "../auth";
import Icon from "../icons";
import { useState } from "react";
import { Field, Loading, Modal, money, qty, useLoad, useModal, useToast } from "../ui";
import PrCard from "./PrCard";
import { AdminNote, ApprovalHistory, FlagChips } from "./PlanChecks";

const CLOSED = ["cancelled", "rejected"];

/** One buying plan: select a vendor or a specific online marketplace for each item. */
export default function Comparison({ prs, onChange }) {
  const { can } = useAuth();
  const staff = can(...STAFF);
  const isAdmin = can("admin");
  const toast = useToast();
  const [modal, open] = useModal();
  const first = prs[0];

  const { data: loaded, error, reload } = useLoad(async () => {
    const plan = await get(`/purchase-requests/${first.id}/plan`);
    const members = await Promise.all(
      plan.vendors.map((v) => get(`/purchase-requests/${v.request_id}`))
    );
    return { plan, members };
  }, [first.id, prs.map((p) => p.status).join()]);

  const refresh = () => {
    reload();
    onChange?.();
  };

  if (!loaded) {
    return <div className="pr"><Loading error={error} retry={reload} /></div>;
  }

  const { plan, members } = loaded;
  const cur = plan.currency;

  const pending = members.filter((p) => p.status === "pending_approval");
  const vendorPrs = members.filter((p) => !p.buy_online);
  const onlinePr = members.find((p) => p.buy_online && !CLOSED.includes(p.status));
  const vendorNames = vendorPrs.map((p) => p.vendor_name);
  const bestPrice = vendorPrs.some((p) => p.pricing === "best_price");

  // New best-price flow goes directly to Decide, including pending draft requests.
  if (bestPrice && plan.deciding) {
    return (
      <Decide
        plan={plan}
        first={first}
        onDone={refresh}
        reload={reload}
      />
    );
  }

  // Legacy first_accept approval flow.
  const approve = () => open((close) => (
    <Modal
      title="Approve this buying plan?"
      ok="Approve"
      onClose={close}
      text="The agent checks online shops first. Items available online at the same or a lower price can be bought online. Other items are sent to the available vendors."
      onSubmit={async () => {
        toast("Checking online prices… this can take up to a minute");
        await post(`/purchase-requests/${pending[0].id}/approve`, {});
        toast("Approved");
        refresh();
      }}
    >
      <div className="approve-lines">
        {plan.rows.map((r) => (
          <div key={r.name}>
            <span>{r.name} × {qty(r.qty)}</span>
            <span>{money(r.qty * r.estimate, cur)}</span>
          </div>
        ))}
        <div className="total">
          <span>Total at catalog prices</span>
          <span>{money(plan.estimate_total, cur)}</span>
        </div>
      </div>
    </Modal>
  ));

  const rejectAll = () => open((close) => (
    <Modal
      title="Reject this buying plan?"
      danger
      ok="Reject"
      onClose={close}
      text="Nothing is sent. The items go back to the list."
      onSubmit={async (fd) => {
        await post(`/purchase-requests/${pending[0].id}/reject`, {
          reason: fd.get("reason") || null,
        });
        toast("Rejected");
        refresh();
      }}
    >
      <Field name="reason" label="Reason" />
    </Modal>
  ));

  const route = (r) => {
    if (r.state === "draft") {
      return r.cheaper_online
        ? <span className="chip ok">Online</span>
        : <span className="muted">{vendorNames.length ? "Vendors" : "No vendor"}</span>;
    }
    if (r.state === "to_buy") return <span className="chip bad">Buy online</span>;
    if (r.state === "bought") {
      return <span className="chip move">{r.source.replace(" (online)", "")} · bought</span>;
    }
    if (r.state === "ordered") return <span className="chip ok">{r.source}</span>;
    if (r.state === "accepted") {
      return (
        <span className="chip wait">
          {r.source} accepted{r.price !== r.estimate ? ` at ${money(r.price, cur)}` : ""}. Confirm it
        </span>
      );
    }
    if (r.state === "waiting") {
      return (
        <span className="chip wait">
          Waiting for a vendor{r.declined_by.length ? ` (${r.declined_by.join(", ")} can't)` : ""}
        </span>
      );
    }
    return <span className="chip bad">Nobody had it. Back on the list</span>;
  };

  // An approved online request is not still awaiting approval. It is waiting
  // for the team to complete the purchase using the "Mark bought" action.
  const status = pending.length
    ? <span className="chip wait">Waiting for approval</span>
    : onlinePr?.status === "approved"
      ? <span className="chip wait">Waiting to be bought</span>
      : plan.rows.some((r) => r.state === "accepted")
        ? <span className="chip wait">Confirm vendor orders</span>
        : plan.rows.every((r) => ["ordered", "bought"].includes(r.state))
          ? <span className="chip done">All ordered</span>
          : <span className="chip">In progress</span>;

  return (
    <article
      className={`pr plan ${
        pending.length ||
        onlinePr?.status === "approved" ||
        vendorPrs.some((p) => p.status === "quote_review")
          ? "attention"
          : ""
      }`}
    >
      <div className="pr-head">
        <div>
          <h3>
            Buying plan · {plan.rows.length} item{plan.rows.length === 1 ? "" : "s"}
          </h3>
          <div className="pr-meta">
            {vendorNames.length ? `Vendors: ${vendorNames.join(", ")}` : "No vendor in this city"}
            {plan.online_saving > 0 && ` · ${money(plan.online_saving, cur)} saved online`}
            {plan.waiting_for.length > 0 && ` · waiting for ${plan.waiting_for.join(", ")}`}
          </div>
        </div>
        {status}
      </div>

      {pending.length > 0 && (
        <AdminNote pr={pending[0]} isAdmin={isAdmin} />
      )}

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Item</th>
              <th className="num">Qty</th>
              <th className="num">Catalog price</th>
              <th className="num">Online</th>
              <th>Buying from</th>
            </tr>
          </thead>
          <tbody>
            {plan.rows.map((r) => (
              <tr key={r.name}>
                <td>
                  {r.name}
                  <FlagChips flags={r.flags} />
                </td>
                <td className="num">{qty(r.qty)} {r.unit}</td>
                <td className="num">{money(r.estimate, cur)}</td>
                <td className={`num ${r.cheaper_online ? "best" : ""}`}>
                  <OnlinePrices row={r} checked={plan.online_checked_at} cur={cur} />
                </td>
                <td className="src">{route(r)}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <td><strong>Total</strong></td>
              <td />
              <td className="num">
                <strong>{money(plan.estimate_total, cur)}</strong>
              </td>
              <td />
              <td />
            </tr>
          </tfoot>
        </table>
      </div>

      <p className="muted">
        Prices are per unit. Green indicates an online price at or below the catalog price.
        {plan.sites?.length > 0 && ` Shops checked: ${plan.sites.join(", ")}.`}
      </p>

      {staff && pending.length > 0 && !bestPrice && (
        <div className="pr-actions" style={{ marginTop: 12 }}>
          <button
            className="btn primary sm"
            onClick={approve}
            disabled={pending.some((p) => p.requires_admin) && !isAdmin}
            title={
              pending.some((p) => p.requires_admin) && !isAdmin
                ? "Only an admin can approve this plan"
                : undefined
            }
          >
            Approve
          </button>
          <button className="btn danger sm" onClick={rejectAll}>
            Reject
          </button>
        </div>
      )}

      {onlinePr && onlinePr.status !== "pending_approval" && (
        <div style={{ marginTop: 14 }}>
          <h3 style={{ marginBottom: 8 }}>Buy online</h3>
          <PrCard pr={onlinePr} onChange={refresh} inGroup />
        </div>
      )}

      {vendorPrs
        .filter((p) =>
          ["quote_review", "confirmed", "dispatched", "delivered", "installed"].includes(p.status)
        )
        .map((p) => (
          <div key={p.id} style={{ marginTop: 14 }}>
            <h3 style={{ marginBottom: 8 }}>
              {p.status === "quote_review"
                ? `${p.vendor_name} accepted. Confirm the order`
                : `Order with ${p.vendor_name}`}
            </h3>
            <PrCard pr={p} onChange={refresh} inGroup />
          </div>
        ))}

      {!pending.length &&
        vendorPrs.some(
          (p) =>
            !["quote_review", "confirmed", "dispatched", "delivered", "installed"].includes(p.status)
        ) && (
          <details className="events" style={{ marginTop: 14 }}>
            <summary>
              Requests to vendors (
              {vendorPrs.filter(
                (p) =>
                  !["quote_review", "confirmed", "dispatched", "delivered", "installed"].includes(
                    p.status
                  )
              ).length}
              )
            </summary>
            <div style={{ marginTop: 10 }}>
              {vendorPrs
                .filter(
                  (p) =>
                    !["quote_review", "confirmed", "dispatched", "delivered", "installed"].includes(
                      p.status
                    )
                )
                .map((p) => (
                  <PrCard key={p.id} pr={p} onChange={refresh} inGroup />
                ))}
            </div>
          </details>
        )}

      <ApprovalHistory prId={first.id} />
      {modal}
    </article>
  );
}

/** Show each marketplace's online price for an item. */
function OnlinePrices({ row, checked, cur }) {
  const all = row.online_all?.length
    ? row.online_all
    : row.online
      ? [row.online]
      : [];

  if (!all.length) {
    return <span className="muted">{checked ? "Not found" : "—"}</span>;
  }

  return (
    <span className="online-prices">
      {all.map((x, i) => (
        <span key={x.store + i} className={i ? "alt" : ""}>
          <b>
            {money(x.price, cur)} <span className="muted">{x.store}</span>
          </b>
          {x.url ? (
            <a
              href={x.url}
              target="_blank"
              rel="noopener noreferrer"
              className="product"
            >
              {x.title || "View product"} <Icon name="external" size={12} />
            </a>
          ) : (
            x.title && <span className="product">{x.title}</span>
          )}
        </span>
      ))}
    </span>
  );
}

const when = (iso) =>
  new Date(iso).toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    hour: "numeric",
    minute: "2-digit",
  });

/** Choose a specific vendor or online marketplace for each item. */
function Decide({ plan, first, onDone, reload }) {
  const { can } = useAuth();
  const staff = can(...STAFF);
  const toast = useToast();
  const [modal, open] = useModal();
  const [choice, setChoice] = useState({});
  const cur = plan.currency;

  const cols = plan.vendor_columns.filter(
    (v) =>
      !["cancelled", "rejected"].includes(v.status) ||
      plan.offers.some((o) =>
        o.offers.some((x) => x.request_id === v.request_id && x.state === "cant")
      )
  );

  // Build a unique list of marketplace choices for each product.
  const marketplacesOf = (o) => {
    const all = o.online_all?.length
      ? o.online_all
      : o.online
        ? [o.online]
        : [];

    const seen = new Set();

    return all.filter((x) => {
      const store = String(x.store || "").trim();
      if (!store || seen.has(store.toLowerCase())) return false;
      seen.add(store.toLowerCase());
      return true;
    });
  };

  const pickOf = (o) => {
    if (choice[o.key] !== undefined) return choice[o.key];

    if (o.recommended === "online") {
      const firstMarketplace = marketplacesOf(o)[0];
      return firstMarketplace ? `online:${firstMarketplace.store}` : "none";
    }

    return o.recommended || "none";
  };

  // Use the actual selected supplier quote or marketplace price.
  const priceOf = (o, selected) => {
    if (selected === "none") return null;

    if (selected.startsWith("online:")) {
      const store = selected.slice("online:".length);
      const marketplace = marketplacesOf(o).find((x) => x.store === store);
      return marketplace?.price ?? o.estimate;
    }

    const offer = o.offers.find(
      (x) => String(x.request_id) === selected && x.state === "price"
    );
    return offer?.price ?? o.estimate;
  };

  const nameOf = (selected) => {
    if (selected === "none") return "Don't buy now";

    if (selected.startsWith("online:")) {
      return selected.slice("online:".length);
    }

    return (
      plan.vendor_columns.find((v) => String(v.request_id) === selected)?.vendor ||
      "Selected vendor"
    );
  };

  const total = plan.offers.reduce(
    (sum, o) => sum + (priceOf(o, pickOf(o)) ?? 0) * o.qty,
    0
  );

  const waiting = plan.vendor_columns
    .filter((v) => ["sent", "approved"].includes(v.status))
    .map((v) => v.vendor);

  const confirm = () =>
    open((close) => (
      <Modal
        title="Confirm who supplies what?"
        ok="Confirm plan"
        onClose={close}
        text={
          (waiting.length
            ? `${waiting.join(", ")} haven't replied yet; their requests will be closed. `
            : "") +
          "The selected vendors will receive their orders. Items selected from online marketplaces will be added to your Buy online list."
        }
        onSubmit={async () => {
          await post(`/purchase-requests/${first.id}/decide`, {
            choices: Object.fromEntries(
              plan.offers.map((o) => [o.key, pickOf(o)])
            ),
          });
          toast("Plan confirmed");
          onDone();
        }}
      >
        <div className="approve-lines">
          {plan.offers.map((o) => {
            const selected = pickOf(o);
            const price = priceOf(o, selected);

            return (
              <div key={o.key}>
                <span>
                  {o.name} × {qty(o.qty)}: <strong>{nameOf(selected)}</strong>
                </span>
                <span>
                  {price != null ? money(price * o.qty, cur) : "—"}
                </span>
              </div>
            );
          })}
          <div className="total">
            <span>Total at selected prices</span>
            <span>{money(total, cur)}</span>
          </div>
        </div>
      </Modal>
    ));

  const checkOnline = async () => {
    toast("Checking online prices… this can take up to a minute");

    try {
      await post(`/purchase-requests/${first.id}/online-prices`);
      toast("Online prices updated");
      reload();
    } catch (e) {
      toast(e.message, "error");
    }
  };

  // Separate from Confirm selections: this sends only the selected vendor's
  // existing request. Online marketplace choices remain independent.
  const sendVendorRequest = (vendor) => open((close) => (
    <Modal
      title={`Send request to ${vendor.vendor}?`}
      ok="Send request"
      onClose={close}
      text={`This sends the items in ${vendor.number} directly to ${vendor.vendor}. It does not approve or confirm the other items in this buying plan.`}
      onSubmit={async () => {
        const result = await post(
          `/purchase-requests/${vendor.request_id}/send-vendor`,
          {}
        );
        if (result.status !== "sent") {
          throw new Error("The vendor request was not sent. Check the vendor contact details and communication settings.");
        }
        toast(`Request sent to ${vendor.vendor}`);
        onDone();
      }}
    />
  ));

  return (
    <article className="pr plan attention">
      <div className="pr-head">
        <div>
          <h3>
            Decide · {plan.offers.length} item{plan.offers.length === 1 ? "" : "s"}
          </h3>
          <div className="pr-meta">
            {plan.ready
              ? "Ready to choose suppliers and marketplaces."
              : `Waiting for ${waiting.join(", ")}${
                  plan.reply_by ? `, replies due by ${when(plan.reply_by)}` : ""
                }`}
          </div>
        </div>
        <span className={`chip ${plan.ready ? "ok" : "wait"}`}>
          {plan.ready ? "Ready to decide" : "Collecting prices"}
        </span>
      </div>

      <div className="table-wrap">
        <table className="cmp">
          <thead>
            <tr>
              <th>Item</th>
              <th className="num">Catalog</th>
              {cols.map((v) => (
                <th key={v.request_id} className="num">{v.vendor}</th>
              ))}
              <th className="num">Online prices</th>
              <th>Buy from</th>
            </tr>
          </thead>
          <tbody>
            {plan.offers.map((o) => {
              const selected = pickOf(o);
              const marketplaces = marketplacesOf(o);

              return (
                <tr key={o.key}>
                  <td>
                    {o.name}
                    <div className="muted">
                      {qty(o.qty)} {o.unit}
                    </div>
                  </td>

                  <td className="num">{money(o.estimate, cur)}</td>

                  {cols.map((v) => {
                    const offer = o.offers.find(
                      (x) => x.request_id === v.request_id
                    );

                    return (
                      <td
                        key={v.request_id}
                        className={`num ${
                          selected === String(v.request_id) ? "best" : ""
                        }`}
                      >
                        {!offer
                          ? "—"
                          : offer.state === "price"
                            ? (
                              <>
                                {money(offer.price, cur)}
                                {offer.price > o.estimate && (
                                  <div className="muted">Above catalog</div>
                                )}
                              </>
                            )
                            : (
                              <span className="muted">
                                {offer.state === "cant"
                                  ? "Can't supply"
                                  : offer.state === "waiting"
                                    ? "Waiting"
                                    : "—"}
                              </span>
                            )}
                      </td>
                    );
                  })}

                  <td className="num">
                    <OnlinePrices
                      row={o}
                      checked={plan.online_checked_at}
                      cur={cur}
                    />
                  </td>

                  <td>
                    {staff ? (
                      <select
                        value={selected}
                        aria-label={`Buy ${o.name} from`}
                        onChange={(e) =>
                          setChoice((current) => ({
                            ...current,
                            [o.key]: e.target.value,
                          }))
                        }
                      >
                        {Object.keys(o.vendors || {}).map((id) => (
                          <option key={id} value={id}>
                            {nameOf(id)} · {money(priceOf(o, id), cur)}
                          </option>
                        ))}

                        {marketplaces.map((marketplace) => (
                          <option
                            key={marketplace.store}
                            value={`online:${marketplace.store}`}
                          >
                            {marketplace.store} · {money(marketplace.price, cur)}
                          </option>
                        ))}

                        <option value="none">Don't buy now</option>
                      </select>
                    ) : (
                      nameOf(selected)
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>

          <tfoot>
            <tr>
              <td><strong>Total</strong></td>
              <td className="num">
                <strong>{money(plan.estimate_total, cur)}</strong>
              </td>
              {cols.map((v) => <td key={v.request_id} />)}
              <td />
              <td><strong>{money(total, cur)}</strong></td>
            </tr>
          </tfoot>
        </table>
      </div>

      <p className="muted">
        Choose a vendor or a specific online marketplace for each item.
        Vendor selections use the vendor's accepted price (or catalog price when no quote is provided).
        Online selections use the selected marketplace's displayed price.
      </p>

      {staff && (
        <div className="pr-actions" style={{ marginTop: 12 }}>
          <button className="btn primary sm" onClick={confirm}>
            Confirm selections
          </button>
          <button className="btn ghost sm" onClick={checkOnline}>
            Check online prices again
          </button>
        </div>
      )}

      {staff && cols.some((vendor) => !vendor.buy_online) && (
        <section className="panel" style={{ marginTop: 14 }}>
          <strong>Send a separate request to a vendor</strong>
          <p className="muted" style={{ margin: "4px 0 10px" }}>
            This sends that vendor's request directly. It does not block or change the online marketplace selections above.
          </p>
          <div className="pr-actions">
            {cols.filter((vendor) => !vendor.buy_online).map((vendor) => (
              vendor.status === "sent" ? (
                <span className="chip wait" key={vendor.request_id}>
                  {vendor.vendor}: awaiting response
                </span>
              ) : vendor.status === "pending_approval" ? (
                <button
                  className="btn secondary sm"
                  key={vendor.request_id}
                  onClick={() => sendVendorRequest(vendor)}
                >
                  Send request to {vendor.vendor}
                </button>
              ) : null
            ))}
          </div>
        </section>
      )}

      {modal}
    </article>
  );
}

/** Split a list of requests into buying plans and single requests. */
export function groupRequests(prs) {
  const groups = new Map();

  for (const p of prs) {
    const key = p.group_id || `single-${p.id}`;

    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(p);
  }

  return [...groups.values()].map((list) =>
    list[0].group_size > 1 || list[0].buy_online
      ? { kind: "group", prs: list }
      : { kind: "single", pr: list[0] }
  );
}
