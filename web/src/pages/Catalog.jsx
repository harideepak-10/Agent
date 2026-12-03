import { del, get, patch, post } from "../api";
import { Field, formToObject, Loading, Modal, money, qty, useLoad, useModal, useToast, words } from "../ui";

const RULES = [["fixed", "Fixed number"], ["per_bed", "Per bed"], ["per_guest", "Per guest"], ["per_bedroom", "Per bedroom"],
  ["per_bedroom_plus_one", "Per bedroom + 1"], ["per_bathroom", "Per bathroom"]];
const ruleText = (i) => i.qty_rule === "fixed" ? `${qty(i.qty)}` : i.qty_rule === "per_bedroom_plus_one" ? `${qty(i.qty)} per bedroom + 1` : `${qty(i.qty)} ${words(i.qty_rule)}`;

export default function Catalog() {
  const toast = useToast();
  const [modal, open] = useModal();
  const { data, error, reload } = useLoad(() => get("/catalog"), []);

  const remove = (i) => open((close) => (
    <Modal title={`Delete ${i.name}?`} danger ok="Delete" onClose={close}
      text="It's removed from every property's checklist. Past inspections and orders that used it keep their history."
      onSubmit={async () => { await del(`/catalog/${i.id}`); toast(`${i.name} deleted`); reload(); }} />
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
        <Field name="store_sku" label="Online store SKU" value={i.store_sku} />
        <Field name="description" label="Description" type="textarea" value={i.description} wide />
      </div>
    </Modal>
  ));

  return (
    <>
      <div className="page-head">
        <div><h1>Catalog</h1><p className="muted">What every guest-ready property needs. Quantities scale with each property's size.</p></div>
        <div className="actions"><button className="btn primary" onClick={() => form()}>Add item</button></div>
      </div>
      {!data ? <Loading error={error} retry={reload} /> : (
        <div className="panel table-wrap"><table>
          <thead><tr><th>Item</th><th>Category</th><th>How many</th><th className="num">Est. price</th><th>Store SKU</th><th /></tr></thead>
          <tbody>{data.map((i) => (
            <tr key={i.id}>
              <td><strong>{i.name}</strong><div className="muted">{i.description}</div></td>
              <td>{i.category}</td><td>{ruleText(i)}</td>
              <td className="num">{money(i.unit_price_estimate)}</td><td>{i.store_sku}</td>
              <td style={{ whiteSpace: "nowrap" }}><button className="btn ghost sm" onClick={() => form(i)}>Edit</button>{" "}
                <button className="btn danger sm" onClick={() => remove(i)}>Delete</button></td>
            </tr>))}</tbody>
        </table></div>
      )}
      {modal}
    </>
  );
}
