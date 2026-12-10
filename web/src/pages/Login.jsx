import { useState } from "react";
import { APP_NAME, Logo } from "../brand";
import { useAuth } from "../auth";
import { PasswordInput } from "../ui";

export default function Login() {
  const { login } = useAuth();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    setBusy(true); setError("");
    try { await login(fd.get("email").trim(), fd.get("password")); }
    catch (err) { setError(err.message); setBusy(false); }
  };

  return (
    <div className="auth-page">
      <aside className="auth-side">
        <div className="brand"><Logo /><span>{APP_NAME}</span></div>
        <img className="auth-photo" src={`${import.meta.env.BASE_URL}img/login-bedroom.jpg`} alt="" />
        <div>
          <h1>Every property <em>guest-ready</em>, down to the last towel.</h1>
          <ol className="auth-steps">
            <li><i>01</i>Inspect each room</li>
            <li><i>02</i>See exactly what's missing</li>
            <li><i>03</i>Approve, and follow it to the door</li>
          </ol>
        </div>
      </aside>
      <section className="auth-form">
        <form onSubmit={submit}>
          <p className="eyebrow">Welcome back</p>
          <h2>Sign in</h2>
          <label className="field">Email<input name="email" type="email" autoComplete="email" required autoFocus /></label>
          <label className="field">Password<PasswordInput name="password" autoComplete="current-password" required /></label>
          {error && <p className="form-error">{error}</p>}
          <button className="btn primary block" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
          <p className="muted">No account? Ask your admin to add you.</p>
        </form>
      </section>
    </div>
  );
}
