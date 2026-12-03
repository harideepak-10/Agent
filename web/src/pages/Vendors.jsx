import { get, patch, post } from "../api";
import { Check, Field, formToObject, Loading, Modal, useLoad, useModal, useToast } from "../ui";

const CHANNELS = [["email", "Email"], ["whatsapp", "WhatsApp"], ["email_and_whatsapp", "Email and WhatsApp"], ["online_store", "Online store"]];

export default function Vendors() {
  const toast = useToast();
  const [modal, open] = useModal();
  const { data, error, reload } = useLoad(() => get("/vendors?include_inactive=true"), []);

  const form = (v = {}) => open((close) => (
    <Modal title={v.id ? `Edit ${v.name}` : "Add a vendor"} ok={v.id ? "Save" : "Add vendor"} wide onClose={close}
      onSubmit={async (fd) => {
        const o = formToObject(fd, { numbers: ["priority"], bools: ["active"], lists: ["categories", "cities"] });
        if (!o.categories.length) o.categories = ["*"];
        if (v.id) await patch(`/vendors/${v.id}`, o); else await post("/vendors", o);
        toast(v.id ? "Vendor saved" : "Vendor added"); reload();
      }}>
      <div className="grid">
        <Field name="name" label="Shop / supplier name" value={v.name} required />
        <Field name="contact_name" label="Contact person" value={v.contact_name} />
        <Field name="channel" label="Send requests by" value={v.channel || "email"} options={CHANNELS} />
        <Field name="email" label="Email" type="email" value={v.email} />
        <Field name="whatsapp" label="WhatsApp number" value={v.whatsapp} placeholder="+919876543210" />
        <Field name="priority" label="Priority (lower is preferred)" type="number" value={v.priority ?? 100} />
        <Field name="categories" label="Categories (comma separated, * for everything)" value={(v.categories || ["*"]).join(", ")} wide placeholder="Safety, Linen, Kitchen" />
        <Field name="cities" label="Cities served (leave empty for everywhere)" value={(v.cities || []).join(", ")} wide />
        <div><Check name="active" label="Active" checked={v.active ?? true} /></div>
        <Field name="notes" label="Notes" type="textarea" value={v.notes} wide />
      </div>
    </Modal>
  ));

  return (
    <>
      <div className="page-head">
        <div><h1>Vendors</h1><p className="muted">Shops and suppliers that purchase requests are sent to.</p></div>
        <div className="actions"><button className="btn primary" onClick={() => form()}>Add vendor</button></div>
      </div>
      {!data ? <Loading error={error} retry={reload} /> : (
        <div className="panel table-wrap">{data.length ? (
          <table>
            <thead><tr><th>Name</th><th>Contact</th><th>Sends by</th><th>Categories</th><th>Cities</th><th className="num">Priority</th><th /></tr></thead>
            <tbody>{data.map((v) => (
              <tr key={v.id}>
                <td><strong>{v.name}</strong>{!v.active && <> <span className="chip">Inactive</span></>}</td>
                <td>{v.contact_name}<div className="muted">{v.email} {v.whatsapp}</div></td>
                <td>{(CHANNELS.find(([k]) => k === v.channel) || [0, v.channel])[1]}</td>
                <td>{(v.categories || []).join(", ").replace("*", "Everything")}</td>
                <td>{(v.cities || []).join(", ") || "Everywhere"}</td>
                <td className="num">{v.priority}</td>
                <td><button className="btn ghost sm" onClick={() => form(v)}>Edit</button></td>
              </tr>))}</tbody>
          </table>
        ) : <div className="empty">No vendors yet. Purchase requests need at least one.<br /><button className="btn primary" onClick={() => form()}>Add a vendor</button></div>}
        </div>
      )}
      {modal}
    </>
  );
}
