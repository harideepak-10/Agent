import { Link } from "react-router-dom";
import { post } from "../api";
import { useAuth } from "../auth";
import Icon from "../icons";
import { initials, PasswordInput, useToast } from "../ui";

export default function Account() {
  const { user, logout, can } = useAuth();
  const toast = useToast();
  const submit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    if (fd.get("new_password") !== fd.get("confirm")) return toast("The new passwords don't match.", "error");
    try {
      await post("/auth/password", { current_password: fd.get("current_password"), new_password: fd.get("new_password") });
      toast("Password changed"); e.target.reset();
    } catch (err) { toast(err.message, "error"); }
  };
  return (
    <>
      <div className="page-head"><div><p className="eyebrow">You</p><h1>Your account</h1></div></div>
      <div className="account">
        <section className="card profile">
          <i className="avatar">{initials(user.name)}</i>
          <h2>{user.name}</h2>
          <p className="muted">{user.email}</p>
          <span className={`role ${user.role}`}>{user.role}</span>
          <div className="profile-links">
            {can("admin") && <Link className="btn ghost block" to="/users"><Icon name="users" size={16} />Manage the team</Link>}
            {can("admin") && <Link className="btn ghost block" to="/connections"><Icon name="plug" size={16} />Connections</Link>}
            <button className="btn ghost block" onClick={logout}><Icon name="logout" size={16} />Sign out</button>
          </div>
        </section>
        <form className="panel" onSubmit={submit}>
          <p className="eyebrow"><Icon name="key" size={14} />Security</p>
          <h2 style={{ marginBottom: 18 }}>Change password</h2>
          <div className="grid" style={{ gridTemplateColumns: "1fr" }}>
            <label className="field">Current password<PasswordInput name="current_password" autoComplete="current-password" required /></label>
            <label className="field">New password<PasswordInput name="new_password" minLength={8} autoComplete="new-password" required /></label>
            <label className="field">Repeat new password<PasswordInput name="confirm" minLength={8} autoComplete="new-password" required /></label>
            <button className="btn primary">Change password</button>
          </div>
        </form>
      </div>
    </>
  );
}
