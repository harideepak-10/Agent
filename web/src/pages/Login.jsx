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
        <svg className="auth-art" viewBox="0 0 400 260" aria-hidden="true">
          <g fill="none" stroke="currentColor" strokeWidth="1" strokeLinecap="round" strokeLinejoin="round">
            <path pathLength="1" d="M20 240h360" />
            <path pathLength="1" d="M70 240V128l90-70 90 70v112" />
            <path pathLength="1" d="M190 82V48h22v51" />
            <path pathLength="1" d="M135 240v-62h50v62" />
            <path pathLength="1" d="M96 140h28v26H96zM196 140h28v26h-28z" />
            <path pathLength="1" d="M250 240V166l55-42 55 42v74" />
            <path pathLength="1" d="M288 240v-40h34v40M276 176h16v16h-16zM318 176h16v16h-16z" />
          </g>
          <circle className="sun" cx="318" cy="70" r="20" />
        </svg>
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
          <label className="field">Password<input name="password" type="password" autoComplete="current-password" required /></label>
          {error && <p className="form-error">{error}</p>}
          <button className="btn primary block" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
          <p className="muted">No account? Ask your admin to add you.</p>
        </form>
      </section>
    </div>
  );
}
