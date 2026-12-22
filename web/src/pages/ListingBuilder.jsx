import { useEffect, useMemo, useState } from "react";
import { get, patch, post, upload, del } from "../api";
import { useAuth, STAFF } from "../auth";
import Icon from "../icons";
import { Loading, useLoad, useToast } from "../ui";

const statusLabel = { draft: "Draft", approved: "Approved", guesty_created: "Created in Guesty · Unlisted", published: "Live in Guesty", rejected: "Needs changes" };

export default function ListingBuilder({ propertyId }) {
  const toast = useToast();
  const { can } = useAuth();
  const staff = can(...STAFF);
  const { data, error, reload } = useLoad(() => get(`/properties/${propertyId}/listings`), [propertyId]);
  const [selectedId, setSelectedId] = useState(null);
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  const selected = useMemo(() => data?.find((x) => x.id === selectedId) || data?.[0] || null, [data, selectedId]);

  useEffect(() => {
    if (selected && selected.id !== selectedId) setSelectedId(selected.id);
  }, [selected, selectedId]);
  useEffect(() => {
    if (selected) setForm({
      title: selected.title, nickname: selected.nickname, summary: selected.summary, description: selected.description,
      nightly_rate: selected.nightly_rate ?? "", currency: selected.currency || "", timezone: selected.timezone || "",
      min_nights: selected.min_nights ?? 1, max_nights: selected.max_nights ?? 45,
    });
  }, [selected?.id, selected?.updated_at]);

  if (!data) return <Loading error={error} retry={reload} />;

  const run = async (fn, success) => {
    setBusy(true);
    try { await fn(); if (success) toast(success); await reload(); }
    catch (e) { toast(e.message, "error"); }
    finally { setBusy(false); }
  };
  const generate = () => run(async () => {
    const draft = await post(`/properties/${propertyId}/listings/generate`);
    setSelectedId(draft.id);
  }, "Listing draft generated");
  const save = () => run(() => patch(`/listing-drafts/${selected.id}`, form), "Draft saved");
  const uploadPhotos = (files) => {
    const chosen = [...files];
    if (!chosen.length) return;
    run(async () => {
      for (const file of chosen) {
        const fd = new FormData(); fd.append("file", file);
        await upload(`/listing-drafts/${selected.id}/photos`, fd);
      }
    }, chosen.length === 1 ? "Photo uploaded" : `${chosen.length} photos uploaded`);
  };
  const importDrive = () => {
    const folder_url = window.prompt("Paste a publicly shared Google Drive folder URL:");
    if (!folder_url) return;
    run(() => post(`/listing-drafts/${selected.id}/photos/import-drive`, { folder_url }), "Google Drive photos imported");
  };
  const addLink = () => {
    const url = window.prompt("Paste a direct, publicly accessible HTTPS image URL:");
    if (!url) return;
    run(() => post(`/listing-drafts/${selected.id}/photos/link`, { url, source_type: "external" }), "Photo link added");
  };
  const doApprove = () => run(() => post(`/listing-drafts/${selected.id}/approve`), "Listing approved");
  const setAutoPublish = (enabled) => run(() => patch(`/listing-drafts/${selected.id}/auto-publish`, { enabled }), enabled ? "Automatic publishing enabled" : "Automatic publishing disabled");
  const publishNow = () => {
    if (!window.confirm("Publish this listing live through Guesty now?")) return;
    run(() => post(`/listing-drafts/${selected.id}/publish-now`), "Listing published live in Guesty");
  };
  const createGuesty = () => {
    if (!window.confirm("Create this listing in Guesty as UNLISTED? It will not be visible to guests until you use Go live.")) return;
    run(() => post(`/listing-drafts/${selected.id}/publish`), "Listing created in Guesty (unlisted)");
  };
  const goLive = () => {
    if (!window.confirm("Make this listing live on its connected booking channels?")) return;
    run(() => post(`/listing-drafts/${selected.id}/go-live`), "Listing is now live in Guesty");
  };
  const notify = () => run(() => post(`/listing-drafts/${selected.id}/notify-angel-host`), "Angel Host notification sent");
  const removePhoto = (photo) => {
    if (!window.confirm("Remove this photo from the listing draft?")) return;
    run(() => del(`/listing-drafts/${selected.id}/photos/${photo.id}`), "Photo removed");
  };
  const updatePhoto = (photo, body) => run(() => patch(`/listing-drafts/${selected.id}/photos/${photo.id}`, body), "Photo updated");

  return (
    <div className="listing-builder">
      <div className="panel">
        <div className="panel-head">
          <div><p className="eyebrow">Listing Builder Agent</p><h2>Property listing drafts</h2><p className="muted">Create a grounded listing, review it, add actual property photos, then send it to Guesty.</p></div>
          {staff && <button className="btn primary" disabled={busy} onClick={generate}><Icon name="sparkle" size={16} />Generate draft</button>}
        </div>
        {data.length === 0 ? <div className="calm"><Icon name="clipboard" size={26} /><p>No listing drafts yet. Generate a draft from the property's saved details.</p></div> : (
          <div className="listing-workspace">
            <aside className="listing-draft-list" aria-label="Listing drafts">
              {data.map((d) => <button key={d.id} className={`listing-draft-choice ${selected?.id === d.id ? "active" : ""}`} onClick={() => setSelectedId(d.id)}>
                <strong>{d.title || "Untitled listing"}</strong><small>{statusLabel[d.status] || d.status}</small><small>{new Date(d.updated_at).toLocaleDateString()}</small>
              </button>)}
            </aside>
            {selected && form && <section className="listing-editor">
              {/** Editing is locked after the draft has been sent to Guesty to avoid local/remote divergence. */}
              <div className="listing-status-row"><span className={`chip ${selected.status === "published" ? "done" : selected.status === "approved" ? "ok" : ""}`}>{statusLabel[selected.status] || selected.status}</span>
                <span className="muted">{selected.ai_used ? "AI-generated" : "Template-generated"}</span></div>
              <div className="listing-booking-settings auto-publish-control">
                <div className="panel-head"><div><p className="eyebrow">Publishing mode</p><h3>Automatic publishing</h3><p className="muted">When ON, the system attempts to create and publish this listing live in Guesty. Required property details, rate, timezone and photos must be complete.</p></div>
                  <label className="field"><span>{selected.auto_publish_enabled ? "ON" : "OFF"}</span><input aria-label="Automatic publishing" type="checkbox" checked={!!selected.auto_publish_enabled} disabled={!staff || busy || selected.status === "published"} onChange={(e) => setAutoPublish(e.target.checked)} /></label>
                </div>
                <p className="muted">Manual publishing is always available below, even when this switch is OFF.</p>
              </div>
              <div className="grid">
                <label className="field">Listing title<input value={form.title} maxLength={200} onChange={(e) => setForm({ ...form, title: e.target.value })} disabled={!staff || ["guesty_created", "published"].includes(selected.status)} /></label>
                <label className="field">Internal nickname<input value={form.nickname} maxLength={20} onChange={(e) => setForm({ ...form, nickname: e.target.value })} disabled={!staff || ["guesty_created", "published"].includes(selected.status)} /></label>
                <label className="field wide">Short summary<textarea rows={3} value={form.summary} onChange={(e) => setForm({ ...form, summary: e.target.value })} disabled={!staff || ["guesty_created", "published"].includes(selected.status)} /></label>
                <label className="field wide">Full description<textarea rows={7} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} disabled={!staff || ["guesty_created", "published"].includes(selected.status)} /></label>
              </div>
              <div className="listing-booking-settings">
                <p className="eyebrow">Guesty booking settings</p>
                <div className="grid">
                  <label className="field">Nightly base rate<input type="number" min="0.01" step="0.01" value={form.nightly_rate} onChange={(e) => setForm({ ...form, nightly_rate: e.target.value })} disabled={!staff || ["guesty_created", "published"].includes(selected.status)} placeholder="Enter local nightly rate" /></label>
                  <label className="field">Currency<input value={form.currency} maxLength={3} onChange={(e) => setForm({ ...form, currency: e.target.value.toUpperCase() })} disabled={!staff || ["guesty_created", "published"].includes(selected.status)} placeholder="e.g. CAD / INR" /></label>
                  <label className="field">Timezone<input value={form.timezone} onChange={(e) => setForm({ ...form, timezone: e.target.value })} disabled={!staff || ["guesty_created", "published"].includes(selected.status)} placeholder="e.g. America/Toronto" /></label>
                  <label className="field">Minimum nights<input type="number" min="1" max="365" value={form.min_nights} onChange={(e) => setForm({ ...form, min_nights: e.target.value })} disabled={!staff || ["guesty_created", "published"].includes(selected.status)} /></label>
                  <label className="field">Maximum nights<input type="number" min="1" max="365" value={form.max_nights} onChange={(e) => setForm({ ...form, max_nights: e.target.value })} disabled={!staff || ["guesty_created", "published"].includes(selected.status)} /></label>
                </div>
                <p className="muted">Confirm the nightly rate, currency and local timezone with the operations team before sending this listing to Guesty.</p>
              </div>
              <div className="listing-facts">
                <div><small>Location</small><strong>{[selected.location?.city, selected.location?.state, selected.location?.country].filter(Boolean).join(", ") || "Not provided"}</strong></div>
                <div><small>Accommodation</small><strong>{selected.accommodation?.bedrooms ?? 0} bedrooms · {selected.accommodation?.bathrooms ?? 0} bathrooms · {selected.accommodation?.max_guests ?? 0} guests</strong></div>
                <div><small>Verified amenities</small><strong>{selected.amenities?.length ? selected.amenities.join(", ") : "No amenities recorded"}</strong></div>
              </div>
              {selected.missing_information?.length > 0 && <div className="listing-warning"><strong>Information to confirm</strong><ul>{selected.missing_information.map((x, i) => <li key={i}>{x}</li>)}</ul></div>}
              {selected.approved_by && <p className="muted">Approved by {selected.approved_by}{selected.approved_at ? ` · ${new Date(selected.approved_at).toLocaleString()}` : ""}</p>}
              {staff && <div className="listing-actions">
                {!['guesty_created', 'published'].includes(selected.status) && <>
                  <button className="btn ghost" disabled={busy} onClick={save}>Save edits</button>
                  {selected.status === "draft" && <button className="btn primary" disabled={busy} onClick={doApprove}>Approve draft</button>}
                  {selected.status === "approved" && <button className="btn primary" disabled={busy} onClick={createGuesty}>Create in Guesty (unlisted)</button>}
                </>}
                {selected.status !== "published" && <button className="btn primary" disabled={busy} onClick={publishNow}>Publish Now</button>}
                {selected.status === "guesty_created" && <button className="btn ghost" disabled={busy} onClick={goLive}>Go live</button>}
                {selected.guesty_listing_id && <button className="btn ghost" disabled={busy || !!selected.angel_host_notified_at} onClick={notify}>{selected.angel_host_notified_at ? "Angel Host notified" : "Notify Angel Host"}</button>}
              </div>}
              {selected.guesty_listing_id && <p className="muted listing-guest-id">Guesty listing ID: <strong>{selected.guesty_listing_id}</strong></p>}
              {selected.status === "guesty_created" && <p className="muted">The listing exists in Guesty but remains unlisted. The onboarding checklist must be complete before Go live.</p>}
              <div className="listing-photo-panel">
                <div className="panel-head"><div><h3>Property photos</h3><p className="muted">Use the real property photos. Re-shoots can replace earlier photos.</p></div>
                  {staff && !["guesty_created", "published"].includes(selected.status) && <div className="pr-actions"><label className="btn ghost sm">Upload photos<input type="file" accept="image/jpeg,image/png,image/webp,image/heic,image/heif" multiple hidden onChange={(e) => { uploadPhotos(e.target.files); e.target.value = ""; }} /></label><button className="btn ghost sm" onClick={importDrive}>Import Drive folder</button><button className="btn ghost sm" onClick={addLink}>Add image URL</button></div>}
                </div>
                {selected.photos?.length > 0 && selected.photos.length < 5 && <p className="muted">Guesty recommends at least five photos, including interior and exterior views. You currently have {selected.photos.length}.</p>}
                {selected.photos?.length ? <div className="listing-photos">{selected.photos.map((ph) => <article className="listing-photo" key={ph.id}>
                  <img src={ph.url} alt={ph.caption || "Property photo"} />
                  <div><small>{ph.source_type === "google_drive" ? "Google Drive link" : ph.source_type === "upload" ? "Uploaded" : "External link"}</small>
                    <input aria-label="Photo caption" placeholder="Photo caption" defaultValue={ph.caption || ""} onBlur={(e) => { if (e.target.value !== (ph.caption || "")) updatePhoto(ph, { caption: e.target.value }); }} />
                    <div className="photo-actions">{ph.is_cover ? <span className="chip ok">Cover</span> : <button className="btn ghost sm" onClick={() => updatePhoto(ph, { is_cover: true })}>Set cover</button>}
                      {staff && !["guesty_created", "published"].includes(selected.status) && <button className="btn danger sm" onClick={() => removePhoto(ph)} aria-label="Remove photo"><Icon name="trash" size={14} /></button>}</div>
                  </div>
                </article>)}</div> : <p className="muted">No listing photos uploaded yet.</p>}
              </div>
            </section>}
          </div>
        )}
      </div>
    </div>
  );
}
