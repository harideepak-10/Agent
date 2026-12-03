import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { get, post, upload } from "../api";
import ProductInput, { findProduct, useCatalog } from "../ProductInput";
import { Loading, Modal, money, qty, useLoad, useModal, useToast } from "../ui";

/** Inspector walks the property: counts each checklist item, marks what isn't needed here,
 *  adds anything broken, notes and photos. */
export default function Inspect() {
  const { id } = useParams();
  const nav = useNavigate();
  const toast = useToast();
  const [modal, open] = useModal();
  const { data, error, reload } = useLoad(async () => {
    const [prop, checklist] = await Promise.all([get(`/properties/${id}`), get(`/properties/${id}/checklist`)]);
    return { prop, checklist };
  }, [id]);

  const [counts, setCounts] = useState({});      // catalog_item_id -> {present, damaged, notes, na}
  const [extras, setExtras] = useState([]);       // [{name, condition, qty, notes}]
  const catalog = useCatalog();
  const [notes, setNotes] = useState("");
  const [photos, setPhotos] = useState([]);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);

  // Items marked "not needed" last time start out that way.
  useEffect(() => {
    if (!data) return;
    const init = {};
    for (const c of data.checklist) if (c.not_needed) init[c.catalog_item_id] = { na: true, damaged: "0" };
    setCounts(init);
  }, [data]);

  const grouped = useMemo(() => {
    const g = {};
    for (const c of data?.checklist || []) (g[c.category] ||= []).push(c);
    return g;
  }, [data]);

  if (!data) return <Loading error={error} retry={reload} />;
  const { prop, checklist } = data;

  const set = (cid, k, v) => setCounts((c) => ({ ...c, [cid]: { damaged: "0", ...c[cid], [k]: v } }));
  const stateOf = (c) => {
    const e = counts[c.catalog_item_id];
    if (e?.na) return "na";
    if (!e || e.present === undefined || e.present === "") return "unchecked";
    return Number(e.present) - Number(e.damaged || 0) >= c.required_qty ? "ok" : "short";
  };
  const unchecked = checklist.filter((c) => stateOf(c) === "unchecked");

  // First inspection of a property that's already set up: fill everything, then fix the exceptions.
  const markAllPresent = () => {
    setCounts((cur) => {
      const next = { ...cur };
      for (const c of checklist) {
        const e = next[c.catalog_item_id] || {};
        if (e.na || (e.present !== undefined && e.present !== "")) continue;
        next[c.catalog_item_id] = { ...e, present: String(c.required_qty), damaged: e.damaged ?? "0" };
      }
      return next;
    });
    toast("Filled every unchecked item with the full quantity. Now correct anything missing or damaged.");
  };

  const send = async () => {
    setBusy(true);
    try {
      const items = [];
      for (const c of checklist) {
        const e = counts[c.catalog_item_id];
        if (e?.na) { items.push({ catalog_item_id: c.catalog_item_id, not_applicable: true }); continue; }
        if (!e || e.present === undefined || e.present === "") continue;
        const present = Number(e.present), damaged = Number(e.damaged || 0);
        if (damaged > present) throw new Error(`${c.name}: damaged can't be more than the number there.`);
        items.push({ catalog_item_id: c.catalog_item_id, present_qty: present, damaged_qty: damaged, notes: e.notes?.trim() || null });
      }
      for (const x of extras) {
        if (!x.name.trim()) continue;
        const n = Number(x.qty || 1);
        items.push({ name: x.name.trim(), category: "General", condition: x.condition, needed_qty: n,
          present_qty: x.condition === "damaged" ? n : 0, damaged_qty: x.condition === "damaged" ? n : 0, notes: x.notes.trim() || null });
      }
      const insp = await post(`/properties/${id}/inspections`, { general_notes: notes.trim() || null, items, submit: false });
      for (const f of photos) { const fd = new FormData(); fd.append("file", f); await upload(`/inspections/${insp.id}/photos`, fd); }
      setResult(await post(`/inspections/${insp.id}/submit`));
      window.scrollTo(0, 0);
    } catch (err) { toast(err.message, "error"); }
    setBusy(false);
  };

  const submit = (e) => {
    e.preventDefault();
    if (!unchecked.length) return send();
    open((close) => (
      <Modal title={`${unchecked.length} item(s) not checked`} ok="Submit anyway" onClose={close} onSubmit={send}
        text="Items you didn't check count as missing, so they'll be added to the shopping list. If the property doesn't need an item, tick 'Not needed here' instead.">
        <p className="muted">{unchecked.map((c) => c.name).join(", ")}</p>
      </Modal>
    ));
  };

  if (result) return (
    <>
      <Link className="back" to={`/properties/${id}`}>← {prop.name}</Link>
      <div className="page-head"><div><h1>Inspection submitted</h1><p className="muted">{prop.code} · {prop.name}</p></div></div>
      <div className="panel"><h2>Summary</h2><p>{result.summary}</p></div>
      <div className="panel"><h2>Needs buying</h2>
        {result.findings.length ? <div className="table-wrap"><table>
          <thead><tr><th>Item</th><th className="num">Qty</th><th>Why</th></tr></thead>
          <tbody>{result.findings.map((f) => <tr key={f.id}><td><strong>{f.name}</strong>{f.source === "ai" && <> <span className="chip ai">AI</span></>}</td>
            <td className="num">{qty(f.shortfall_qty)}</td><td className="muted">{f.detail || f.reason}</td></tr>)}</tbody></table></div>
          : <p className="muted">Nothing needs buying.</p>}
      </div>
      <button className="btn primary" onClick={() => nav(`/properties/${id}`)}>Back to property</button>
    </>
  );

  const naCount = checklist.filter((c) => stateOf(c) === "na").length;

  return (
    <form onSubmit={submit}>
      <Link className="back" to={`/properties/${id}`}>← {prop.name}</Link>
      <div className="page-head"><div><h1>Inspection</h1>
        <p className="muted">{prop.code} · {prop.bedrooms} bedrooms · {prop.beds} beds · {prop.bathrooms} bathrooms · up to {prop.max_guests} guests</p></div></div>

      <div className="panel">
        <div className="panel-head">
          <h2>Checklist</h2>
          <button type="button" className="btn ghost sm" onClick={markAllPresent}>Mark all as present</button>
        </div>
        <p className="muted">
          Count how many of each are there and how many are damaged. If the property doesn't need an item (for example
          it already has a smart lock, so no lockbox, or it has no kitchen), tick <strong>Not needed here</strong>. It's
          remembered for next time. Property already fully set up? Use <strong>Mark all as present</strong>, then
          correct only what's missing or damaged.
        </p>
        {Object.entries(grouped).map(([cat, items]) => (
          <div key={cat}>
            <div className="cat-title">{cat}</div>
            {items.map((c) => {
              const e = counts[c.catalog_item_id] || {};
              const st = stateOf(c);
              return (
                <div key={c.catalog_item_id} className={`insp-item ${st}`}>
                  <div className="insp-top">
                    <strong>{c.name}</strong>
                    <span className="insp-right">
                      {st !== "na" && <span className="muted">needs {c.required_qty} {c.unit}</span>}
                      <label className="check na-toggle">
                        <input type="checkbox" checked={!!e.na} onChange={(ev) => set(c.catalog_item_id, "na", ev.target.checked)} />
                        Not needed here
                      </label>
                    </span>
                  </div>
                  {st !== "na" && (
                    <div className="insp-counts">
                      <label>How many are there<input type="number" inputMode="decimal" min="0" value={e.present ?? ""} onChange={(ev) => set(c.catalog_item_id, "present", ev.target.value)} /></label>
                      <label>How many damaged<input type="number" inputMode="decimal" min="0" value={e.damaged ?? "0"} onChange={(ev) => set(c.catalog_item_id, "damaged", ev.target.value)} /></label>
                      <label>Note<input value={e.notes ?? ""} placeholder="Optional" onChange={(ev) => set(c.catalog_item_id, "notes", ev.target.value)} /></label>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        ))}
      </div>

      <div className="panel">
        <h2>Anything else broken or missing?</h2>
        <p className="muted">Things not on the checklist, e.g. a cracked mirror or a torn curtain.</p>
        {extras.map((x, i) => (
          <div className="extra-row" key={i}>
            <label className="field">Item<ProductInput value={x.name} onChange={(v) => setExtras((xs) => xs.map((y, j) => j === i ? { ...y, name: v } : y))} placeholder="Bathroom mirror" />
              {findProduct(catalog, x.name) && <span className="price-hint">Catalog price {money(findProduct(catalog, x.name).unit_price_estimate)}</span>}</label>
            <label className="field">Problem<select value={x.condition} onChange={(e) => setExtras((xs) => xs.map((y, j) => j === i ? { ...y, condition: e.target.value } : y))}>
              <option value="damaged">Damaged</option><option value="missing">Missing</option></select></label>
            <label className="field">Qty<input type="number" min="1" value={x.qty} onChange={(e) => setExtras((xs) => xs.map((y, j) => j === i ? { ...y, qty: e.target.value } : y))} /></label>
            <label className="field">Note<input value={x.notes} onChange={(e) => setExtras((xs) => xs.map((y, j) => j === i ? { ...y, notes: e.target.value } : y))} placeholder="Where / what's wrong" /></label>
            <button type="button" className="btn danger sm" onClick={() => setExtras((xs) => xs.filter((_, j) => j !== i))} aria-label="Remove">Remove</button>
          </div>
        ))}
        <button type="button" className="btn ghost" onClick={() => setExtras((xs) => [...xs, { name: "", condition: "damaged", qty: 1, notes: "" }])}>Add an item</button>
      </div>

      <div className="panel">
        <h2>Notes and photos</h2>
        <div className="grid">
          <label className="field wide">General notes<textarea rows={4} value={notes} onChange={(e) => setNotes(e.target.value)}
            placeholder="Anything the team should know. The AI reads this to spot other things to buy." /></label>
          <label className="field wide">Photos<input type="file" accept="image/*" multiple capture="environment" onChange={(e) => setPhotos([...e.target.files])} /></label>
        </div>
      </div>

      <div className="sticky-bar">
        <span className="muted" style={{ marginRight: "auto", alignSelf: "center" }}>
          {checklist.length - unchecked.length} of {checklist.length} checked{naCount ? ` · ${naCount} not needed` : ""}
        </span>
        <button className="btn primary" disabled={busy}>{busy ? "Submitting…" : "Submit inspection"}</button>
      </div>
      {modal}
    </form>
  );
}
