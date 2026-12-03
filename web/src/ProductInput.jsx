import { useEffect, useId, useState } from "react";
import { get } from "./api";
import { money } from "./ui";

let cache = null;
/** Active catalog products, loaded once per page load. */
export function useCatalog() {
  const [items, setItems] = useState(cache || []);
  useEffect(() => {
    if (cache) return;
    get("/catalog").then((xs) => { cache = xs; setItems(xs); }).catch(() => {});
  }, []);
  return items;
}

export const findProduct = (catalog, name) => catalog.find((c) => c.name.toLowerCase() === String(name || "").trim().toLowerCase());

/** Text box that suggests catalog products as you type. Typing something else is fine too.
 *  onPick(product) is called when a product is chosen or the typed text matches one exactly. */
export default function ProductInput({ value, onChange, onPick, name, placeholder, required, autoFocus }) {
  const catalog = useCatalog();
  const [open, setOpen] = useState(false);
  const [hi, setHi] = useState(0);
  const id = useId();
  const q = String(value || "").trim().toLowerCase();
  const matches = q ? catalog.filter((c) => c.name.toLowerCase().includes(q) || c.category.toLowerCase().includes(q)).slice(0, 8) : catalog.slice(0, 8);

  const pick = (c) => { onChange(c.name); onPick?.(c); setOpen(false); };
  const type = (v) => { onChange(v); setOpen(true); setHi(0); onPick?.(findProduct(catalog, v) || null); };
  const key = (e) => {
    if (!open || !matches.length) return;
    if (e.key === "ArrowDown") { e.preventDefault(); setHi((h) => (h + 1) % matches.length); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setHi((h) => (h - 1 + matches.length) % matches.length); }
    else if (e.key === "Enter") { e.preventDefault(); pick(matches[hi]); }
    else if (e.key === "Escape") setOpen(false);
  };

  return (
    <div className="combo">
      <input name={name} value={value} placeholder={placeholder} required={required} autoFocus={autoFocus} autoComplete="off"
        role="combobox" aria-expanded={open && matches.length > 0} aria-controls={id} aria-autocomplete="list"
        onChange={(e) => type(e.target.value)} onFocus={() => setOpen(true)} onBlur={() => setTimeout(() => setOpen(false), 150)} onKeyDown={key} />
      {open && matches.length > 0 && (
        <ul className="combo-list" id={id} role="listbox">
          {matches.map((c, i) => (
            <li key={c.id} role="option" aria-selected={i === hi} className={i === hi ? "hi" : ""}
              onMouseDown={(e) => { e.preventDefault(); pick(c); }} onMouseEnter={() => setHi(i)}>
              <span>{c.name}<small>{c.category}</small></span><b>{money(c.unit_price_estimate)}</b>
            </li>))}
        </ul>
      )}
    </div>
  );
}
