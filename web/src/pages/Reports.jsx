import { useState } from "react";
import { Link } from "react-router-dom";
import { API_URL, get, tokenStore } from "../api";
import Icon from "../icons";
import { Loading, money, stageLabel, useLoad, useToast } from "../ui";

const pct = (x) => `${Math.abs(Math.round(x * 100))}%`;
const monthName = (key, long = false) => new Date(`${key}-01T00:00:00`).toLocaleDateString([], long ? { month: "long", year: "numeric" } : { month: "short" });

export default function Reports() {
  const { data, error, reload } = useLoad(async () => {
    const [s, vendors] = await Promise.all([get("/reports/summary?months=12"), get("/reports/vendors")]);
    return { s, vendors };
  }, []);
  if (!data) return <Loading error={error} retry={reload} />;
  const { s, vendors } = data;
  const cur = s.currency;
  const d = s.days_to_ready;

  return (
    <>
      <div className="page-head">
        <div><p className="eyebrow">Insights</p><h1>Reports</h1>
          <p className="muted">What's been spent, what it saved against the catalog, how fast properties get ready, and how each vendor does.</p></div>
        <div className="actions"><CsvButton /></div>
      </div>

      <div className="kpis">
        <div className="kpi"><Icon name="cart" /><b>{money(s.spent, cur)}</b><span>Spent on {s.orders} order{s.orders === 1 ? "" : "s"}</span></div>
        <div className="kpi"><Icon name="sparkle" /><b>{money(Math.abs(s.saved), cur)}</b>
          <span>{s.saved >= 0 ? "Saved against catalog prices" : "Paid above catalog prices"}</span></div>
        <div className="kpi"><Icon name="clock" /><b>{d.median === null ? "—" : d.median >= 10 ? Math.round(d.median) : d.median}{d.median !== null && <small> {d.median === 1 ? "day" : "days"}</small>}</b>
          <span>{d.count ? `Typical time to guest-ready (${d.count} done)` : "Time to guest-ready shows once a property is done"}</span></div>
        <Link to="/purchases" className={`kpi ${s.waiting_orders ? "hot" : ""}`}><Icon name="check" /><b>{money(s.waiting_value, cur)}</b>
          <span>Waiting to be ordered ({s.waiting_orders})</span></Link>
      </div>

      <section className="card report-card">
        <header className="card-head"><div><p className="eyebrow">Last 12 months</p><h2>Spending by month</h2></div></header>
        <MonthChart rows={s.by_month} cur={cur} />
      </section>

      <div className="dash-grid even">
        <section className="card report-card">
          <header className="card-head"><div><p className="eyebrow">Where it went</p><h2>By category</h2></div></header>
          <BarList rows={s.by_category.map((r) => ({ key: r.category, label: r.category, value: r.spent }))} cur={cur}
            empty="Shows once orders are confirmed." />
        </section>
        <section className="card report-card">
          <header className="card-head"><div><p className="eyebrow">Where it went</p><h2>By property</h2></div></header>
          <BarList rows={s.by_property.slice(0, 8).map((r) => ({ key: r.property_id, label: r.name, value: r.spent, to: `/properties/${r.property_id}?tab=history` }))}
            cur={cur} empty="Shows once orders are confirmed." />
        </section>
      </div>

      <section className="card report-card">
        <header className="card-head"><div><p className="eyebrow">Suppliers</p><h2>Vendor scorecards</h2></div>
          <span className="muted">Based on every request sent to each vendor</span></header>
        <div className="table-wrap pad-x">
          <table>
            <thead><tr><th>Vendor</th><th className="num">Replied</th><th className="num">Reply time</th><th className="num">Orders won</th>
              <th className="num">Price vs catalog</th><th className="num">Delivery</th><th className="num">Spent</th></tr></thead>
            <tbody>{vendors.map((v) => (
              <tr key={v.vendor_id} className={v.active ? "" : "off"}>
                <td><strong>{v.name}</strong>{!v.active && <small className="muted"> · inactive</small>}</td>
                <td className="num">{v.asked ? `${v.replied} of ${v.asked}` : "Not asked yet"}</td>
                <td className="num">{hours(v.median_reply_hours)}</td>
                <td className="num">{v.won}{v.declined ? <small className="muted"> · {v.declined} declined</small> : null}</td>
                <td className="num"><VsCatalog x={v.vs_catalog} /></td>
                <td className="num">{v.median_delivery_days === null ? "—" : `${v.median_delivery_days} days`}</td>
                <td className="num">{money(v.spent, cur)}</td>
              </tr>))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="card report-card">
        <header className="card-head"><div><p className="eyebrow">Portfolio</p><h2>Properties by stage</h2></div></header>
        <BarList rows={Object.entries(s.stages).map(([k, n]) => ({ key: k, label: stageLabel(k), value: n, to: `/properties?stage=${k}` }))}
          format={(n) => `${n} ${n === 1 ? "property" : "properties"}`} />
      </section>
    </>
  );
}

export const hours = (h) => (h === null || h === undefined ? "—" : h < 1 ? "under an hour" : h < 48 ? `${Math.round(h)} h` : `${Math.round(h / 24)} days`);

export function VsCatalog({ x }) {
  if (x === null || x === undefined) return "—";
  if (Math.abs(x) < 0.005) return "Same";
  return <span className={x < 0 ? "better" : "worse"}>{pct(x)} {x < 0 ? "below" : "above"}</span>;
}

/** Spending per month: one series, so no legend; hover or focus a bar for its value; a table view for screen readers and exact numbers. */
function MonthChart({ rows, cur }) {
  const [table, setTable] = useState(false);
  const max = Math.max(...rows.map((r) => r.spent), 0);
  if (!max) return <p className="muted pad">Monthly spending shows here once orders are confirmed.</p>;
  const top = niceCeil(max);
  return (
    <div className="pad-x">
      <div className="chart-tools"><button className="link-btn" onClick={() => setTable((t) => !t)}>{table ? "Show chart" : "Show as table"}</button></div>
      {table ? (
        <table><thead><tr><th>Month</th><th className="num">Spent</th></tr></thead>
          <tbody>{rows.map((r) => <tr key={r.month}><td>{monthName(r.month, true)}</td><td className="num">{money(r.spent, cur)}</td></tr>)}</tbody></table>
      ) : (
        <div className="vchart" role="img" aria-label={`Spending by month. Highest: ${money(max, cur)}.`}>
          <div className="vchart-grid" aria-hidden="true"><span>{money(top, cur)}</span><span>{money(top / 2, cur)}</span><span>0</span></div>
          <div className="vchart-bars">{rows.map((r) => (
            <div key={r.month} className="vbar" tabIndex={0} aria-label={`${monthName(r.month, true)}: ${money(r.spent, cur)}`}>
              <i style={{ height: `${(r.spent / top) * 100}%` }} className={r.spent ? "" : "zero"} />
              <span className="tip">{monthName(r.month, true)}<b>{money(r.spent, cur)}</b></span>
              <small>{monthName(r.month)}</small>
            </div>))}
          </div>
        </div>
      )}
    </div>
  );
}

function niceCeil(n) {
  const p = 10 ** Math.floor(Math.log10(n));
  return [1, 2, 2.5, 5, 10].map((m) => m * p).find((x) => x >= n);
}

/** Ranked horizontal bars with the value next to each: one series, so labels carry identity. */
function BarList({ rows, cur, empty, format }) {
  const max = Math.max(...rows.map((r) => r.value), 0);
  if (!rows.length || !max) return <p className="muted pad">{empty || "Nothing yet."}</p>;
  const fmt = format || ((v) => money(v, cur));
  return (
    <ul className="hbars">{rows.map((r) => {
      const inner = <>
        <span className="hb-label">{r.label}</span>
        <span className="hb-track"><i style={{ width: `${Math.max((r.value / max) * 100, r.value ? 1.5 : 0)}%` }} /></span>
        <span className="hb-value">{fmt(r.value)}</span>
      </>;
      return <li key={r.key}>{r.to ? <Link to={r.to}>{inner}</Link> : <div>{inner}</div>}</li>;
    })}</ul>
  );
}

/** The CSV needs the sign-in token, so it's fetched and saved rather than linked. */
function CsvButton() {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const download = async () => {
    setBusy(true);
    try {
      const res = await fetch(`${API_URL}/reports/purchases.csv`, { headers: { Authorization: `Bearer ${tokenStore.get()}` } });
      if (!res.ok) throw new Error(`Couldn't download (${res.status})`);
      const url = URL.createObjectURL(await res.blob());
      const a = Object.assign(document.createElement("a"), { href: url, download: `purchases-${new Date().toISOString().slice(0, 10)}.csv` });
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { toast(e.message, "error"); }
    setBusy(false);
  };
  return <button className="btn ghost" onClick={download} disabled={busy}><Icon name="list" size={16} />{busy ? "Preparing…" : "Download orders (CSV)"}</button>;
}
