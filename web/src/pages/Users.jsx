import { get, patch, post } from "../api";
import { useAuth } from "../auth";
import Icon from "../icons";
import { ago, Check, Field, formToObject, initials, Loading, Modal, useLoad, useModal, useToast } from "../ui";

const ROLES = [["inspector", "Inspector: inspects properties"], ["manager", "Manager: approves purchases, vendors, catalog"], ["admin", "Admin: everything, including the team"]];

export default function Users() {
  const { user: me } = useAuth();
  const toast = useToast();
  const [modal, open] = useModal();
  const { data, error, reload } = useLoad(() => get("/users"), []);

  const form = (u = {}) => open((close) => (
    <Modal title={u.id ? `Edit ${u.name}` : "Add a team member"} ok={u.id ? "Save" : "Add member"} onClose={close}
      text={u.id ? "Leave the password empty to keep the current one." : "Share the email and password with them. They can change the password after signing in."}
      onSubmit={async (fd) => {
        const o = formToObject(fd, { bools: ["active"] });
        if (u.id) { if (!o.password) delete o.password; delete o.email; await patch(`/users/${u.id}`, o); }
        else { delete o.active; await post("/users", o); }
        toast(u.id ? "Saved" : "Team member added"); reload();
      }}>
      <div className="grid">
        <Field name="name" label="Name" value={u.name} required wide />
        {!u.id && <Field name="email" label="Email" type="email" required wide />}
        <Field name="role" label="Role" value={u.role || "inspector"} options={ROLES} wide />
        <Field name="password" label={u.id ? "New password" : "Password (at least 8 characters)"} type="password" required={!u.id} wide />
        {u.id && <div><Check name="active" label="Can sign in" checked={u.active} /></div>}
      </div>
    </Modal>
  ));

  return (
    <>
      <div className="page-head">
        <div><p className="eyebrow">Setup</p><h1>Team</h1><p className="muted">Who can sign in and what they can do.</p></div>
        <div className="actions"><button className="btn primary" onClick={() => form()}><Icon name="plus" size={16} />Add team member</button></div>
      </div>
      {!data ? <Loading error={error} retry={reload} /> : (
        <div className="cards">{data.map((u, i) => (
          <article key={u.id} className={`person ${u.active ? "" : "off"}`} style={{ "--i": i }}>
            <div className="person-top">
              <i className="avatar">{initials(u.name)}</i>
              <span><h3>{u.name}{u.id === me.id && <small> · you</small>}</h3><small>{u.email}</small></span>
            </div>
            <div className="vfoot">
              <span style={{ display: "flex", gap: 8, alignItems: "center" }}><span className={`role ${u.role}`}>{u.role}</span>
                {!u.active && <span className="chip">Disabled</span>}</span>
              <span className="prio">{u.last_login_at ? `Seen ${ago(u.last_login_at)}` : "Never signed in"}</span>
            </div>
            <button className="btn ghost sm" onClick={() => form(u)}><Icon name="edit" size={14} />Edit</button>
          </article>))}
        </div>
      )}
      {modal}
    </>
  );
}
