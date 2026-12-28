
import { get, post } from "../api";
import { approvedAmazonProduct, approvedAmazonReview, cartSelection, isAmazonStore, missingMarketplaces } from "../amazonReview";
import { STAFF, useAuth } from "../auth";
import { decisionPayload, marketplaceChoices, selectedMarketplace } from "../purchaseSelection";
import Icon from "../icons";
import { useEffect, useRef, useState } from "react";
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

  const { data: loaded, error, loading, reload } = useLoad(async () => {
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

  if (!loaded || loading) {
    return <div className="pr"><Loading error={error} retry={reload} /></div>;
  }

  const { plan, members } = loaded;
  const cur = plan.currency;

  const pending = members.filter((p) => p.status === "pending_approval");
  const vendorPrs = members.filter(
    (p) => !p.buy_online && p.channel !== "online_store"
  );
  const onlinePrs = members.filter((p) => p.buy_online && !CLOSED.includes(p.status));
  const onlinePr = onlinePrs.find((p) => p.status === "approved") || onlinePrs[0];
  const vendorNames = vendorPrs.map((p) => p.vendor_name);
  // A no-local-vendor plan uses a hidden online-store placeholder to retain
  // the approval and comparison lifecycle, not as a real vendor option.
  const bestPrice = members.some(
    (p) => !p.buy_online && p.pricing === "best_price"
  );

  // New best-price flow goes directly to Decide, including pending draft requests.
  const noLocalVendorPlan = bestPrice && vendorPrs.length === 0;

  const repriceIndia = (p) => open((close) => (
    <Modal
      title="Search Indian marketplace prices?"
      ok="Search India prices"
      onClose={close}
      text={`Only continue if none of these items has already been purchased. The agent will search for fresh INR prices and create a new buying plan with the same products and quantities. This ${p.currency} plan will be closed only after the search succeeds. You must confirm the new listings before preparing the cart.`}
      onSubmit={async () => {
        toast("Searching Indian marketplaces… this can take up to a minute");
        await post(`/purchase-requests/${p.id}/recompare-india`, {});
        toast("India prices ready. Review and confirm the new buying plan.");
        close();
        refresh();
      }}
    />
  ));
  const foreignDraft = plan.india_pilot && cur !== "INR" && pending.length > 0 &&
    members.filter(p => !CLOSED.includes(p.status)).every(p => p.status === "pending_approval" && !p.buy_online && !p.sent_at);

  if (foreignDraft) {
    return <article className="pr plan attention">
      <h3>India price comparison required</h3>
      <p className="muted">This draft uses {cur}. Search fresh Indian marketplace prices before confirming. No old prices will be converted or reused.</p>
      <div className="approve-lines">{plan.rows.map(r => <div key={r.name}><span>{r.name} × {qty(r.qty)}</span><span>{money(r.qty * r.estimate, cur)}</span></div>)}</div>
      {staff && <div className="pr-actions"><button className="btn primary sm" onClick={() => repriceIndia(pending[0])}>Search India prices</button></div>}
      {modal}
    </article>;
  }

  if (bestPrice && plan.deciding && (!noLocalVendorPlan || pending.length === 0 || plan.india_reference_prices)) {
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
    if (r.state === "partially_bought") {
      return <span className="chip wait">{qty(r.bought_qty)} bought · {qty(r.pending_qty)} pending</span>;
    }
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
  const amazonReviewActive = staff && !pending.length && onlinePrs.some(p => p.status === "approved" && p.lines.some(isAmazonLine));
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
      {!amazonReviewActive && <>
      <div className="pr-head">
        <div>
          <h3>
            Buying plan · {plan.rows.length} item{plan.rows.length === 1 ? "" : "s"}
          </h3>
          <div className="pr-meta">
            {vendorNames.length ? `Vendors: ${vendorNames.join(", ")}` : "No matching vendor found"}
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

      {staff && pending.length > 0 && (!bestPrice || noLocalVendorPlan) && (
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

      </>}

      {onlinePrs
        .filter((p) => p.status !== "pending_approval")
        .map((p) => {
          const amazonLines = p.lines.filter(isAmazonLine);
          const otherLines = p.lines.filter((line) => !isAmazonLine(line));
          const shopping = staff && !pending.length && p.status === "approved" && amazonLines.length > 0;
          return (
            <section key={p.id} style={{ marginTop: 14 }}>
              {!shopping && <>
                <h3 style={{ marginBottom: 8 }}>{p.status === "approved" ? "Buy online" : "Purchased online"}</h3>
                <PrCard pr={p} onChange={refresh} inGroup hideMarkBought={p.status === "approved"} />
              </>}
              {shopping && plan.india_pilot && p.currency !== "INR" ? <section className="panel">
                <h3>India price comparison required</h3>
                <p className="muted">These listings were approved in {p.currency}, but the Chrome cart uses Amazon.in. Search fresh Indian prices, then confirm the exact available listings in INR.</p>
                <div className="approve-lines">{p.lines.map(l => <div key={l.id}><span>{l.name} × {qty(l.qty)}</span><span>{money((l.unit_price_quoted ?? l.unit_price_estimate) * l.qty, p.currency)}</span></div>)}</div>
                <div className="pr-actions"><button className="btn primary sm" onClick={() => repriceIndia(p)}>Search India prices</button></div>
                <details className="events" style={{ marginTop: 12 }}><summary>Already checked out?</summary><RecordedPurchase pr={p} lines={amazonLines} onRecorded={refresh} manual /></details>
              </section> : shopping && <AmazonShopping
                key={`${p.id}:${JSON.stringify(amazonLines.map(line => [line.id, line.qty, line.buy_url, line.unit_price_quoted, line.available]))}`}
                requestId={p.id}
                rows={amazonLines}
                pr={p}
                onRecorded={refresh}
              />}
              {shopping && <details className="events" style={{ marginTop: 8 }}>
                <summary>Approved request details</summary>
                <PrCard pr={p} onChange={refresh} inGroup hideMarkBought />
              </details>}
              {staff && !pending.length && p.status === "approved" && otherLines.length > 0 && (
                <div className="panel" style={{ marginTop: 12 }}>
                  <h3>Record other online purchases</h3>
                  <p className="muted">Buy these products from their selected stores. Record a separate completed order for each marketplace.</p>
                  {Object.entries(groupByStore(otherLines)).map(([store, lines]) => (
                    <RecordedPurchase key={store} pr={p} lines={lines} store={store} onRecorded={refresh} />
                  ))}
                </div>
              )}
            </section>
          );
        })}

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
  const [onlineChecked, setOnlineChecked] = useState(Boolean(plan.online_checked_at));
  const [checkingPrices, setCheckingPrices] = useState(false);
  const autoCheckStarted = useRef(false);
  const cur = plan.currency;

  const cols = plan.vendor_columns.filter(
    (v) =>
      !["cancelled", "rejected"].includes(v.status) ||
      plan.offers.some((o) =>
        o.offers.some((x) => x.request_id === v.request_id && x.state === "cant")
      )
  );

  const requireReviewToken = plan.marketplace_review_version === 1;
  const marketplacesOf = (o) => marketplaceChoices(o, requireReviewToken);

  const pickOf = (o) => {
    if (choice[o.key] !== undefined) {
      return choice[o.key];
    }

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
      return selectedMarketplace(o, selected, requireReviewToken)?.price ?? null;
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

  const amazonCount = plan.offers.filter((o) => isAmazonStore(pickOf(o))).length;
  const confirm = () => {
    let payload;
    try {
      payload = decisionPayload(plan.offers, pickOf, requireReviewToken);
    } catch (error) {
      toast(error.message, "error");
      return;
    }
    open((close) => (
      <Modal
        title="Confirm who supplies what?"
        ok="Confirm selections"
        onClose={close}
        text={
          (waiting.length
            ? `${waiting.join(", ")} haven't replied yet; their requests will be closed. `
            : "") +
          "The selected vendors will receive their orders. Online purchases keep the exact selected product links." +
          (amazonCount ? " Next, review the approved Amazon listings and prepare the cart in Chrome. Nothing is added to Amazon yet." : "")
        }
        onSubmit={async () => {
          await post(`/purchase-requests/${first.id}/decide`, payload);
          // Do not mutate a remote Amazon cart just because the plan was confirmed.
          // The admin reviews selected listings and explicitly chooses the cart method.
          toast(amazonCount ? "Selections confirmed. Review the approved Amazon products." : "Selections confirmed.");

          close();
          onDone();
        }}
      >
        <div className="approve-lines">
          {plan.offers.map((o) => {
            const selected = payload.choices[o.key];
            const price = priceOf(o, selected);
            const listing = selectedMarketplace(o, selected, requireReviewToken);

            return (
              <div key={o.key}>
                <span>
                  {o.name} × {qty(o.qty)}: <strong>{nameOf(selected)}</strong>
                  {listing && <span className="muted" style={{display: "block"}}><a href={listing.url} target="_blank" rel="noopener noreferrer">{listing.title || "View selected product"}</a></span>}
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
  };

  const checkOnline = async (quiet = false) => {
    setCheckingPrices(true);
    if (!quiet) toast("Checking online prices… this can take up to a minute");

    try {
      await post(`/purchase-requests/${first.id}/online-prices`);
      setOnlineChecked(true);
      if (!quiet) toast("Online prices updated");
      await reload();
    } catch (e) {
      if (!quiet) toast(e.message, "error");
      else toast(`Online price check failed: ${e.message}`, "error");
    } finally { setCheckingPrices(false); }
  };

  // A no-local-vendor plan has no marketplace data until the AI search runs.
  // Run it once automatically when the decision screen first opens.
  useEffect(() => {
    if (!plan.online_checked_at && !autoCheckStarted.current) {
      autoCheckStarted.current = true;
      void checkOnline(true);
    }
  }, [first.id]);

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
              <th className="num">{plan.india_reference_prices ? "India reference" : "Catalog"}</th>
              {cols.length ? cols.map((v) => (
                <th key={v.request_id} className="num">{v.vendor} price</th>
              )) : (
                <th className="num">Vendor prices</th>
              )}
              <th className="num">Online prices</th>
              <th>Buy from</th>
            </tr>
          </thead>
          <tbody>
            {plan.offers.map((o) => {
              const selected = pickOf(o);
              const marketplaces = marketplacesOf(o);
              const selectedListing = selectedMarketplace(o, selected, requireReviewToken);
              const missing = (onlineChecked || plan.online_checked_at)
                ? missingMarketplaces(marketplaces, plan.marketplaces_checked || [], o.out_of_stock_at || [])
                : [];

              return (
                <tr key={o.key}>
                  <td>
                    {o.name}
                    <div className="muted">
                      {qty(o.qty)} {o.unit}
                    </div>
                  </td>

                  <td className="num">{plan.india_reference_prices && !o.estimate ? "—" : money(o.estimate, cur)}</td>

                  {cols.length ? cols.map((v) => {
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
                          : offer.state === "cant"
                            ? <span className="muted">Can't supply</span>
                            : (
                              <>
                                {money(offer.price ?? o.estimate, cur)}
                                <div className="muted">
                                  {offer.state === "price"
                                    ? "Vendor quote"
                                    : offer.state === "waiting"
                                      ? "Catalog price · awaiting quote"
                                      : "Catalog price"}
                                </div>
                                {offer.price != null && offer.price > o.estimate && (
                                  <div className="muted">Above catalog</div>
                                )}
                              </>
                            )}
                      </td>
                    );
                  }) : (
                    <td className="num muted">No local vendor</td>
                  )}

                  <td className="num">
                    <OnlinePrices
                      row={{ ...o, online_all: marketplaces, online: marketplaces[0] || null }}
                      checked={onlineChecked || plan.online_checked_at}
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

                        {missing.map(({store, outOfStock}) => (
                          <option key={store} value={`unavailable:${store}`} disabled>
                            {store} · {outOfStock ? "Out of stock" : "No product found"}
                          </option>
                        ))}
                        <option value="none">Don't buy now</option>
                      </select>
                    ) : (
                      nameOf(selected)
                    )}
                    {selectedListing && <div style={{ marginTop: 5 }} className="muted">
                      Selected product: <a href={selectedListing.url} target="_blank" rel="noopener noreferrer">{selectedListing.title || "View listing"}</a>
                    </div>}
                    {selected.startsWith("online:") && !selectedListing && <div className="error">Select an available listing before confirming.</div>}
                    {missing.length > 0 && <div className="muted" style={{ marginTop: 5 }}>
                      {missing.map(({store, outOfStock}) => `${store}: ${outOfStock ? "out of stock" : "no matching product found"}`).join(" · ")}. Choose another available store or vendor.
                    </div>}
                    {isAmazonStore(selected) && !approvedAmazonProduct({ buy_url: selectedListing?.url }) &&
                      <div className="muted" style={{ marginTop: 5 }}>Chrome supports direct Amazon.in listings only. This listing will need manual review; choose another marketplace for an automatic cart.</div>}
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
              {cols.length ? cols.map((v) => <td key={v.request_id} />) : <td />}
              <td />
              <td><strong>{money(total, cur)}</strong></td>
            </tr>
          </tfoot>
        </table>
      </div>

      <p className="muted">
        {plan.india_reference_prices
          ? "These are fresh Indian marketplace prices in INR. Foreign catalog and vendor prices are not reused. Unavailable products can be deferred or sourced from another available marketplace."
          : cols.length
          ? "Choose a vendor or a specific online marketplace for each item. Vendor selections use the vendor's accepted price (or catalog price when no quote is provided). Online selections use the selected marketplace's displayed price."
          : "No active vendors are registered for these item categories. The AI checks the supported online marketplaces; any available prices appear above for selection."}
      </p>

      {staff && amazonCount > 0 && <p className="muted">After confirmation, review the exact {amazonCount} Amazon listings selected above, then prepare the cart in Chrome.</p>}
      {staff && (
        <div className="pr-actions" style={{ marginTop: 12 }}>
          <button className="btn primary sm" disabled={checkingPrices || (plan.india_reference_prices && !(onlineChecked || plan.online_checked_at))} onClick={confirm}>
            Confirm selections
          </button>
          <button className="btn ghost sm" disabled={checkingPrices} onClick={() => checkOnline(false)}>
            {checkingPrices ? "Checking online prices…" : "Check online prices again"}
          </button>
        </div>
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


function isAmazonLine(line) {
  if (String(line.buy_store || "").toLowerCase().includes("amazon")) return true;
  try { return ["amazon.in", "www.amazon.in"].includes(new URL(line.buy_url).hostname.toLowerCase()); }
  catch { return false; }
}

function groupByStore(lines) {
  const groups = Object.create(null);
  for (const line of lines) (groups[line.buy_store || "Online"] ||= []).push(line);
  return groups;
}

/** Recording a receipt is independent of cart automation. Only quantities the
 * admin confirms were actually purchased are sent to the API. */
function RecordedPurchase({ pr, lines, store = "Amazon", onRecorded, manual = false }) {
  const [modal, open] = useModal();
  const toast = useToast();
  const record = () => open((close) => (
    <Modal title={`Record completed ${store} order`} ok="Mark bought" wide onClose={close}
      text="Only enter quantities shown on your completed order. Leave missing or unavailable items at zero; they stay pending for later purchase."
      onSubmit={async (fd) => {
        if (!fd.has("checkout_complete")) throw new Error("Confirm that the marketplace order was actually placed.");
        const orderId = String(fd.get("order_id") || "").trim();
        if (!orderId) throw new Error("Enter the marketplace order number.");
        const lineQuantities = {};
        for (const line of lines) {
          const purchased = Number(fd.get(`bought_${line.id}`) || 0);
          if (!Number.isFinite(purchased) || purchased < 0 || purchased > line.qty ||
              (isAmazonLine(line) && !Number.isInteger(purchased))) {
            throw new Error(`${line.name}: enter a valid purchased quantity up to ${qty(line.qty)}.`);
          }
          if (purchased > 0) lineQuantities[line.id] = purchased;
        }
        if (!Object.keys(lineQuantities).length) throw new Error("Enter at least one purchased quantity.");
        const amount = String(fd.get("amount_paid") || "").trim();
        if (amount && (!Number.isFinite(Number(amount)) || Number(amount) <= 0)) throw new Error("Enter a positive amount paid.");
        const remaining = pr.lines.some(line => (lineQuantities[line.id] || 0) < line.qty);
        await post(`/purchase-requests/${pr.id}/bought`, {
          order_id: orderId,
          line_quantities: lineQuantities,
          amount_paid: amount ? Number(amount) : null,
          tracking_number: String(fd.get("tracking_number") || "").trim() || null,
          note: String(fd.get("note") || "").trim() || null,
        });
        toast(remaining ? "Purchase recorded. Remaining quantities are still approved and pending." : "Purchase recorded. Delivery tracking is now available.");
        onRecorded?.();
      }}>
      <div className="grid" style={{ marginBottom: 12 }}>
        <Field name="order_id" label={`${store} order ID`} required />
        <Field name="amount_paid" label={`Amount paid (${pr.currency}, optional)`} type="number" min={0.01} step="0.01"
          hint="Use the request currency; convert if the marketplace uses a different currency." />
      </div>
      <div className="table-wrap"><table>
        <thead><tr><th>Item</th><th className="num">Requested</th><th className="num">Actually purchased</th></tr></thead>
        <tbody>{lines.map(line => (
          <tr key={line.id}><td>{line.name}</td><td className="num">{qty(line.qty)}</td>
            <td><input name={`bought_${line.id}`} type="number" min="0" max={line.qty}
              step={isAmazonLine(line) ? "1" : "any"} defaultValue="0" required
              aria-label={`Purchased quantity for ${line.name}`} /></td></tr>
        ))}</tbody>
      </table></div>
      <div className="grid" style={{ marginTop: 12 }}>
        <Field name="tracking_number" label="Courier tracking number (optional)" />
        <Field name="note" label="Note (optional)" />
      </div>
      <label className="check" style={{ marginTop: 12 }}>
        <input name="checkout_complete" type="checkbox" required />
        I completed checkout and confirm these actual purchased quantities.
      </label>
    </Modal>
  ));
  return <><button className={`btn ${manual ? "ghost" : "primary"} sm`} onClick={record}>
    {manual ? "Record an already completed order" : store === "Amazon" ? "Mark bought" : `Mark bought · ${store}`}
  </button>{modal}</>;
}

function AmazonShopping({ requestId, rows, pr, onRecorded }) {
  const review = approvedAmazonReview(rows);
  const [selected, setSelected] = useState(() => review.selected);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [localNotice, setLocalNotice] = useState("");
  const toggle = (row, checked) => {
    const item = cartSelection(row, review.results[row.name]?.[0]);
    if (checked && (!item || row.available === false ||
        rows.filter(r => r.name.trim().toLowerCase() === row.name.trim().toLowerCase()).length !== 1 ||
        Object.values(selected).some(x => x.item_name !== row.name && x.asin === item.asin) ||
        (!selected[row.name] && Object.keys(selected).length >= 30))) {
      setError("This item needs manual review: duplicate listing, invalid quantity or cart limit.");
      return;
    }
    setSelected(old => {
      const next = { ...old };
      if (checked) next[row.name] = item;
      else delete next[row.name];
      return next;
    });
    setError("");
    setLocalNotice("");
  };

  const prepareLocalCart = async () => {
    const items = Object.values(selected);
    if (!items.length) return;
    setBusy(true); setError(""); setLocalNotice("");
    try {
      const plan = await post(`/purchase-requests/${requestId}/amazon/local-cart-plan`, { items });
      const id = crypto.randomUUID();
      const message = await new Promise((resolve, reject) => {
        const cleanup = () => { clearTimeout(timer); window.removeEventListener("message", receive); };
        const receive = (event) => {
          if (event.source !== window || event.origin !== window.location.origin ||
              event.data?.type !== "PROPERTY_READINESS_CART_REPLY_V1" || event.data.id !== id) return;
          cleanup();
          if (event.data.ok === true) resolve(event.data.message);
          else reject(new Error(event.data.message || "Chrome extension could not open review."));
        };
        const timer = setTimeout(() => { cleanup(); reject(new Error("Chrome cart extension not detected. Install the Property Readiness extension and reload this page.")); }, 8000);
        window.addEventListener("message", receive);
        window.postMessage({ type: "PROPERTY_READINESS_CART_REQUEST_V1", id, plan }, window.location.origin);
      });
      setLocalNotice(message || "Review the selected shopping list in the Chrome extension. No products have been added yet.");
    } catch (e) { setError(e.message || "Could not prepare the Chrome cart list."); }
    finally { setBusy(false); }
  };

  const selectedCount = Object.keys(selected).length;
  const knownTotal = rows.reduce((total, row) => {
    const price = row.unit_price_quoted;
    return total + (selected[row.name] && Number.isFinite(price) ? price * row.qty : 0);
  }, 0);
  const unknownPrices = rows.filter(row => selected[row.name] && !Number.isFinite(row.unit_price_quoted)).length;
  return (
    <section className="panel">
      <div className="pr-head"><div>
        <h3>Amazon product search</h3>
        <p className="muted">Your confirmed price-comparison listings are selected below. Chrome will check actual availability, quantities and prices.</p>
      </div></div>
      <p role="status"><strong>{selectedCount} of {rows.length} items selected for cart review</strong></p>
      {rows.map(row => {
        const product = review.results[row.name]?.[0];
        const issue = review.unavailable[row.name];
        return (
          <div key={row.id} style={{ borderTop: "1px solid var(--line, #ddd)", padding: "12px 0" }}>
            <strong>{row.name} × {qty(row.qty)}</strong>
            {product && <label style={{ display: "flex", gap: 10, alignItems: "flex-start", padding: "8px 0" }}>
              <input type="checkbox" disabled={busy || row.available === false} checked={selected[row.name]?.asin === product.asin} onChange={e => toggle(row, e.target.checked)} />
              <span><strong>{product.title}</strong><br />
                <small className="muted">ASIN: {product.asin} · {product.price != null ? money(product.price, pr.currency) : "Price not recorded"} · Compared price</small><br />
                <a href={product.original_url} target="_blank" rel="noopener noreferrer">View selected Amazon listing</a>
              </span>
            </label>}
            {issue && !selected[row.name] && <p className="muted">{issue}</p>}
            {!product && row.buy_url && /^https:\/\//i.test(row.buy_url) &&
              <a href={row.buy_url} target="_blank" rel="noopener noreferrer">Review original marketplace listing</a>}
          </div>
        );
      })}
      {selectedCount > 0 && <p><strong>Estimated selected total: {money(knownTotal, pr.currency)}</strong>{unknownPrices > 0 ? ` + ${unknownPrices} unpriced item(s)` : ""}</p>}
      {selectedCount < rows.length && <p className="muted">Unselected or unavailable items stay pending. Only selected products will be sent to Chrome.</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {localNotice && <p role="status" className="muted">{localNotice}</p>}
      <div className="pr-actions">
        <button className="btn primary sm" disabled={!selectedCount || busy} onClick={prepareLocalCart}>{busy ? "Preparing Chrome review…" : `Prepare cart in Chrome (${selectedCount})`}</button>
      </div>
      {localNotice ? <div style={{ borderTop: "1px solid var(--line, #ddd)", marginTop: 16, paddingTop: 12 }}>
        <h3>Complete purchase</h3>
        <p className="muted">Review and check out in Amazon. After checkout, record the actual purchased quantities and order ID. Any remaining units stay pending.</p>
        <div className="pr-actions">
          <a className="btn ghost sm" href="https://www.amazon.in/gp/cart/view.html" target="_blank" rel="noreferrer">Open Amazon cart</a>
          <RecordedPurchase pr={pr} lines={rows} onRecorded={onRecorded} />
        </div>
      </div> : <details className="events" style={{ marginTop: 12 }}>
        <summary>Already checked out on Amazon?</summary>
        <RecordedPurchase pr={pr} lines={rows} onRecorded={onRecorded} manual />
      </details>}
    </section>
  );
}
