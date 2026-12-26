import { useState } from "react";
import { get, patch, post } from "../api";
import Icon from "../icons";
import { Field, formToObject, initials, Loading, Modal, useLoad, useModal, useToast } from "../ui";
import { hours, VsCatalog } from "./Reports";

const CHANNELS = [["email", "Email"], ["whatsapp", "WhatsApp"], ["email_and_whatsapp", "Email and WhatsApp"], ["online_store", "Online store"]];
const CHANNEL_ICON = { email: "mail", whatsapp: "chat", email_and_whatsapp: "chat", online_store: "globe" };

export default function Vendors() {
  const toast = useToast();
  const [modal, open] = useModal();
  const [showInactive, setShowInactive] = useState(false);
  const { data, error, reload } = useLoad(async () => {
    // Keep inactive vendors available only in the separate Inactive view.
    const [list, scores] = await Promise.all([get("/vendors?include_inactive=true"), get("/reports/vendors").catch(() => [])]);
    return list.map((v) => ({ ...v, score: scores.find((s) => s.vendor_id === v.id) }));
  }, []);

  const form = (v = {}) => open((close) => (
    <Modal title={v.id ? `Edit ${v.name}` : "Add a vendor"} ok={v.id ? "Save changes" : "Add vendor"} wide onClose={close}
      onSubmit={async (fd) => {
        const o = formToObject(fd, { numbers: ["priority"], lists: ["cities"] });
        o.categories = ["*"];
        o.active = fd.get("active") === "on";
        if (v.id) await patch(`/vendors/${v.id}`, o); else await post("/vendors", o);
        toast(v.id ? (o.active ? "Vendor updated" : "Vendor deactivated") : "Vendor added");
        reload();
      }}>
      <div className="grid">
        <Field name="name" label="Shop / supplier name" value={v.name} required />
        <Field name="contact_name" label="Contact person" value={v.contact_name} />
        <Field name="channel" label="Send requests by" value={v.channel || "email"} options={CHANNELS}
          hint="Email requests are sent when the purchase plan is approved. SMTP must be configured on the API server." />
        <Field name="email" label="Email" type="email" value={v.email} hint="Required when the channel includes Email." />
        <Field name="whatsapp" label="WhatsApp number" value={v.whatsapp} placeholder="+14165550123" />
        <Field name="priority" label="Priority (1 = first choice)" type="number" min={1} value={v.priority ?? 100} />
        <label className="field vendor-active-field"><span>Vendor status</span><span className="vendor-active-control"><input type="checkbox" name="active" defaultChecked={v.active ?? true} /><span><b>Active vendor</b><small>Only active vendors are considered for new purchase requests.</small></span></span></label>
        <Field name="cities" label="Cities served (comma separated, leave empty for everywhere)" value={(v.cities || []).join(", ")} wide placeholder="Toronto, Mumbai" />
        <Field name="notes" label="Notes" type="textarea" value={v.notes} wide />
      </div>
    </Modal>
  ));

  const activeVendors = (data || []).filter((v) => v.active !== false);
  const inactiveVendors = (data || []).filter((v) => v.active === false);
  const visibleVendors = showInactive ? inactiveVendors : activeVendors;

  return (
    <>
      <div className="page-head vendor-page-head">
        <div><p className="eyebrow">Setup / Procurement</p><h1>Vendor management</h1><p className="muted">Manage the suppliers who receive purchase requests, compare their responses, and keep your preferred vendors up to date.</p></div>
        <div className="actions"><button className="btn primary" onClick={() => form()}><Icon name="plus" size={16} />Add vendor</button></div>
      </div>
      {!data ? <Loading error={error} retry={reload} /> : (
        <>
          <section className="vendor-overview">
            <div className="vendor-overview-icon"><Icon name="store" size={21} /></div>
            <div className="vendor-overview-copy"><small>ACTIVE SUPPLIERS</small><strong>{activeVendors.length}</strong><span>Available for new purchase requests</span></div>
            <div className="vendor-overview-note"><Icon name="check" size={17} /><span>Inactive vendors stay in a separate view and are not considered for new purchase requests.</span></div>
          </section>
          <section className="vendor-directory card">
            <div className="card-head vendor-directory-head">
              <div><h2>Supplier directory</h2><p className="muted">{showInactive ? "Inactive vendors are kept separate from your active supplier list." : "Your active vendors and their purchasing performance."}</p></div>
              <div className="vendor-directory-controls"><div className="vendor-view-switch"><button className={!showInactive ? "on" : ""} onClick={() => setShowInactive(false)}>Active <b>{activeVendors.length}</b></button><button className={showInactive ? "on" : ""} onClick={() => setShowInactive(true)}>Inactive <b>{inactiveVendors.length}</b></button></div><span className="vendor-count">{visibleVendors.length} {visibleVendors.length === 1 ? "vendor" : "vendors"}</span></div>
            </div>
            {visibleVendors.length ? (
              <div className="table-wrap">
                <table className="vendor-table">
                  <thead><tr><th>Vendor</th><th>Contact details</th><th>Request channel</th><th>Service area</th><th>Performance</th><th>Priority</th><th></th></tr></thead>
                  <tbody>{visibleVendors.map((v) => (
                    <tr key={v.id}>
                      <td><div className="vendor-name-cell"><i className="vlogo">{initials(v.name)}</i><span><strong>{v.name}</strong><small><i className={`vendor-live-dot ${v.active === false ? "off" : ""}`} />{v.active === false ? "Inactive" : "Active"}</small></span></div></td>
                      <td><div className="vendor-contact-cell">{v.contact_name && <span>{v.contact_name}</span>}{v.email && <small><Icon name="mail" size={13} />{v.email}</small>}{v.whatsapp && <small><Icon name="phone" size={13} />{v.whatsapp}</small>}{!v.contact_name && !v.email && !v.whatsapp && <small className="muted">No contact details</small>}</div></td>
                      <td><span className="vendor-channel"><Icon name={CHANNEL_ICON[v.channel] || "mail"} size={15} />{(CHANNELS.find(([k]) => k === v.channel) || [0, v.channel || "Email"])[1]}</span></td>
                      <td><span className="vendor-area">{(v.cities || []).join(", ") || "All locations"}</span></td>
                      <td><VendorPerformance s={v.score} /></td>
                      <td><span className="vendor-priority">#{v.priority ?? 100}</span></td>
                      <td><button className="btn ghost sm vendor-edit" onClick={() => form(v)}><Icon name="edit" size={14} />Edit</button></td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            ) : (
              <div className="vendor-empty"><span><Icon name="store" size={25} /></span>{showInactive ? <><h3>No inactive vendors</h3><p className="muted">All your vendors are currently active.</p></> : <><h3>No active vendors</h3><p className="muted">Add a vendor to make them available for new purchase requests.</p><button className="btn primary" onClick={() => form()}><Icon name="plus" size={15} />Add your first vendor</button></>}</div>
            )}
          </section>
        </>
      )}
      {modal}
    </>
  );
}

function VendorPerformance({ s }) {
  if (!s || !s.asked) return <span className="vendor-no-performance">No requests yet</span>;
  return <span className="vendor-performance"><b>{s.replied}/{s.asked}</b><small>Replies · {s.won} won</small><small>{hours(s.median_reply_hours)} avg. reply</small><small>Price <VsCatalog x={s.vs_catalog} /></small></span>;
}
