import { useMemo, useState } from "react";
import { del, get, patch, post, upload } from "../api";
import Icon from "../icons";
import { Field, formToObject, Loading, Modal, money, qty, useLoad, useModal, useToast, words } from "../ui";

const RULES = [["fixed", "Fixed number"], ["per_bed", "Per bed"], ["per_guest", "Per guest"], ["per_bedroom", "Per bedroom"],
  ["per_bedroom_plus_one", "Per bedroom + 1"], ["per_bathroom", "Per bathroom"]];
const ruleText = (i) => i.qty_rule === "fixed" ? `${qty(i.qty)}` : i.qty_rule === "per_bedroom_plus_one" ? `${qty(i.qty)} per bedroom + 1` : `${qty(i.qty)} ${words(i.qty_rule)}`;

export default function Catalog() {
  const toast = useToast();
  const [modal, open] = useModal();
  const { data, error, reload } = useLoad(() => get("/catalog"), []);
  const [q, setQ] = useState("");
  const groups = useMemo(() => {
    const t = q.trim().toLowerCase();
    const g = {};
    for (const i of data || []) if (!t || `${i.name} ${i.category} ${i.description || ""} ${i.search_name || ""}`.toLowerCase().includes(t)) (g[i.category] ||= []).push(i);
    return Object.entries(g).sort(([a], [b]) => a.localeCompare(b));
  }, [data, q]);

  const remove = (i) => open((close) => (
    <Modal title={`Delete ${i.name}?`} danger ok="Delete" onClose={close}
      text="It's removed from every property's checklist. Past inspections and orders that used it keep their history."
      onSubmit={async () => { await del(`/catalog/${i.id}`); toast(`${i.name} deleted`); reload(); }} />
  ));

  const importList = () => open((close) => (
    <Modal title="Import the master item list" ok="Import" onClose={close}
      text="Upload a CSV with these columns: name, category, price, rule, qty, store, link, item_type, decor. Items with the same name are updated."
      onSubmit={async (fd) => {
        const file = fd.get("file");
        if (!file || !file.size) throw new Error("Choose a CSV file first");
        const body = new FormData();
        body.append("file", file);
        const res = await upload(`/catalog/import?replace=${fd.has("replace")}`, body);
        toast(`Imported: ${res.created} new, ${res.updated} updated${res.errors?.length ? `, ${res.errors.length} row(s) skipped. ${res.errors[0]}` : ""}`,
          res.errors?.length ? "error" : "");
        reload();
      }}>
      <label className="field wide">CSV file<input type="file" name="file" accept=".csv,text/csv" required /></label>
      <label className="check"><input type="checkbox" name="replace" />Replace the whole list (items that aren't in the file are hidden)</label>
    </Modal>
  ));

  const form = (i = {}) => open((close) => (
    <Modal title={i.id ? `Edit ${i.name}` : "Add a catalog item"} ok="Save" wide onClose={close}
      onSubmit={async (fd) => {
        const o = formToObject(fd, { numbers: ["qty", "unit_price_estimate"] });
        o.condition_field = null;
        o.condition_value = null;
        if (i.id) await patch(`/catalog/${i.id}`, o); else await post("/catalog", o);
        toast("Catalog saved"); reload();
      }}>
      <div className="grid">
        {!i.id && <Field name="key" label="Key" required placeholder="door_mat" />}
        <Field name="name" label="Name" value={i.name} required />
        <Field name="category" label="Category" value={i.category} required />
        <Field name="unit" label="Unit" value={i.unit || "pcs"} />
        <Field name="qty_rule" label="How many" value={i.qty_rule || "fixed"} options={RULES} />
        <Field name="qty" label="Quantity" type="number" step="0.5" min={0} value={i.qty ?? 1} />
        <Field name="unit_price_estimate" label="Price each (what vendors are asked to supply it at)" type="number" min={0.01} step="0.01" value={i.unit_price_estimate || ""} required />
        <Field name="search_name" label="Search online as (optional)" value={i.search_name} wide
          placeholder="e.g. Prestige PKOSS 1.5L electric kettle"
          hint="Brand or exact product the agent looks for in the online shops. Leave empty to search by the item name." />
        <Field name="store_sku" label="Online store SKU" value={i.store_sku} />
        <Field name="description" label="Description" type="textarea" value={i.description} wide />
      </div>
    </Modal>
  ));

  return (
    <>
      <div className="page-head">
        <div><p className="eyebrow">Setup</p><h1>Catalog</h1><p className="muted">What every guest-ready property needs. Quantities scale with each property's size.</p></div>
        <div className="actions"><button className="btn ghost" onClick={importList}>Import list</button>
          <button className="btn primary" onClick={() => form()}><Icon name="plus" size={16} />Add item</button></div>
      </div>
      {!data ? <Loading error={error} retry={reload} /> : <>
        <div className="filters">
          <label className="search"><Icon name="search" />
            <input type="search" placeholder={`Search ${data.length} items`} value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search catalog" /></label>
        </div>
        {groups.length ? groups.map(([cat, items]) => (
          <section key={cat} className="card cat-block">
            <header className="card-head"><h2>{cat} <small>{items.length} {items.length === 1 ? "item" : "items"}</small></h2></header>
            <div className="table-wrap"><table>
              <thead><tr><th>Item</th><th>How many</th><th className="num">Price each</th><th>Searched online as</th><th /></tr></thead>
              <tbody>{items.map((i) => (
                <tr key={i.id}>
                  <td><strong>{i.name}</strong>{i.description && <div className="muted">{i.description}</div>}</td>
                  <td>{ruleText(i)} <span className="muted">{i.unit}</span></td>
                  <td className="num">{money(i.unit_price_estimate)}</td><td>{i.search_name || <span className="muted">Item name</span>}</td>
                  <td className="num"><button className="icon-btn" onClick={() => form(i)} aria-label={`Edit ${i.name}`} title="Edit"><Icon name="edit" size={16} /></button>
                    <button className="icon-btn" onClick={() => remove(i)} aria-label={`Delete ${i.name}`} title="Delete"><Icon name="trash" size={16} /></button></td>
                </tr>))}</tbody>
            </table></div>
          </section>))
          : <div className="empty-state"><Icon name="book" size={34} /><h2>{q ? "Nothing matches" : "The catalog is empty"}</h2></div>}
      </>}
      {modal}
    </>
  );
}
