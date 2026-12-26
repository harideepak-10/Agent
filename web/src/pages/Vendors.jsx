import { get, patch, post } from "../api";
import Icon from "../icons";
import { Field, formToObject, initials, Loading, Modal, useLoad, useModal, useToast } from "../ui";
import { hours, VsCatalog } from "./Reports";

const CHANNELS = [["email", "Email"], ["whatsapp", "WhatsApp"], ["email_and_whatsapp", "Email and WhatsApp"], ["online_store", "Online store"]];
const CHANNEL_ICON = { email: "mail", whatsapp: "chat", email_and_whatsapp: "chat", online_store: "globe" };

export default function Vendors() {
  const toast = useToast();
  const [modal, open] = useModal();
  const { data, error, reload } = useLoad(async () => {
    const [list, scores] = await Promise.all([get("/vendors?include_inactive=true"), get("/reports/vendors").catch(() => [])]);
    return list.map((v) => ({ ...v, score: scores.find((s) => s.vendor_id === v.id) }));
  }, []);

  const form = (v = {}) => open((close) => (
    <Modal title={v.id ? `Edit ${v.name}` : "Add a vendor"} ok={v.id ? "Save" : "Add vendor"} wide onClose={close}
      onSubmit={async (fd) => {
        const o = formToObject(fd, { numbers: ["priority"], lists: ["cities"] });
        o.categories = ["*"];
        o.active = fd.get("active") === "on";
        if (v.id) await patch(`/vendors/${v.id}`, o); else await post("/vendors", o);
        toast(v.id ? "Vendor saved" : "Vendor added"); reload();
      }}>
      <div className="grid">
        <Field name="name" label="Shop / supplier name" value={v.name} required />
        <Field name="contact_name" label="Contact person" value={v.contact_name} />
        <Field name="channel" label="Send requests by" value={v.channel || "email"} options={CHANNELS}
          hint="Email requests are sent when the purchase plan is approved. SMTP must be configured on the API server." />
        <Field name="email" label="Email" type="email" value={v.email}
          hint="Required when the channel includes Email." />
        <Field name="whatsapp" label="WhatsApp number" value={v.whatsapp} placeholder="+14165550123" />
        <Field name="priority" label="Priority (1 = first choice)" type="number" min={1} value={v.priority ?? 100} />
        <label className="field"><span>Active</span><input type="checkbox" name="active" defaultChecked={v.active ?? true} /><small className="muted">Only active vendors are considered for new purchase requests.</small></label>
        <Field name="cities" label="Cities served (comma separated, leave empty for everywhere)" value={(v.cities || []).join(", ")} wide placeholder="Toronto, Mumbai" />
        <Field name="notes" label="Notes" type="textarea" value={v.notes} wide />
      </div>
    </Modal>
  ));

  return (
    <>
      <div className="page-head">
        <div><p className="eyebrow">Setup</p><h1>Vendors</h1><p className="muted">Shops and suppliers that purchase requests go to. Email requests are sent after the purchase plan is approved, provided SMTP is configured. Every active vendor serving a property's city can be asked to quote, and you pick the best price.</p></div>
        <div className="actions"><button className="btn primary" onClick={() => form()}><Icon name="plus" size={16} />Add vendor</button></div>
      </div>
      {!data ? <Loading error={error} retry={reload} /> : data.length ? (
        <div className="cards">{data.map((v, i) => (
          <article key={v.id} className="vcard" style={{ "--i": i }}>
            <div className="vcard-top">
              <i className="vlogo">{initials(v.name)}</i>
              <span><h3>{v.name}</h3><small>{v.contact_name || "No contact person"}</small></span>
            </div>
            <div className="vmeta">
              <span><Icon name={CHANNEL_ICON[v.channel] || "mail"} size={15} /><span>{(CHANNELS.find(([k]) => k === v.channel) || [0, v.channel])[1]}</span></span>
              {v.email && <span><Icon name="mail" size={15} /><span>{v.email}</span></span>}
              {v.whatsapp && <span><Icon name="phone" size={15} /><span>{v.whatsapp}</span></span>}
              <span><Icon name="pin" size={15} /><span>{(v.cities || []).join(", ") || "Everywhere"}</span></span>
            </div>
            <Scorecard s={v.score} />
            <div className="vfoot"><span className="prio">Priority<b>{v.priority}</b></span><span className={`status ${v.active ? "good" : "muted"}`}>{v.active ? "Active" : "Inactive"}</span>
              <button className="btn ghost sm" onClick={() => form(v)}><Icon name="edit" size={14} />Edit</button></div>
          </article>))}
        </div>
      ) : (
        <div className="empty-state"><Icon name="store" size={34} /><h2>No vendors yet</h2>
          <p className="muted">Purchase requests need at least one vendor.</p><button className="btn primary" onClick={() => form()}>Add a vendor</button></div>
      )}
      {modal}
    </>
  );
}

/** How the vendor has done so far, from the requests sent to them. */
function Scorecard({ s }) {
  if (!s || !s.asked) return <p className="score none">No requests sent yet.</p>;
  return (
    <dl className="score">
      <div><dt>Replied</dt><dd>{s.replied} of {s.asked}</dd></div>
      <div><dt>Reply time</dt><dd>{hours(s.median_reply_hours)}</dd></div>
      <div><dt>Orders won</dt><dd>{s.won}</dd></div>
      <div><dt>Prices</dt><dd><VsCatalog x={s.vs_catalog} /></dd></div>
    </dl>
  );
}
