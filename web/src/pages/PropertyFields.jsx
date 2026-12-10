import { useEffect, useRef, useState } from "react";
import { del, upload } from "../api";
import Icon from "../icons";
import { Field, formToObject } from "../ui";

export const PROPERTY_NUMBERS = { numbers: ["bedrooms", "bathrooms", "beds", "max_guests", "reinspect_every_days"] };
const MAX_MB = 10;

/** The property fields of a submitted form, without the photo inputs. */
export function propertyBody(fd) {
  const o = formToObject(fd, PROPERTY_NUMBERS);
  delete o.photo; delete o.remove_photo;
  return o;
}

/** Saves the photo chosen in the form (or removes it) once the property exists. */
export async function savePropertyPhoto(id, fd) {
  const file = fd.get("photo");
  if (file && file.size) {
    const form = new FormData();
    form.append("file", file);
    return upload(`/properties/${id}/photo`, form);
  }
  if (fd.get("remove_photo") === "1") return del(`/properties/${id}/photo`);
  return null;
}

export default function PropertyFields({ p = {} }) {
  return (
    <div className="grid">
      <PhotoPicker current={p.has_photo ? p.cover_url : null} />
      {!p.id && <Field name="code" label="Property code" required placeholder="GOA-0142" />}
      <Field name="name" label="Name" value={p.name} required />
      <Field name="property_type" label="Type" value={p.property_type} placeholder="villa, apartment…" />
      <Field name="bedrooms" label="Bedrooms" type="number" min={0} value={p.bedrooms} required />
      <Field name="bathrooms" label="Bathrooms" type="number" min={0} step="0.5" value={p.bathrooms} required />
      <Field name="beds" label="Beds" type="number" min={0} value={p.beds} required />
      <Field name="max_guests" label="Max guests" type="number" min={1} value={p.max_guests} required />
      <Field name="street" label="Street" value={p.street} wide />
      <Field name="unit" label="Unit" value={p.unit} />
      <Field name="city" label="City" value={p.city} />
      <Field name="state" label="State" value={p.state} />
      <Field name="postal_code" label="Postal code" value={p.postal_code} />
      <Field name="country" label="Country" value={p.country ?? "India"} />
      <Field name="owner_name" label="Owner name" value={p.owner_name} />
      <Field name="owner_email" label="Owner email" type="email" value={p.owner_email} />
      <Field name="owner_phone" label="Owner phone" value={p.owner_phone} />
      <Field name="site_contact_name" label="Site contact (for deliveries)" value={p.site_contact_name} />
      <Field name="site_contact_phone" label="Site contact phone" value={p.site_contact_phone} />
      <Field name="reinspect_every_days" label="Inspect again every (days)" type="number" min={0} value={p.reinspect_every_days}
        placeholder={`${p.reinspect_default_days ?? 90} (default)`} hint="Counted from the last inspection once the property is ready. 0 = never." />
      <Field name="notes" label="Notes" type="textarea" value={p.notes} wide />
    </div>
  );
}

/** Cover photo for the property card and banner: pick, preview, change or remove. */
function PhotoPicker({ current }) {
  const input = useRef(null);
  const [preview, setPreview] = useState(null);
  const [removed, setRemoved] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => () => preview && URL.revokeObjectURL(preview), [preview]);

  const pick = (e) => {
    const f = e.target.files[0];
    setError("");
    if (!f) return;
    if (!f.type.startsWith("image/")) { setError("Choose an image file."); e.target.value = ""; return; }
    if (f.size > MAX_MB * 1024 * 1024) { setError(`That photo is over ${MAX_MB} MB. Choose a smaller one.`); e.target.value = ""; return; }
    setPreview(URL.createObjectURL(f));
    setRemoved(false);
  };
  const clear = () => {
    if (input.current) input.current.value = "";
    setPreview(null);
    setRemoved(Boolean(current));
  };
  const shown = preview || (!removed && current);

  return (
    <div className="field wide">
      Cover photo
      <div className={`photo-pick ${shown ? "has" : ""}`}>
        {shown && <img src={shown} alt="Cover photo preview" />}
        <label className="photo-pick-drop">
          <input ref={input} type="file" name="photo" accept="image/jpeg,image/png,image/webp,image/heic" onChange={pick} />
          {!shown && <><Icon name="camera" size={22} /><span><b>Add a cover photo</b><small>Shown on the property card and banner. JPEG, PNG or WEBP, up to {MAX_MB} MB.</small></span></>}
        </label>
        {shown && <div className="photo-pick-actions">
          <button type="button" className="btn glass sm" onClick={() => input.current?.click()}><Icon name="photo" size={14} />Change</button>
          <button type="button" className="btn glass sm" onClick={clear}><Icon name="trash" size={14} />Remove</button>
        </div>}
      </div>
      <input type="hidden" name="remove_photo" value={removed ? "1" : ""} />
      {error ? <span className="form-error">{error}</span>
        : !current && !preview && <span className="muted">Optional. Without one, the newest inspection photo is used.</span>}
    </div>
  );
}
