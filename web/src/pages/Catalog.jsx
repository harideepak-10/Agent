import { get, patch, post } from "../api";
import { Check, Field, formToObject, Loading, Modal, money, qty, useLoad, useModal, useToast, words } from "../ui";

const RULES = [["fixed", "Fixed number"], ["per_bed", "Per bed"], ["per_guest", "Per guest"], ["per_bedroom", "Per bedroom"],
  ["per_bedroom_plus_one", "Per bedroom + 1"], ["per_bathroom", "Per bathroom"]];
const ruleText = (i) => i.qty_rule === "fixed" ? `${qty(i.qty)}` : i.qty_rule === "per_bedroom_plus_one" ? `${qty(i.qty)} per bedroom + 1` : `${qty(i.qty)} ${words(i.qty_rule)}`;

export default function Catalog() {
  const toast = useToast();
  const [modal, open] = useModal();
  const { data, error, reload } = useLoad(() => get("/catalog?include_inactive=true"), []);

  const form = (i = {}) => open((close) => (
    <Modal title={i.id ? `Edit ${i.name}` : "Add a catalog item"} ok="Save" wide onClose={close}
      onSubmit={async (fd) => {
        const o = formToObject(fd, { numbers: ["qty", "unit_price_estimate"], bools: ["active"] });
        o.condition_value = o.condition_field ? o.condition_value === "true" : null;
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
        <Field name="condition_field" label="Only when" value={i.condition_field || ""} options={[["", "Always"], ["has_kitchen", "Property has a kitchen"], ["self_checkin", "Self check-in"]]} />
        <Field name="condition_value" label="…is" value={i.condition_value === false ? "false" : "true"} options={[["true", "Yes"], ["false", "No"]]} />
        <Field name="unit_price_estimate" label="Estimated price each" type="number" min={0.01} step="0.01" value={i.unit_price_estimate || ""} required />
        <Field name="store_sku" label="Online store SKU" value={i.store_sku} />
        <div><Check name="active" label="Active" checked={i.active ?? true} /></div>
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
          <thead><tr><th>Item</th><th>Category</th><th>How many</th><th>Only when</th><th className="num">Est. price</th><th>Store SKU</th><th /></tr></thead>
          <tbody>{data.map((i) => (
            <tr key={i.id}>
              <td><strong>{i.name}</strong>{!i.active && <> <span className="chip">Inactive</span></>}<div className="muted">{i.description}</div></td>
              <td>{i.category}</td><td>{ruleText(i)}</td>
              <td>{i.condition_field ? `${words(i.condition_field)} = ${i.condition_value ? "yes" : "no"}` : "Always"}</td>
              <td className="num">{money(i.unit_price_estimate)}</td><td>{i.store_sku}</td>
              <td><button className="btn ghost sm" onClick={() => form(i)}>Edit</button></td>
            </tr>))}</tbody>
        </table></div>
      )}
      {modal}
    </>
  );
}
