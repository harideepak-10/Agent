import { API_URL, get, tokenStore } from "../api";
import Icon from "../icons";
import { Loading, money, PrChip, qty, useLoad, useToast } from "../ui";

/** Download a file from the API with the signed-in user's token (a plain link can't send it). */
async function download(path, filename) {
  const res = await fetch(API_URL + path, { headers: { Authorization: `Bearer ${tokenStore.get()}` } });
  if (!res.ok) throw new Error(`Couldn't download the file (${res.status})`);
  const url = URL.createObjectURL(await res.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: filename });
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

const Link = ({ href, children }) => (href ? <a href={href} target="_blank" rel="noopener noreferrer">{children} <Icon name="external" size={12} /></a> : <span className="muted">no link</span>);

/** What was ordered for this property, what the checklist still needs, and the items to buy store by store. */
export default function OrderDocument({ propertyId, code, staff }) {
  const toast = useToast();
  const { data: doc, error, reload } = useLoad(() => get(`/properties/${propertyId}/order-document`), [propertyId]);
  const { data: carts } = useLoad(() => (staff ? get(`/properties/${propertyId}/carts`) : Promise.resolve([])), [propertyId, staff]);
  if (!doc) return <Loading error={error} retry={reload} />;
  const cur = doc.catalog_currency || doc.currency;
  const totals = doc.totals_by_currency && Object.keys(doc.totals_by_currency).length
    ? Object.entries(doc.totals_by_currency).map(([currency, total]) => money(total, currency)).join(" · ")
    : money(doc.total, doc.currency);

  return (
    <>
      <div className="panel">
        <div className="panel-head">
          <div><p className="eyebrow">Order record</p><h2>{doc.lines.length} item{doc.lines.length === 1 ? "" : "s"} ordered · {totals}</h2></div>
          <button className="btn ghost sm" onClick={() => download(`/properties/${propertyId}/order-document.csv`, `order-${code}.csv`).catch((e) => toast(e.message, "error"))}>
            Download as a spreadsheet
          </button>
        </div>
        {doc.lines.length ? (
          <div className="table-wrap"><table>
            <thead><tr><th>Item</th><th className="num">Qty</th><th>Store</th><th className="num">Total</th><th>Order</th><th>Link</th></tr></thead>
            <tbody>{doc.lines.map((l, i) => (
              <tr key={i}><td>{l.item}</td><td className="num">{qty(l.qty)} {l.unit}</td><td>{l.store}</td>
                <td className="num">{money(l.total, l.currency || cur)}</td>
                <td><span className="muted">{l.request}</span> <PrChip status={l.status} /></td>
                <td><Link href={l.link}>Product</Link></td></tr>))}
            </tbody></table></div>
        ) : <p className="muted">Nothing has been ordered for this property yet.</p>}
      </div>

      {doc.not_ordered.length > 0 && (
        <div className="panel">
          <div className="panel-head"><div><p className="eyebrow">Gap check</p><h2>Checklist items not ordered yet ({doc.not_ordered.length})</h2></div></div>
          <p className="muted">Matched by kind of item, not by brand, so any 1.7 L kettle counts as "kettle".</p>
          <div className="table-wrap"><table>
            <thead><tr><th>Item</th><th className="num">Qty</th><th>Usual store</th><th className="num">Estimate</th></tr></thead>
            <tbody>{doc.not_ordered.map((m) => (
              <tr key={m.item}><td>{m.item}</td><td className="num">{qty(m.qty)}</td><td>{m.store || "—"}</td><td className="num">{money(m.estimate, cur)}</td></tr>))}
            </tbody></table></div>
        </div>
      )}

      {doc.decor_to_pick.length > 0 && (
        <div className="panel">
          <div className="panel-head"><div><p className="eyebrow">By hand</p><h2>Decor to pick for this unit</h2></div></div>
          <p className="muted">Style depends on the unit, so these are never ordered automatically.</p>
          <ul className="plain">{doc.decor_to_pick.map((d) => <li key={d.item}>{d.item} <span className="muted">· {d.category}</span></li>)}</ul>
        </div>
      )}

      {staff && carts?.length > 0 && (
        <div className="panel">
          <div className="panel-head"><div><p className="eyebrow">Carts</p><h2>Buy by store</h2></div></div>
          <p className="muted">Nothing is bought for you. Open each store, check the cart, and check out yourself.</p>
          {carts.map((c) => (
            <div key={`${c.store}:${c.currency || cur}`} className="cart">
              <div className="cart-head">
                <strong>{c.store}</strong><span className="muted"> · {c.items.length} item{c.items.length === 1 ? "" : "s"} · {money(c.total, c.currency || cur)}</span>
                {c.cart_link && <a className="btn primary sm" href={c.cart_link} target="_blank" rel="noopener noreferrer">Open cart</a>}
              </div>
              <p className="muted">{c.note}</p>
              <ul className="plain">{c.items.map((i, n) => <li key={n}>{i.item} × {qty(i.qty)} · <Link href={i.link}>Product</Link></li>)}</ul>
            </div>
          ))}
        </div>
      )}
    </>
  );
}
