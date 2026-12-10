
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { get, post, upload } from "../api";
import ProductInput, { findProduct, useCatalog } from "../ProductInput";
import Icon from "../icons";
import { Loading, Modal, money, qty, useLoad, useModal, useToast } from "../ui";

/** Inspector walks the property: counts each checklist item, marks what isn't needed here,
 *  adds anything broken, notes and photos. */
export default function Inspect() {
  const { id } = useParams();
  const nav = useNavigate();
  const toast = useToast();
  const [modal, open] = useModal();
  
  const { data, error, reload } = useLoad(async () => {
    const [prop, checklist] = await Promise.all([
      get(`/properties/${id}`),
      get(`/properties/${id}/checklist`)
    ]);
    return { prop, checklist };
  }, [id]);

  const [counts, setCounts] = useState({});
  const [extras, setExtras] = useState([]);
  const catalog = useCatalog();
  const [notes, setNotes] = useState("");
  const [photos, setPhotos] = useState([]);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);

  const draftKey = `inspect-draft-${id}`;
  const [restored, setRestored] = useState(false);

  // Initialize every checklist item with zero, unless a saved draft exists.
  useEffect(() => {
    if (!data) return;

    const init = {};
    for (const c of data.checklist) {
      init[c.catalog_item_id] = {
        present: "0",
        damaged: "0",
        ...(c.not_needed ? { na: true } : {})
      };
    }

    let saved = null;
    try {
      saved = JSON.parse(localStorage.getItem(draftKey) || "null");
    } catch {
      /* ignore */
    }

    const entered = saved && (
      saved.notes ||
      saved.extras?.length ||
      Object.entries(saved.counts || {}).some(([cid, e]) =>
        (e.present !== undefined && e.present !== "") ||
        e.notes ||
        Boolean(e.na) !== Boolean(init[cid]?.na)
      )
    );

    if (entered) {
      setCounts({ ...init, ...saved.counts });
      setExtras(saved.extras || []);
      setNotes(saved.notes || "");
      toast(`Picked up where you left off (saved ${new Date(saved.at).toLocaleString([], {
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit"
      })}).`);
    } else {
      setCounts(init);
    }

    setRestored(true);
  }, [data]); // eslint-disable-line react-hooks/exhaustive-deps

  // Save inspection progress locally.
  useEffect(() => {
    if (!restored) return;
    try {
      localStorage.setItem(
        draftKey,
        JSON.stringify({ counts, extras, notes, at: Date.now() })
      );
    } catch {
      /* storage full */
    }
  }, [counts, extras, notes, restored, draftKey]);

  const grouped = useMemo(() => {
    const g = {};
    for (const c of data?.checklist || []) {
      (g[c.category] ||= []).push(c);
    }
    return g;
  }, [data]);

  if (!data) return <Loading error={error} retry={reload} />;

  const { prop, checklist } = data;

  const set = (cid, k, v) =>
    setCounts((c) => ({
      ...c,
      [cid]: { present: "0", damaged: "0", ...c[cid], [k]: v }
    }));

  const stateOf = (c) => {
    const e = counts[c.catalog_item_id];
    if (e?.na) return "na";
    if (!e) return "unchecked";
    return Number(e.present ?? 0) - Number(e.damaged || 0) >= c.required_qty
      ? "ok"
      : "short";
  };

  const unchecked = checklist.filter((c) => stateOf(c) === "unchecked");

  // Fill every unchecked item with the full required quantity.
  const markAllPresent = () => {
    setCounts((cur) => {
      const next = { ...cur };
      for (const c of checklist) {
        const e = next[c.catalog_item_id] || {};
        if (e.na) continue;
        next[c.catalog_item_id] = {
          ...e,
          present: String(c.required_qty),
          damaged: e.damaged ?? "0"
        };
      }
      return next;
    });
    toast("Filled every item with the full quantity. Now correct anything missing or damaged.");
  };

  const send = async () => {
    setBusy(true);
    try {
      const items = [];

      for (const c of checklist) {
        const e = counts[c.catalog_item_id];

        if (e?.na) {
          items.push({
            catalog_item_id: c.catalog_item_id,
            not_applicable: true
          });
          continue;
        }

        const present = Number(e?.present ?? 0);
        const damaged = Number(e?.damaged || 0);

        if (damaged > present) {
          throw new Error(`${c.name}: damaged can't be more than the number there.`);
        }

        items.push({
          catalog_item_id: c.catalog_item_id,
          present_qty: present,
          damaged_qty: damaged,
          notes: e?.notes?.trim() || null
        });
      }

      for (const x of extras) {
        if (!x.name.trim()) continue;

        const n = Number(x.qty || 1);
        items.push({
          name: x.name.trim(),
          category: "General",
          condition: x.condition,
          needed_qty: n,
          present_qty: x.condition === "damaged" ? n : 0,
          damaged_qty: x.condition === "damaged" ? n : 0,
          notes: x.notes.trim() || null
        });
      }

      const insp = await post(`/properties/${id}/inspections`, {
        general_notes: notes.trim() || null,
        items,
        submit: false
      });

      for (const f of photos) {
        const fd = new FormData();
        fd.append("file", f);
        await upload(`/inspections/${insp.id}/photos`, fd);
      }

      setResult(await post(`/inspections/${insp.id}/submit`));
      localStorage.removeItem(draftKey);
      window.scrollTo(0, 0);
    } catch (err) {
      toast(
        navigator.onLine
          ? err.message
          : "You're offline. Everything you entered is saved on this device; submit again when you're back online.",
        "error"
      );
    }

    setBusy(false);
  };

  const submit = (e) => {
    e.preventDefault();
    if (!unchecked.length) return send();

    open((close) => (
      <Modal
        title={`${unchecked.length} item(s) not checked`}
        ok="Submit anyway"
        onClose={close}
        onSubmit={send}
        text="Items you didn't check count as missing, so they'll be added to the shopping list. If the property doesn't need an item, tick 'Not needed here' instead."
      >
        <p className="muted">{unchecked.map((c) => c.name).join(", ")}</p>
      </Modal>
    ));
  };

  if (result) {
    return (
      <>
        <div className="result-hero">
          <div className="tick"><Icon name="check" size={30} /></div>
          <p className="eyebrow" style={{ justifyContent: "center" }}>
            {prop.code} · {prop.name}
          </p>
          <h1>Inspection submitted</h1>
          <p className="muted" style={{ marginTop: 10 }}>
            {result.findings.length
              ? `${result.findings.length} item(s) need buying.`
              : "Nothing needs buying."}
          </p>
        </div>

        {result.summary && (
          <div className="panel summary">
            <p className="eyebrow"><Icon name="sparkle" size={14} />Summary</p>
            <p className="quote">{result.summary}</p>
          </div>
        )}

        {result.findings.length > 0 && (
          <div className="panel">
            <h2 style={{ marginBottom: 12 }}>Needs buying</h2>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr><th>Item</th><th className="num">Qty</th><th>Why</th></tr>
                </thead>
                <tbody>
                  {result.findings.map((f) => (
                    <tr key={f.id}>
                      <td>
                        <strong>{f.name}</strong>
                        {f.source === "ai" && <> <span className="chip ai">AI</span></>}
                      </td>
                      <td className="num">{qty(f.shortfall_qty)}</td>
                      <td className="muted">{f.detail || f.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        <button className="btn primary" onClick={() => nav(`/properties/${id}`)}>
          Back to {prop.name}
        </button>
      </>
    );
  }

  const naCount = checklist.filter((c) => stateOf(c) === "na").length;
  const doneCount = checklist.length - unchecked.length;
  const pct = checklist.length
    ? Math.round((doneCount / checklist.length) * 100)
    : 0;
  const shortCount = checklist.filter((c) => stateOf(c) === "short").length;

  return (
    <form onSubmit={submit} className="inspect">
      <div className="insp-bar">
        <div className="insp-bar-top">
          <span>
            <b>{prop.name}</b> <span className="muted">· inspection</span>
          </span>
          <span className="muted">
            {doneCount}/{checklist.length} checked
            {shortCount ? ` · ${shortCount} short` : ""}
          </span>
        </div>
        <div className="progress" aria-label={`${pct}% checked`}>
          <i style={{ width: `${pct}%` }} />
        </div>
      </div>

      <Link className="back" to={`/properties/${id}`}>
        <Icon name="left" size={15} />{prop.name}
      </Link>

      <div className="page-head">
        <div>
          <p className="eyebrow">{prop.code}</p>
          <h1>Inspection</h1>
          <p className="muted">
            {prop.bedrooms} bedrooms · {prop.beds} beds · {prop.bathrooms} bathrooms · up to {prop.max_guests} guests.
            Count what's there and what's damaged. Tap <b>Not needed</b> for items this property doesn't use; it's remembered next time.
          </p>
        </div>
        <div className="actions">
          <button type="button" className="btn ghost" onClick={markAllPresent}>
            <Icon name="check" size={16} />Mark all as present
          </button>
        </div>
      </div>

      {Object.entries(grouped).map(([cat, items]) => {
        const done = items.filter((c) => stateOf(c) !== "unchecked").length;

        return (
          <details key={cat} className="cat" open>
            <summary>
              <h3>{cat}</h3>
              <span className={`cat-count ${done === items.length ? "full" : ""}`}>
                {done}/{items.length}
              </span>
              <Icon name="down" />
            </summary>

            <div className="cat-items">
              {items.map((c) => {
                const e = counts[c.catalog_item_id] || {};
                const st = stateOf(c);
                const cid = c.catalog_item_id;

                return (
                  <div key={cid} className={`insp-item ${st}`}>
                    <div className="insp-top">
                      <strong>
                        {st === "ok" && <Icon name="check" size={16} />}
                        {c.name}
                      </strong>
                      <span className="insp-right">
                        {st !== "na" && (
                          <span className="need">
                            needs {qty(c.required_qty)} {c.unit}
                          </span>
                        )}
                        <label className="na-pill">
                          <input
                            type="checkbox"
                            checked={!!e.na}
                            onChange={(ev) => set(cid, "na", ev.target.checked)}
                          />
                          Not needed
                        </label>
                      </span>
                    </div>

                    {st !== "na" && (
                      <div className="insp-counts">
                        <label>
                          There
                          <Stepper
                            value={e.present ?? "0"}
                            onChange={(v) => set(cid, "present", v)}
                            label={`How many ${c.name} are there`}
                          />
                        </label>
                        <label>
                          Damaged
                          <Stepper
                            value={e.damaged ?? "0"}
                            onChange={(v) => set(cid, "damaged", v)}
                            label={`How many ${c.name} are damaged`}
                          />
                        </label>
                        <label>
                          Note
                          <input
                            value={e.notes ?? ""}
                            placeholder="Optional"
                            onChange={(ev) => set(cid, "notes", ev.target.value)}
                          />
                        </label>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </details>
        );
      })}

      <div className="panel">
        <h2>Anything else broken or missing?</h2>
        <p className="muted" style={{ marginBottom: 14 }}>
          Things not on the checklist, e.g. a cracked mirror or a torn curtain.
        </p>

        {extras.map((x, i) => (
          <div className="extra-row" key={i}>
            <label className="field">
              Item
              <ProductInput
                value={x.name}
                onChange={(v) =>
                  setExtras((xs) =>
                    xs.map((y, j) => j === i ? { ...y, name: v } : y)
                  )
                }
                placeholder="Bathroom mirror"
              />
              {findProduct(catalog, x.name) && (
                <span className="price-hint">
                  Catalog price {money(findProduct(catalog, x.name).unit_price_estimate)}
                </span>
              )}
            </label>

            <label className="field">
              Problem
              <select
                value={x.condition}
                onChange={(e) =>
                  setExtras((xs) =>
                    xs.map((y, j) => j === i ? { ...y, condition: e.target.value } : y)
                  )
                }
              >
                <option value="damaged">Damaged</option>
                <option value="missing">Missing</option>
              </select>
            </label>

            <label className="field">
              Qty
              <input
                type="number"
                min="1"
                value={x.qty}
                onChange={(e) =>
                  setExtras((xs) =>
                    xs.map((y, j) => j === i ? { ...y, qty: e.target.value } : y)
                  )
                }
              />
            </label>

            <label className="field">
              Note
              <input
                value={x.notes}
                onChange={(e) =>
                  setExtras((xs) =>
                    xs.map((y, j) => j === i ? { ...y, notes: e.target.value } : y)
                  )
                }
                placeholder="Where / what's wrong"
              />
            </label>

            <button
              type="button"
              className="icon-btn"
              onClick={() => setExtras((xs) => xs.filter((_, j) => j !== i))}
              aria-label="Remove item"
              title="Remove"
            >
              <Icon name="trash" />
            </button>
          </div>
        ))}

        <button
          type="button"
          className="btn ghost"
          onClick={() =>
            setExtras((xs) => [
              ...xs,
              { name: "", condition: "damaged", qty: 1, notes: "" }
            ])
          }
        >
          <Icon name="plus" size={16} />Add an item
        </button>
      </div>

      <div className="panel">
        <h2 style={{ marginBottom: 14 }}>Notes and photos</h2>
        <label className="field">
          General notes
          <textarea
            rows={4}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            placeholder="Anything the team should know. The AI reads this to spot other things to buy."
          />
        </label>

        <label className="drop" style={{ marginTop: 16 }}>
          <Icon name="camera" size={22} />
          <span>{photos.length ? "Add more photos" : "Take or add photos"}</span>
          <input
            type="file"
            accept="image/*"
            multiple
            capture="environment"
            onChange={(e) => {
              setPhotos((ps) => [...ps, ...e.target.files]);
              e.target.value = "";
            }}
          />
        </label>

        {photos.length > 0 && (
          <div className="shots">
            {photos.map((f, i) => (
              <div className="shot" key={i}>
                <Thumb file={f} />
                <button
                  type="button"
                  aria-label="Remove photo"
                  onClick={() => setPhotos((ps) => ps.filter((_, j) => j !== i))}
                >
                  <Icon name="x" size={14} />
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="sticky-bar">
        <span className="muted" style={{ marginRight: "auto" }}>
          {doneCount} of {checklist.length} checked
          {naCount ? ` · ${naCount} not needed` : ""}
        </span>
        <button className="btn primary" disabled={busy}>
          {busy ? "Submitting…" : "Submit inspection"}
        </button>
      </div>

      {modal}
    </form>
  );
}

/** Number box with − and + buttons, big enough to tap with a thumb. */
function Stepper({ value, onChange, label }) {
  const n = value === "" ? null : Number(value);
  const step = (d) => onChange(String(Math.max(0, (n ?? 0) + d)));

  return (
    <span className="stepper">
      <button
        type="button"
        onClick={() => step(-1)}
        aria-label={`${label}: one less`}
        tabIndex={-1}
      >
        <Icon name="minus" size={16} />
      </button>
      <input
        type="number"
        inputMode="decimal"
        min="0"
        value={value}
        placeholder="0"
        aria-label={label}
        onChange={(e) => onChange(e.target.value)}
      />
      <button
        type="button"
        onClick={() => step(1)}
        aria-label={`${label}: one more`}
        tabIndex={-1}
      >
        <Icon name="plus" size={16} />
      </button>
    </span>
  );
}

function Thumb({ file }) {
  const [url, setUrl] = useState("");

  useEffect(() => {
    const u = URL.createObjectURL(file);
    setUrl(u);
    return () => URL.revokeObjectURL(u);
  }, [file]);

  return url ? <img src={url} alt="" /> : null;
}
