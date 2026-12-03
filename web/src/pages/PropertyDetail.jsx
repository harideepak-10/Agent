import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { del, get, patch, post } from "../api";
import { STAFF, useAuth } from "../auth";
import {
  day, Field, FindingChip, formToObject, Loading, Modal, money, qty, STAGE_NOTE, StageRoute, useLoad, useModal, useToast, words,
} from "../ui";
import Comparison, { groupRequests } from "./Comparison";
import { useState } from "react";
import ProductInput from "../ProductInput";
import PrCard from "./PrCard";
import PropertyFields, { PROPERTY_NUMBERS } from "./PropertyFields";

export default function PropertyDetail() {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") || "overview";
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
  const cur = r.currency;
  const openF = findings.filter((f) => f.status === "open");
  const activePr = groupRequests(prs.filter((x) => !["installed", "cancelled", "rejected"].includes(x.status)));
  const tabs = [["overview", "Overview"], ["findings", "Needs buying", openF.length], ["purchases", "Purchases", activePr.length],
    ["inspections", "Inspections", inspections.length], ...(staff ? [["details", "Details"]] : [])];

  const autoRequests = async () => {
    try {
      const res = await post(`/properties/${id}/purchase-requests/auto`);
      if (res.created.length) toast("Buying plan created. It needs approval in Purchases.");
      if (res.unassigned_findings.length) toast(`${res.unassigned_findings.length} item(s) have no price yet. Set a price on them first.`, "error");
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

  const runAnalysis = async (insp) => {
    try {
      const res = await post(insp.status === "draft" ? `/inspections/${insp.id}/submit` : `/inspections/${insp.id}/reanalyse`);
      toast(`${res.findings.length} item(s) found`); reload();
    } catch (e) { toast(e.message, "error"); }
  };

  const last = inspections[0];
  const outstanding = findings.filter((f) => ["open", "requested"].includes(f.status));

  return (
    <>
      <Link className="back" to="/properties">← All properties</Link>
      <div className="page-head">
        <div><h1>{p.name}</h1><p className="muted">{p.code}{p.address && ` · ${p.address}`}</p></div>
        <div className="actions"><Link className="btn primary" to={`/properties/${id}/inspect`}>Start inspection</Link></div>
      </div>
      <StageRoute stage={r.stage} />
      <p className={`stage-note ${["ready", "in_transit"].includes(r.stage) ? "go" : ""}`}>{STAGE_NOTE[r.stage]}</p>

      <div className="tabs" role="tablist" style={{ marginTop: 18 }}>
        {tabs.map(([k, l, c]) => (
          <button key={k} className="tab" role="tab" aria-selected={k === tab} onClick={() => setParams(k === "overview" ? {} : { tab: k })}>
            {l}{c ? <span className="count">{c}</span> : null}
          </button>))}
      </div>

      {tab === "overview" && <>
        <div className="stats">
          <div className="stat"><b>{openF.length}</b><span>Items without a request</span></div>
          <div className="stat"><b>{activePr.length}</b><span>Active purchase requests</span></div>
          <div className="stat"><b>{money(r.estimate_outstanding, cur)}</b><span>Estimated still to buy</span></div>
          <div className="stat"><b>{last ? day(last.inspected_at) : "—"}</b><span>Last inspection{last && ` by ${last.inspector_name}`}</span></div>
        </div>
        {last?.ai_summary && <div className="panel"><h2>Inspection summary</h2><p>{last.ai_summary}</p></div>}
        <div className="panel">
          <div className="panel-head"><h2>Still needed</h2>{staff && openF.length > 0 && <button className="btn primary sm" onClick={autoRequests}>Create buying plan</button>}</div>
          {outstanding.length ? findingsTable(outstanding, false)
            : <p className="muted">{inspections.length ? "Nothing outstanding." : <>No inspection yet. <Link to={`/properties/${id}/inspect`}>Start one</Link>.</>}</p>}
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

      {tab === "purchases" && (prs.length ? groupRequests(prs).map((g) => g.kind === "group"
        ? <Comparison key={g.prs[0].group_id} prs={g.prs} onChange={reload} />
        : <PrCard key={g.pr.id} pr={g.pr} onChange={reload} />)
        : <div className="panel empty">No purchase requests yet.</div>)}

      {tab === "inspections" && (inspections.length ? inspections.map((i) => (
        <div className="panel" key={i.id}>
          <div className="panel-head">
            <div><h2>{day(i.inspected_at)} · {i.inspector_name}</h2>
              <p className="muted">{i.status === "analyzed" ? "Analysed" : i.status === "draft" ? "Draft, not submitted" : "Submitted"}{i.analysis_error && " · AI unavailable, checklist rules used"}</p></div>
            {staff && <button className="btn ghost sm" onClick={() => runAnalysis(i)}>{i.status === "draft" ? "Submit and analyse" : "Run analysis again"}</button>}
          </div>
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
        </div>))
        : <div className="panel empty">No inspections yet.<br /><Link className="btn primary" to={`/properties/${id}/inspect`}>Start inspection</Link></div>)}

      {tab === "details" && staff && (
        <form className="panel" onSubmit={async (e) => {
          e.preventDefault();
          try { await patch(`/properties/${id}`, formToObject(new FormData(e.target), PROPERTY_NUMBERS)); toast("Saved"); reload(); }
          catch (err) { toast(err.message, "error"); }
        }}>
          <PropertyFields p={p} />
          <div className="pr-foot" style={{ marginTop: 16 }}>
            <button type="button" className="btn danger" onClick={deleteProperty}>Delete property</button>
            <button className="btn primary">Save changes</button>
          </div>
        </form>
      )}
      {modal}
    </>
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
