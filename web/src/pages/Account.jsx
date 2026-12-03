import { post } from "../api";
import { useAuth } from "../auth";
import { useToast } from "../ui";

export default function Account() {
  const { user } = useAuth();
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
      <div className="page-head"><div><h1>Your account</h1><p className="muted">{user.name} · {user.email} · <span style={{ textTransform: "capitalize" }}>{user.role}</span></p></div></div>
      <form className="panel" onSubmit={submit} style={{ maxWidth: 460 }}>
        <h2 style={{ marginBottom: 12 }}>Change password</h2>
        <div className="grid" style={{ gridTemplateColumns: "1fr" }}>
          <label className="field">Current password<input name="current_password" type="password" autoComplete="current-password" required /></label>
          <label className="field">New password<input name="new_password" type="password" minLength={8} autoComplete="new-password" required /></label>
          <label className="field">Repeat new password<input name="confirm" type="password" minLength={8} autoComplete="new-password" required /></label>
          <button className="btn primary">Change password</button>
        </div>
      </form>
    </>
  );
}
