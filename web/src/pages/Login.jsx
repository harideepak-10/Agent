import { useState } from "react";
import { APP_NAME, Logo } from "../brand";
import { useAuth } from "../auth";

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
        <div>
          <h1>Every property guest-ready, tracked to the last towel.</h1>
          <p>Inspect a property, see exactly what's missing, approve the purchase and follow it to installation.</p>
        </div>
        <ol className="auth-steps">
          <li><i>1</i>Inspector records what's there</li>
          <li><i>2</i>The AI works out what to buy</li>
          <li><i>3</i>You approve, the vendor delivers</li>
        </ol>
      </aside>
      <section className="auth-form">
        <form onSubmit={submit}>
          <h2>Sign in</h2>
          <label className="field">Email<input name="email" type="email" autoComplete="email" required autoFocus /></label>
          <label className="field">Password<input name="password" type="password" autoComplete="current-password" required /></label>
          {error && <p className="form-error">{error}</p>}
          <button className="btn primary" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
          <p className="muted">No account? Ask your admin to add you.</p>
        </form>
      </section>
    </div>
  );
}
