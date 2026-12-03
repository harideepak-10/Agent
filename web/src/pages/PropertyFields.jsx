import { Check, Field } from "../ui";

export const PROPERTY_NUMBERS = { numbers: ["bedrooms", "bathrooms", "beds", "max_guests"], bools: ["has_kitchen", "self_checkin"] };

export default function PropertyFields({ p = {} }) {
  return (
    <div className="grid">
      {!p.id && <Field name="code" label="Property code" required placeholder="GOA-0142" />}
      <Field name="name" label="Name" value={p.name} required />
      <Field name="property_type" label="Type" value={p.property_type} placeholder="villa, apartment…" />
      <Field name="bedrooms" label="Bedrooms" type="number" min={0} value={p.bedrooms} required />
      <Field name="bathrooms" label="Bathrooms" type="number" min={0} step="0.5" value={p.bathrooms} required />
      <Field name="beds" label="Beds" type="number" min={0} value={p.beds} required />
      <Field name="max_guests" label="Max guests" type="number" min={1} value={p.max_guests} required />
      <div className="wide" style={{ display: "flex", gap: 20, flexWrap: "wrap" }}>
        <Check name="has_kitchen" label="Has a kitchen" checked={p.has_kitchen ?? true} />
        <Check name="self_checkin" label="Already has smart lock / keypad" checked={p.self_checkin ?? false} />
      </div>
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
      <Field name="notes" label="Notes" type="textarea" value={p.notes} wide />
    </div>
  );
}
