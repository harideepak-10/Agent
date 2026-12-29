import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { del, get, patch, post } from "../api";
import { STAFF, useAuth } from "../auth";
import Icon from "../icons";
import {
  Cover, day, Field, FindingChip, formToObject, Loading, Modal, money, PrChip, qty, STAGE_NOTE, stageLabel, StageRoute, useLoad, useModal, useToast, words,
} from "../ui";
import Comparison, { groupRequests } from "./Comparison";
import { useState } from "react";
import ProductInput from "../ProductInput";
import Onboarding from "./Onboarding";
import OrderDocument from "./OrderDocument";
import ListingBuilder from "./ListingBuilder";
import PrCard from "./PrCard";
import PropertyFields, { propertyBody, savePropertyPhoto } from "./PropertyFields";

// Keep these property features hidden until the owner explicitly approves showing them again.
const SHOW_ONBOARDING_AND_LISTING = false;

export default function PropertyDetail() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const tabParam = params.get("tab");
  const { can } = useAuth();
  const staff = can(...STAFF);
  const nav = useNavigate();
  const toast = useToast();
  const [modal, open] = useModal();

  const { data, error, reload } = useLoad(async () => {
    const [r, findings, inspections, prs] = await Promise.all([
      get(`/properties/${id}/readiness`), get(`/properties/${id}/findings`),
      get(`/properties/${id}/inspections`), get(`/purchase-requests?property_id=${id}`),
    ]);
    return { r, findings, inspections, prs };
  }, [id]);
  if (!data) return <Loading error={error} retry={reload} />;

  const { r, findings, inspections, prs } = data;
  const p = r.property;
  // With no tab picked, open the one that fits where the property is: orders in progress live under Purchases.
  const defaultTab = ["purchasing", "in_transit", "awaiting_install"].includes(r.stage) ? "purchases" : "overview";
  const cur = r.currency;
  const openF = findings.filter((f) => f.status === "open");
  // Orders still moving (waiting, confirmed, on the way, delivered) vs finished ones for History.
  // A vendor comparison counts as current while any of its requests is still open.
  const DONE = ["installed", "cancelled", "rejected"];
  const orderGroups = groupRequests(prs);
  const isCurrent = (g) => (g.kind === "group" ? g.prs : [g.pr]).some((x) => !DONE.includes(x.status));
  const currentOrders = orderGroups.filter(isCurrent);
  const pastOrders = orderGroups.filter((g) => !isCurrent(g));
  const pastInspections = inspections.slice(1);
  const historyCount = pastOrders.length + pastInspections.length;
  const tabs = [["overview", "Overview"], ["findings", "Needs buying", openF.length], ["purchases", "Purchases", currentOrders.length],
    ["inspections", "Inspection"], ["history", "History", historyCount], ...(staff ? [
      ...(SHOW_ONBOARDING_AND_LISTING ? [["onboarding", "Onboarding"], ["listing", "Listing Builder"]] : []),
      ["record", "Order record"], ["details", "Details"],
    ] : [])];
  // Old bookmarks must not open a hidden (or otherwise unavailable) tab.
  const tab = tabs.some(([key]) => key === tabParam) ? tabParam : defaultTab;

  const autoRequests = async () => {
    try {
      const res = await post(`/properties/${id}/purchase-requests/auto`);
      if (res.created.length) toast("Buying plan created. It needs approval in Purchases.");
      if (res.unassigned_findings.length) toast(`${res.unassigned_findings.length} item(s) have no price yet. Set a price on them first.`, "error");
      if (res.created.length) goTab("purchases");
      reload();
    } catch (e) { toast(e.message, "error"); }
  };

  const findingsTable = (list, actions) => (
    <div className="table-wrap"><table>
      <thead><tr><th>Item</th><th>Category</th><th className="num">Qty</th><th>Why</th><th className="num">Est. each</th><th>Status</th>{actions && <th />}</tr></thead>
      <tbody>{list.map((f) => (
        <tr key={f.id}>
          <td><strong>{f.name}</strong>{f.source === "ai" && <> <span className="chip ai">AI</span></>}</td>
          <td>{f.category}</td><td className="num">{qty(f.shortfall_qty)}</td>
          <td className="muted">{f.detail || words(f.reason)}</td>
          <td className="num">{f.unit_price_estimate ? money(f.unit_price_estimate, cur)
            : actions && f.status === "open" ? <button className="btn ghost sm" onClick={() => setPrice(f)}>Set price</button> : "—"}</td>
          <td><FindingChip status={f.status} /></td>
          {actions && <td>{f.status === "open" ? <button className="btn ghost sm" onClick={() => setFinding(f.id, "dismissed")}>Dismiss</button>
            : f.status === "dismissed" ? <button className="btn ghost sm" onClick={() => setFinding(f.id, "open")}>Reopen</button> : null}</td>}
        </tr>))}</tbody>
    </table></div>
  );
  const setFinding = async (fid, status) => {
    try { await patch(`/findings/${fid}`, { status }); toast(status === "dismissed" ? "Dismissed" : "Reopened"); reload(); }
    catch (e) { toast(e.message, "error"); }
  };

  const setPrice = (f) => open((close) => (
    <Modal title={`Price for ${f.name}`} ok="Save price" onClose={close}
      text="This is the price vendors are asked to supply it at, and the most it may cost online."
      onSubmit={async (fd) => {
        const v = Number(fd.get("price"));
        if (!(v > 0)) throw new Error("Price must be above 0");
        await patch(`/findings/${f.id}`, { unit_price_estimate: v }); toast("Price saved"); reload();
      }}>
      <Field name="price" label="Price each" type="number" min={0.01} step="0.01" required />
    </Modal>
  ));

  const addFinding = () => open((close) => (
    <Modal title="Add an item to buy" ok="Add item" onClose={close} onSubmit={async (fd) => {
      const o = formToObject(fd, { numbers: ["shortfall_qty", "unit_price_estimate", "catalog_item_id"] });
      if (!(o.unit_price_estimate > 0)) throw new Error("Price must be above 0");
      await post(`/properties/${id}/findings`, o);
      toast("Item added"); reload();
    }}>
      <AddItemFields />
    </Modal>
  ));

  const deleteProperty = () => open((close) => (
    <Modal title={`Delete ${p.name}?`} danger ok="Delete property" onClose={close}
      text="This removes the property with all its inspections, findings and purchase requests. It can't be undone."
      onSubmit={async (fd) => {
        if (fd.get("confirm") !== p.code) throw new Error("The code doesn't match.");
        await del(`/properties/${id}`); toast("Property deleted"); nav("/properties");
      }}>
      <Field name="confirm" label={`Type ${p.code} to confirm`} required />
    </Modal>
  ));

  const submitDraft = async (insp) => {
    try {
      const res = await post(`/inspections/${insp.id}/submit`);
      toast(`${res.findings.length} item(s) found`); reload();
    } catch (e) { toast(e.message, "error"); }
  };

  const orderCard = (g) => (g.kind === "group"
    ? <Comparison key={g.prs[0].group_id} prs={g.prs} onChange={reload} />
    : <PrCard key={g.pr.id} pr={g.pr} onChange={reload} />);

  const inspectionBody = (i) => (<>
    {i.ai_summary && <p>{i.ai_summary}</p>}
    {i.general_notes && <p className="muted"><strong>Notes:</strong> {i.general_notes}</p>}
    <div className="table-wrap"><table>
      <thead><tr><th>Item</th><th className="num">There</th><th className="num">Damaged</th><th>Condition</th><th>Note</th></tr></thead>
      <tbody>{i.items.map((it) => (
        <tr key={it.id}><td>{it.name}</td><td className="num">{qty(it.present_qty)}</td><td className="num">{qty(it.damaged_qty)}</td>
          <td>{it.not_applicable ? <span className="chip">Not needed</span> : <span className={`chip ${it.condition === "good" ? "ok" : "bad"}`}>{it.condition}</span>}</td><td>{it.notes}</td></tr>))}</tbody>
    </table></div>
    {i.photos.length > 0 && <div className="photos">{i.photos.map((ph) => (
      <a key={ph.id} href={ph.url} target="_blank" rel="noopener noreferrer"><img src={ph.url} alt={ph.caption || "Inspection photo"} loading="lazy" /></a>))}</div>}
  </>);
  const inspectionStatus = (i) => `${i.status === "analyzed" ? "Analysed" : i.status === "draft" ? "Draft, not submitted" : "Submitted"}${i.analysis_error ? " · AI unavailable, checklist rules used" : ""}`;

  const last = inspections[0];
  const outstanding = findings.filter((f) => ["open", "requested"].includes(f.status));
  const photos = inspections.flatMap((i) => i.photos).slice(0, 6);
  const goTab = (k) => setParams({ tab: k });
  const next = {
    awaiting_inspection: <Link className="btn primary block" to={`/properties/${id}/inspect`}><Icon name="clipboard" size={16} />Start inspection</Link>,
    gaps_found: staff && openF.length > 0 ? <button className="btn primary block" onClick={autoRequests}><Icon name="sparkle" size={16} />Create buying plan</button>
      : <button className="btn ghost block" onClick={() => goTab("findings")}>See what's needed</button>,
    purchasing: <button className="btn primary block" onClick={() => goTab("purchases")}>Open purchases</button>,
    in_transit: <button className="btn ghost block" onClick={() => goTab("purchases")}><Icon name="truck" size={16} />Track deliveries</button>,
    awaiting_install: <button className="btn primary block" onClick={() => goTab("purchases")}>Mark items installed</button>,
    ready: <Link className="btn ghost block" to={`/properties/${id}/inspect`}>Run a new inspection</Link>,
  }[r.stage];

  return (
    <div className="pd">
      <section className="pd-hero">
        <Cover p={p} className="pd-bg" />
        <div className="pd-hero-in">
          <Link className="back" to="/properties"><Icon name="left" size={15} />All properties</Link>
          <p className="eyebrow">{[p.code, p.property_type].filter(Boolean).join(" · ")}</p>
          <h1>{p.name}</h1>
          {p.address && <p className="pd-addr"><Icon name="pin" size={16} />{p.address}</p>}
          <div className="facts big">
            <span><Icon name="bed" />{p.bedrooms} bedrooms</span><span><Icon name="bed" />{p.beds} beds</span>
            <span><Icon name="bath" />{p.bathrooms} baths</span><span><Icon name="guests" />{p.max_guests} guests</span>
          </div>
        </div>
        <div className="pd-route"><StageRoute stage={r.stage} /></div>
      </section>

      <div className="pd-layout">
        <div className="pd-main">
          <div className="tabs" role="tablist">
            {tabs.map(([k, l, c]) => (
              <button key={k} className="tab" role="tab" aria-selected={k === tab} onClick={() => goTab(k)}>
                {l}{c ? <span className="count">{c}</span> : null}
              </button>))}
          </div>

          {tab === "overview" && <>
            {last?.ai_summary && <div className="panel summary"><p className="eyebrow"><Icon name="sparkle" size={14} />Inspection summary</p><p className="quote">{last.ai_summary}</p>
              <p className="muted">{day(last.inspected_at)} · {last.inspector_name}
                {p.next_inspection_due && <> · Next inspection {new Date(p.next_inspection_due) <= new Date() ? <b className="due">due now</b> : `by ${day(p.next_inspection_due)}`}</>}</p></div>}
            <div className="panel">
              <div className="panel-head"><h2>Still needed</h2>{staff && openF.length > 0 && <button className="btn primary sm" onClick={autoRequests}>Create buying plan</button>}</div>
              {outstanding.length ? findingsTable(outstanding, false)
                : <div className="calm"><Icon name="check" size={26} /><p>{inspections.length ? "Nothing outstanding." : <>No inspection yet. <Link to={`/properties/${id}/inspect`}>Start one</Link>.</>}</p></div>}
            </div>
          </>}

          {tab === "findings" && (
            <div className="panel">
              <div className="panel-head"><h2>Needs buying</h2>
                {staff && <div className="pr-actions"><button className="btn ghost sm" onClick={addFinding}>Add item by hand</button>
                  {openF.length > 0 && <button className="btn primary sm" onClick={autoRequests}>Create buying plan</button>}</div>}</div>
              {findings.length ? findingsTable(findings, staff) : <p className="muted">Nothing yet. Items appear after an inspection is submitted.</p>}
            </div>
          )}

          {tab === "purchases" && (currentOrders.length ? currentOrders.map(orderCard)
            : <div className="panel empty">No orders in progress.
              {pastOrders.length > 0 && <><br /><button className="btn ghost sm" onClick={() => goTab("history")}>See past orders in History</button></>}</div>)}

          {tab === "inspections" && (last ? (
            <div className="panel">
              <div className="panel-head">
                <div><p className="eyebrow">Latest inspection</p><h2>{day(last.inspected_at)} · {last.inspector_name}</h2>
                  <p className="muted">{inspectionStatus(last)}</p></div>
                <div className="pr-actions">
                  {staff && last.status === "draft" && <button className="btn primary sm" onClick={() => submitDraft(last)}>Submit and analyse</button>}
                  <Link className="btn ghost sm" to={`/properties/${id}/inspect`}>New inspection</Link>
                </div>
              </div>
              {inspectionBody(last)}
              {pastInspections.length > 0 && <p className="muted" style={{ marginTop: 14 }}>Earlier inspections are in <button className="link-btn" onClick={() => goTab("history")}>History</button>.</p>}
            </div>)
            : <div className="panel empty">No inspections yet.<br /><Link className="btn primary" to={`/properties/${id}/inspect`}>Start inspection</Link></div>)}

          {tab === "history" && (historyCount ? <>
            {pastOrders.length > 0 && <section className="history">
              <h2 className="history-title">Past orders <small>{pastOrders.length}</small></h2>
              {pastOrders.map((g) => {
                const list = g.kind === "group" ? g.prs : [g.pr];
                const main = list.find((x) => x.status === "installed") || list[0];
                const total = list.filter((x) => !["cancelled", "rejected"].includes(x.status)).reduce((t, x) => t + (x.quoted_total ?? x.estimate_total), 0);
                return (
                  <details className="cat" key={main.group_id || main.id}>
                    <summary><span className="h-main"><h3>{list.length > 1 ? `${main.number} · ${list.length} vendors` : `${main.number} · ${main.vendor_name}`}</h3>
                      <small>{day(main.updated_at || main.created_at)}</small></span>
                      <PrChip status={main.status} />{total > 0 && <span className="t-amt">{money(total, main.currency)}</span>}<Icon name="down" /></summary>
                    <div className="cat-items">{orderCard(g)}</div>
                  </details>);
              })}
            </section>}
            {pastInspections.length > 0 && <section className="history">
              <h2 className="history-title">Past inspections <small>{pastInspections.length}</small></h2>
              {pastInspections.map((i) => (
                <details className="cat" key={i.id}>
                  <summary><span className="h-main"><h3>{day(i.inspected_at)} · {i.inspector_name}</h3><small>{inspectionStatus(i)}</small></span>
                    <span className="cat-count">{i.items.length} items</span><Icon name="down" /></summary>
                  <div className="cat-items h-body">{inspectionBody(i)}</div>
                </details>))}
            </section>}
          </> : <div className="panel empty">Nothing here yet. Finished orders and earlier inspections will show here.</div>)}

          {SHOW_ONBOARDING_AND_LISTING && tab === "onboarding" && staff && <Onboarding propertyId={id} staff={staff} />}
          {SHOW_ONBOARDING_AND_LISTING && tab === "listing" && staff && <ListingBuilder propertyId={id} />}
          {tab === "record" && staff && <OrderDocument propertyId={id} code={p.code} staff={staff} />}

          {tab === "details" && staff && (
            <form className="panel" onSubmit={async (e) => {
              e.preventDefault();
              const fd = new FormData(e.target);
              try { await patch(`/properties/${id}`, propertyBody(fd)); await savePropertyPhoto(id, fd); toast("Saved"); reload(); }
              catch (err) { toast(err.message, "error"); }
            }}>
              <PropertyFields key={p.cover_url || "none"} p={p} />
              <div className="pr-foot" style={{ marginTop: 20 }}>
                <button type="button" className="btn danger" onClick={deleteProperty}>Delete property</button>
                <button className="btn primary">Save changes</button>
              </div>
            </form>
          )}
        </div>

        <aside className="pd-aside">
          <div className={`next s-${r.stage}`}>
            <p className="eyebrow">Next step</p>
            <h3>{stageLabel(r.stage)}</h3>
            <p>{STAGE_NOTE[r.stage]}</p>
            {next}
          </div>
          <div className="aside-card numbers">
            <div><b>{money(r.estimate_outstanding, cur)}</b><span>Still to buy</span></div>
            <div><b>{openF.length}</b><span>Items without a request</span></div>
            <div><b>{currentOrders.length}</b><span>Active orders</span></div>
            <div><b>{last ? day(last.inspected_at) : "—"}</b><span>Last inspection</span></div>
          </div>
          {(p.site_contact_name || p.site_contact_phone || p.owner_name) && (
            <div className="aside-card contacts">
              {(p.site_contact_name || p.site_contact_phone) && <div><small>Site contact</small><b>{p.site_contact_name}</b>
                {p.site_contact_phone && <a href={`tel:${p.site_contact_phone}`}><Icon name="phone" size={14} />{p.site_contact_phone}</a>}</div>}
              {p.owner_name && <div><small>Owner</small><b>{p.owner_name}</b>
                {p.owner_phone && <a href={`tel:${p.owner_phone}`}><Icon name="phone" size={14} />{p.owner_phone}</a>}
                {p.owner_email && <a href={`mailto:${p.owner_email}`}><Icon name="mail" size={14} />{p.owner_email}</a>}</div>}
            </div>)}
          {staff && <OwnerShare p={p} onChange={reload} />}
          {photos.length > 0 && (
            <div className="aside-card">
              <small className="eyebrow">Latest photos</small>
              <div className="mini-photos">{photos.map((ph) => <a key={ph.id} href={ph.url} target="_blank" rel="noopener noreferrer"><img src={ph.url} alt={ph.caption || "Inspection photo"} loading="lazy" /></a>)}</div>
            </div>)}
        </aside>
      </div>
      {modal}
    </div>
  );
}

/** Item name with catalog suggestions; picking a product fills its category and price. */
function AddItemFields() {
  const [name, setName] = useState("");
  const [product, setProduct] = useState(null);
  const [category, setCategory] = useState("General");
  const [price, setPrice] = useState("");
  const onPick = (c) => {
    setProduct(c);
    if (c) { setCategory(c.category); setPrice(String(c.unit_price_estimate)); }
  };
  return (
    <div className="grid">
      <label className="field wide">Item
        <ProductInput name="name" value={name} onChange={setName} onPick={onPick} required autoFocus placeholder="Start typing, e.g. kettle" />
        {!product && name.trim() && <span className="muted">Not in the catalog. Enter its price below.</span>}
      </label>
      <input type="hidden" name="catalog_item_id" value={product?.id ?? ""} />
      <label className="field">Category<input name="category" value={category} onChange={(e) => setCategory(e.target.value)} required /></label>
      <Field name="shortfall_qty" label="Quantity" type="number" min={1} value={1} required />
      <label className="field">Price each<input name="unit_price_estimate" type="number" min="0.01" step="0.01" required value={price}
        onChange={(e) => setPrice(e.target.value)} />{product && Number(price) === product.unit_price_estimate && <span className="price-hint">Catalog price</span>}</label>
      <Field name="detail" label="Why" type="textarea" wide />
    </div>
  );
}

/** A private, read-only progress page for the owner: make it, copy or email it, or turn it off. */
function OwnerShare({ p, onChange }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const run = async (fn) => { setBusy(true); try { await fn(); } catch (e) { toast(e.message, "error"); } setBusy(false); };
  const make = (sendEmail = false) => run(async () => {
    const r = await post(`/properties/${p.id}/owner-link`, { send_email: sendEmail });
    if (r.error) toast(r.error, "error");
    else toast(r.emailed ? `Link emailed to ${p.owner_email}` : "Owner link ready");
    onChange();
  });
  const copy = () => run(async () => { await navigator.clipboard.writeText(p.owner_link); toast("Link copied"); });
  const stop = () => run(async () => { await del(`/properties/${p.id}/owner-link`); toast("Owner link turned off"); onChange(); });

  return (
    <div className="aside-card owner-share">
      <small className="eyebrow">Share with owner</small>
      {p.owner_link ? <>
        <p className="muted">The owner can follow progress on this private page. It doesn't show prices per item or vendors.</p>
        <input className="share-link" readOnly value={p.owner_link} onFocus={(e) => e.target.select()} aria-label="Owner link" />
        <div className="share-actions">
          <button className="btn ghost sm" onClick={copy} disabled={busy}><Icon name="clipboard" size={14} />Copy</button>
          <a className="btn ghost sm" href={p.owner_link} target="_blank" rel="noopener noreferrer"><Icon name="globe" size={14} />Open</a>
          <button className="btn ghost sm" onClick={() => make(true)} disabled={busy || !p.owner_email}
            title={p.owner_email ? `Email it to ${p.owner_email}` : "Add the owner's email in Details first"}><Icon name="mail" size={14} />Email</button>
          <button className="link-btn danger-link" onClick={stop} disabled={busy}>Turn off</button>
        </div>
      </> : <>
        <p className="muted">Give the owner a private page to follow how the property is getting ready. No login needed.</p>
        <button className="btn ghost block" onClick={() => make(false)} disabled={busy}><Icon name="user" size={16} />Make owner link</button>
      </>}
    </div>
  );
}
