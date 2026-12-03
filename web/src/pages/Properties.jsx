import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { get, post } from "../api";
import { STAFF, useAuth } from "../auth";
import { day, formToObject, Loading, Modal, STAGES, StageChip, useLoad, useModal, useToast } from "../ui";
import PropertyFields, { PROPERTY_NUMBERS } from "./PropertyFields";

export default function Properties() {
  const [params, setParams] = useSearchParams();
  const q = params.get("q") || "";
  const stage = params.get("stage") || "";
  const { can } = useAuth();
  const nav = useNavigate();
  const toast = useToast();
  const [modal, open] = useModal();
  const { data, error, reload } = useLoad(() => {
    const p = new URLSearchParams({ limit: "200" });
    if (q) p.set("q", q);
    if (stage) p.set("stage", stage);
    return get(`/properties?${p}`);
  }, [q, stage]);

  const setFilter = (k, v) => { const p = new URLSearchParams(params); v ? p.set(k, v) : p.delete(k); setParams(p); };

  const add = () => open((close) => (
    <Modal title="Add a property" ok="Add property" wide onClose={close} onSubmit={async (fd) => {
      const p = await post("/properties", formToObject(fd, PROPERTY_NUMBERS));
      toast("Property added");
      nav(`/properties/${p.id}`);
    }}><PropertyFields /></Modal>
  ));

  return (
    <>
      <div className="page-head">
        <div><h1>Properties</h1><p className="muted">Every property from inspection to guest-ready.</p></div>
        {can(...STAFF) && <div className="actions"><button className="btn primary" onClick={add}>Add property</button></div>}
      </div>
      <div className="toolbar">
        <input type="search" placeholder="Search code or name" defaultValue={q} aria-label="Search"
          onKeyDown={(e) => e.key === "Enter" && setFilter("q", e.target.value.trim())} onBlur={(e) => setFilter("q", e.target.value.trim())} />
        <select value={stage} onChange={(e) => setFilter("stage", e.target.value)} aria-label="Stage">
          <option value="">All stages</option>
          {STAGES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
        </select>
      </div>
      {!data ? <Loading error={error} retry={reload} /> : (
        <div className="panel table-wrap">
          {data.length ? (
            <table>
              <thead><tr><th>Code</th><th>Name</th><th>City</th><th>Size</th><th>Stage</th><th>Updated</th></tr></thead>
              <tbody>{data.map((p) => (
                <tr key={p.id} className="click" onClick={() => nav(`/properties/${p.id}`)}>
                  <td><Link to={`/properties/${p.id}`}><strong>{p.code}</strong></Link></td><td>{p.name}</td><td>{p.city}</td>
                  <td>{p.bedrooms} bd · {p.beds} beds · {p.max_guests} guests</td><td><StageChip stage={p.stage} /></td><td>{day(p.updated_at)}</td>
                </tr>))}</tbody>
            </table>
          ) : (
            <div className="empty">{q || stage ? "No properties match." : "No properties yet."}
              {can(...STAFF) && !q && !stage && <><br /><button className="btn primary" onClick={add}>Add your first property</button></>}</div>
          )}
        </div>
      )}
      {modal}
    </>
  );
}
