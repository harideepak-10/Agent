import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { get, post } from "../api";
import { STAFF, useAuth } from "../auth";
import Icon from "../icons";
import { ago, Cover, Loading, Modal, STAGES, StageBar, StageChip, useLoad, useModal, useToast } from "../ui";
import PropertyFields, { propertyBody, savePropertyPhoto } from "./PropertyFields";

const VIEW_KEY = "pr_props_view";

export default function Properties() {
  const [params, setParams] = useSearchParams();
  const q = params.get("q") || "";
  const stage = params.get("stage") || "";
  const { can } = useAuth();
  const nav = useNavigate();
  const toast = useToast();
  const [modal, open] = useModal();
  const [view, setView] = useState(() => { try { return localStorage.getItem(VIEW_KEY) || "grid"; } catch { return "grid"; } });
  const { data, error, reload } = useLoad(() => get(`/properties?${new URLSearchParams({ limit: "200", ...(q ? { q } : {}) })}`), [q]);

  const setFilter = (k, v) => { const p = new URLSearchParams(params); v ? p.set(k, v) : p.delete(k); setParams(p, { replace: true }); };
  const pickView = (v) => { setView(v); try { localStorage.setItem(VIEW_KEY, v); } catch { /* ignore */ } };

  const add = () => open((close) => (
    <Modal title="Add a property" ok="Add property" wide onClose={close} onSubmit={async (fd) => {
      const p = await post("/properties", propertyBody(fd));
      try { await savePropertyPhoto(p.id, fd); toast("Property added"); }
      catch (e) { toast(`Property added, but the photo wasn't saved: ${e.message}`, "error"); }
      nav(`/properties/${p.id}`);
    }}><PropertyFields /></Modal>
  ));

  const list = data ? data.filter((p) => !stage || p.stage === stage) : [];
  const counts = Object.fromEntries(STAGES.map(([k]) => [k, data ? data.filter((p) => p.stage === k).length : 0]));

  return (
    <>
      <div className="page-head">
        <div><p className="eyebrow">Portfolio</p><h1>Properties</h1>
          <p className="muted">{data ? `${data.length} ${data.length === 1 ? "property" : "properties"}, from first inspection to guest-ready.` : "Every property, from inspection to guest-ready."}</p></div>
        {can(...STAFF) && <div className="actions"><button className="btn primary" onClick={add}><Icon name="plus" size={16} />Add property</button></div>}
      </div>

      <div className="filters">
        <label className="search"><Icon name="search" />
          <input type="search" placeholder="Search by name or code" defaultValue={q} aria-label="Search properties"
            onKeyDown={(e) => e.key === "Enter" && setFilter("q", e.target.value.trim())} onBlur={(e) => setFilter("q", e.target.value.trim())} /></label>
        <div className="seg" role="group" aria-label="View">
          <button className={view === "grid" ? "on" : ""} onClick={() => pickView("grid")} aria-pressed={view === "grid"} title="Gallery"><Icon name="grid" /></button>
          <button className={view === "list" ? "on" : ""} onClick={() => pickView("list")} aria-pressed={view === "list"} title="List"><Icon name="list" /></button>
        </div>
      </div>
      <div className="pills" role="group" aria-label="Filter by stage">
        <button className={!stage ? "on" : ""} onClick={() => setFilter("stage", "")}>All <b>{data?.length ?? ""}</b></button>
        {STAGES.map(([k, l]) => (
          <button key={k} className={stage === k ? "on" : ""} onClick={() => setFilter("stage", k)} disabled={!counts[k] && stage !== k}>{l} <b>{counts[k]}</b></button>))}
      </div>

      {!data ? <Loading error={error} retry={reload} /> : !list.length ? (
        <div className="empty-state">
          <Icon name="building" size={34} />
          <h2>{q || stage ? "No properties match" : "No properties yet"}</h2>
          <p className="muted">{q || stage ? "Try another search or stage." : "Add your first property to start inspecting it."}</p>
          {can(...STAFF) && !q && !stage && <button className="btn primary" onClick={add}>Add your first property</button>}
        </div>
      ) : view === "grid" ? (
        <div className="gallery">
          {list.map((p, i) => (
            <Link key={p.id} to={`/properties/${p.id}`} className="pcard" style={{ "--i": i }}>
              <div className="pcard-img"><Cover p={p} /><StageChip stage={p.stage} /></div>
              <div className="pcard-body">
                <small className="eyebrow">{[p.city, p.property_type].filter(Boolean).join(" · ") || p.code}</small>
                <h3>{p.name}</h3>
                <div className="facts"><span><Icon name="bed" size={15} />{p.bedrooms} bd</span><span><Icon name="bath" size={15} />{p.bathrooms}</span><span><Icon name="guests" size={15} />{p.max_guests}</span></div>
                <StageBar stage={p.stage} />
                <div className="pcard-foot"><span>{p.code}</span><span>Updated {ago(p.updated_at)}</span></div>
              </div>
            </Link>))}
        </div>
      ) : (
        <div className="card table-wrap">
          <table>
            <thead><tr><th>Property</th><th>City</th><th>Size</th><th>Stage</th><th>Updated</th></tr></thead>
            <tbody>{list.map((p) => (
              <tr key={p.id} className="click" onClick={() => nav(`/properties/${p.id}`)}>
                <td><Link to={`/properties/${p.id}`} className="row-prop"><Cover p={p} className="thumb" /><span><strong>{p.name}</strong><small>{p.code}</small></span></Link></td>
                <td>{p.city}</td><td>{p.bedrooms} bd · {p.beds} beds · {p.max_guests} guests</td><td><StageChip stage={p.stage} /></td><td>{ago(p.updated_at)}</td>
              </tr>))}</tbody>
          </table>
        </div>
      )}
      {modal}
    </>
  );
}
